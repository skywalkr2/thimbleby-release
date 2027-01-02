"""Op types: what the assistant may propose, with each op's tier and shape (design 6.7).

The AI writes ops in this shape. People may be named by full name, alias or id; the applier resolves names to ids.
Evidence is the exact words from the input that justify the op.
"""

from __future__ import annotations

import json
import re
import types
from dataclasses import dataclass
from datetime import date
from datetime import date as date_type
from typing import Annotated, Any, Literal, Union, get_args, get_origin

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    SecretStr,
    TypeAdapter,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

from engine.dates import DayOrMonthDay, is_month_day_maybe_timed, parse_month_day
from engine.id_words import KNOWLEDGE_KINDS, named, named_one_of, named_text_of
from engine.records import (
    ActTemplate,
    EntryRepeat,
    FiledBy,
    MailReach,
    RefTo,
    Routine,
    Scope,
    canonical_time,
    entry_problem,
)

Tier = Literal["data", "outbound", "system"]


class OpModel(BaseModel):
    """Base for every op: one change the applier checks, records in the ledger and can undo. A plugin's op subclasses
    it with a single literal `op` id and a `writes` class variable; see `Registrar.op`.

    An op that doesn't match its model (a missing, unknown or wrongly typed field) makes the whole answer or proposal
    unreadable: an AI answer goes back to the assistant with the reason for a fix round, and a person action fails with
    the reason. An op that matches but is refused (by a validator, a rule, or StoreError in its apply) is refused
    alone, and the others still apply."""

    model_config = ConfigDict(extra="forbid")

    group: str | None = Field(None, description="Ops that must be undone together share a group name.")
    #: Set by the engine, never read from an answer: the project of this op is the engine's own filing (its rules or the
    #: settled project of the hand-in), not something the assistant named.
    _engine_filed: bool = PrivateAttr(default=False)
    # The project of the person's that the answer meant by its name where it proposed it as a new one
    # (`mail_project.without_known`): offered on what came of the message, never filed under by itself.
    _meant_project: str | None = PrivateAttr(default=None)

    def describe(self) -> str | None:
        """A one-line plain label for this op in review lists; plugin ops may override it. A plugin op may instead
        define `describe(self, view)` to read records for the label (a read view of core and its own records). The
        label is made against the records as they stand before the changeset applies. A label names a record by its
        title in quotes, never by its id."""
        return None


class EvidenceIn(BaseModel):
    """The exact words from the input that justify a claim; the applier checks they are there."""

    model_config = ConfigDict(extra="forbid")

    quote: str = Field(min_length=1, description="The exact words from the input that justify this op.")

    @model_validator(mode="before")
    @classmethod
    def _plain_quote(cls, value: Any) -> Any:
        """Accept the shapes models commonly write for the same thing: a bare string, or extra keys beside the quote.
        Only the quote is kept, and it is still checked word for word against the input."""
        if isinstance(value, str):
            return {"quote": value}
        if isinstance(value, dict) and set(value) - {"quote"}:
            if "quote" in value:
                return {"quote": value["quote"]}
            texts = [v for v in value.values() if isinstance(v, str)]
            if len(texts) == 1:
                return {"quote": texts[0]}
        return value


@dataclass(frozen=True)
class Written:
    """Marks an op's field as holding words written to be used: a draft the person reads, changes, copies or sends."""


#: What the fields that hold a draft are marked with; an op that fills one has made something the person can open.
WRITTEN = Written()


def written_fields(model: type[BaseModel]) -> tuple[str, ...]:
    """The names of an op's fields that hold words written to be used."""
    return tuple(
        name for name, field in model.model_fields.items() if any(isinstance(m, Written) for m in field.metadata)
    )


class LinkIn(BaseModel):
    """A labeled web link to attach to a question."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(description="What the link is, in words for the reader.")
    url: str = Field(description="The address to open; a question to someone else needs one the recipient can open.")


#: The version of the record the person was looking at when they made the change; the assistant is never offered it.
ReadVersionField = Annotated[
    SkipJsonSchema[int | None],
    Field(ge=1, description="The version the person saw: a change made to the same thing since is never written over."),
]

#: Why the engine filed an item under a project (`engine/sides.py`). Set by the engine only, so the assistant's own
#: answer never sees it and anything it writes there is cleared; the applier keeps it on the record.
FiledByField = Annotated[
    SkipJsonSchema[FiledBy | None],
    Field(description="Why the engine filed this under its project; set by the engine, never by the assistant."),
]


class NoteOp(OpModel):
    """Keep something the input says that the person will want to read again and that isn't a fact, action or question.
    Never a remark about the reading itself (what was missing, cut off or left unchanged): that goes in the summary.
    Creates a note record."""

    op: Literal["note"]
    text: str = Field(min_length=1, description="What to keep, in the words of the thing itself.")
    project: str | None = Field(None, description="Project id, if the note is about one.")
    filed_by: FiledByField = None
    question: Annotated[str | None, RefTo("question")] = Field(
        None, description="The id of the open question it adds to, when the input says more about one."
    )

    def describe(self, view: Any = None) -> str | None:
        """With an open question named, the label says the note adds to it, so the receipt names that question."""
        if not self.question:
            return None
        return f"Add to {named(view, 'question', self.question)}: {self.text}"


class FactOp(OpModel):
    """Record something the input states as true. Creates a fact record; evidence is required. "on" never goes without
    "on_kind", nor "on_kind" without "on": give both or neither."""

    op: Literal["fact"]
    text: str = Field(min_length=1, description="The fact, as a statement.")
    project: str | None = Field(None, description="Project id, if the fact is about one.")
    filed_by: FiledByField = None
    evidence: EvidenceIn = Field(description="The exact words from the input that justify this op.")
    key: bool = Field(False, description="True only for a fact that matters most to the project; it is shown first.")
    as_of: DayOrMonthDay | None = Field(
        None,
        description="The day the fact was true as of, written YYYY-MM-DD (or --MM-DD with no year: the latest such day "
        "on or before the input), when the input or the person's note names "
        "one (a note often reports something said earlier); left out, it is the day the input was received or the "
        "note was typed.",
    )
    supersedes: str | None = Field(
        None,
        description="The id of an existing fact this one replaces (the same thing, newer). The older fact stays on "
        "record.",
    )
    repeats: str | None = Field(
        None,
        description="The id of an existing fact that already says this, when the input only says it again. No second "
        "fact is made: these words are kept as one more source of that one. Never with supersedes.",
    )
    basis: Literal["inferred", "said"] | None = Field(
        None,
        description="Who the fact rests on, when it isn't what the input's origin says (leave it out then: the "
        "person's own note is the person's word, and content from outside is said by its sender). inferred: the "
        "input doesn't say this outright; you worked it out from the words you quote. said: someone else said it, "
        "named in said_by.",
    )
    said_by: str | None = Field(
        None, description="With basis said: who said it, by name or id, when the input names someone."
    )
    event: Annotated[str | None, RefTo("event")] = Field(
        None, description="The calendar entry it is for, when the input ties it to one."
    )
    series: Annotated[str | None, RefTo("series")] = Field(
        None, description="The series of a repeating meeting it is for; it sits on the next instance."
    )
    about: str | None = Field(
        None,
        description="The id of the record the fact is about, when it is about one to-do, question, person, "
        "organization or other record listed in the material (a fact about a project goes in `project`). The record's "
        "page shows the fact and a run working on that record reads it. An id that names no record is refused.",
    )
    reaches_children: bool = Field(
        False,
        description="True only for a fact about a project that holds for every project inside it too (a fact about a "
        "series that is true of each of its books); needs the project. Left false, it is about that project alone.",
    )
    on: DayOrMonthDay | None = Field(
        None,
        description="For a dated fact: the day a deadline, renewal, expiry, warranty end or bill falls on, or the day "
        "the project itself started or was finished, written "
        "YYYY-MM-DD, or --MM-DD when the input gives the month and day with no year (the app works out the year from "
        "the day the input came; never work it out yourself). Never worked out from other words and never guessed: "
        "with no date at all, leave it out. A bill is a reminder only; never record an amount owed or a balance.",
    )
    past: bool = Field(
        False,
        description="True only when the input says the day in `on` already happened, so a day with no year takes the "
        "latest such day before the input came, not the next one.",
    )
    on_kind: Literal["deadline", "renewal", "expiry", "warranty", "bill", "started", "finished"] | None = Field(
        None,
        description="With `on`: deadline, renewal, expiry, warranty (its end) or bill (a payment's due day); or a day "
        "of the project in `project` itself: started (the day work on it began or begins) or finished (the day it was "
        "published, came out, launched, opened or done). The day it is only meant to be finished is its target.",
    )
    on_asks: Literal["act", "use", "nothing"] | None = Field(
        None,
        description="With `on`: what the day asks of the user. act: they have to do something by then. use: something "
        "of theirs runs out then that they may use and needn't (an offer made to them, a voucher, a credit). "
        "nothing: there is nothing for them to do by then (the other side's own day, an offer they made that waits for "
        "its answer, the end of what is already cancelled). Leave it out when you can't tell.",
    )
    on_line: str | None = Field(
        None,
        description="With `on`: the day told to the user in a few everyday words, as a friend would say it, ending so "
        'that the day can follow (the app adds it): "Your $90 offer on The Lantern Keeper ends", "Renew your '
        'library card by", "Your $80 payment to Harbor Bank goes out". At most twelve words, with no day, no item '
        "or order number, and no name or amount the fact itself doesn't give.",
    )


class DeliveryIn(BaseModel):
    """What the input says about a parcel or order on its way. Give whichever of order number and tracking number the
    input has, exactly as written: a later mail about the same order or tracking number updates the entry already
    there, never a second one."""

    model_config = ConfigDict(extra="forbid")

    order: str | None = Field(None, max_length=80, description="The order number, exactly as the input writes it.")
    tracking: str | None = Field(
        None, max_length=80, description="The tracking number, exactly as the input writes it."
    )
    carrier: str | None = Field(None, max_length=80, description="Who carries it, as the input names them.")
    status: Literal["on_its_way", "out_for_delivery", "arrived"] = Field(
        "on_its_way",
        description="on_its_way for shipped or in transit, out_for_delivery for out for delivery today, arrived for a "
        "mail that says it was delivered. An entry's status only moves forward.",
    )

    @field_validator("order", "tracking", "carrier")
    @classmethod
    def _trimmed(cls, value: str | None) -> str | None:
        return (value.strip() or None) if value is not None else None


def _entry_time_text(value: str | None) -> str | None:
    """A calendar entry's start or end as it is kept: a month and day with no year as `--MM-DD` (the applier gives it
    its year), anything else in its one canonical form. Raises ValueError for what is neither."""
    if value is None:
        return None
    text = value.strip()
    found = parse_month_day(text)
    if found is not None:
        return str(found)
    if is_month_day_maybe_timed(text):
        # A month and day with a time of day (--MM-DDTHH:MM): kept so, and the applier gives it its year.
        return text
    if (why := entry_problem(text, None)) is not None:
        raise ValueError(why)
    return canonical_time(text)


_YEARLESS = "--MM-DD when the input gives the month and day with no year (the app works out the year; never guess it)"


class EventAddOp(OpModel):
    """A date or a range of dates the input gives for something (a delivery window, a deadline, an appointment, a
    launch), in the app's own calendar. Beside the fact or action it belongs to, with the same quoted words. Dates only
    as the input states them; evidence is required. A parcel or order on its way carries `delivery`: the entry shows
    its range, carrier and tracking number, and a later mail about the same order or tracking number updates that
    entry (a new window, out for delivery, arrived) instead of adding another."""

    op: Literal["event.add"]
    title: str = Field(min_length=1, max_length=200, description="What happens on that date, in a few words.")
    start: str | None = Field(
        None,
        description="The day it starts (for a deadline or any one day, that day), written YYYY-MM-DD, or "
        + _YEARLESS
        + ", or a date-time with its offset when the input gives a time. Leave out only for a delivery whose input "
        "gives no date yet.",
    )
    end: str | None = Field(
        None, description="The last day of a range (or the end time), in the same form as start; leave out for one day."
    )
    past: bool = Field(
        False,
        description="True only when the input says the date already happened, so a day with no year takes the latest "
        "such day before the input came, not the next one.",
    )
    delivery: DeliveryIn | None = Field(
        None,
        description="For a parcel or order on its way (shipped, out for delivery, delivered); leave out otherwise.",
    )
    project: str | None = Field(None, description="Project id, if the entry belongs to one.")
    series: Annotated[str | None, RefTo("series")] = Field(
        None, description="The id of the series this entry is an instance of, if any."
    )
    where: str | None = Field(
        None, description="Where it happens, in a few words, only when the input says so; leave out otherwise."
    )
    repeat: EntryRepeat | None = Field(
        None,
        description="Leave out: only the person makes an entry repeat, from the Schedule; one from an input is "
        "refused.",
    )
    role: Literal["run", "attend", "brief_only"] | None = Field(
        None,
        description="Leave out: only the person says whether they run, attend or only want an entry in the brief, from "
        "the Schedule; one from an input is refused.",
    )
    window: bool = Field(
        False,
        description="True when the entry is a stretch of time the person does not attend at a moment: a parking "
        "reservation, a hotel stay, a rental car, a delivery window. Such an entry shows on the schedule and never "
        "makes a clash. Leave false for anything the person goes to (a meeting, a tour, a flight, a table, an "
        "appointment).",
    )
    evidence: EvidenceIn = Field(description="The exact words from the input that give the date.")

    @field_validator("start", "end")
    @classmethod
    def _readable(cls, value: str | None) -> str | None:
        return _entry_time_text(value)

    @field_validator("where")
    @classmethod
    def _one_line(cls, value: str | None) -> str | None:
        text = " ".join((value or "").split())
        return text[:200] or None

    @model_validator(mode="after")
    def _dated(self) -> EventAddOp:
        if self.start is None and self.delivery is None:
            raise ValueError("give the day it starts")
        if self.start is None and self.end is not None:
            raise ValueError("give the day it starts as well as the day it ends")
        if self.delivery is not None and self.delivery.status == "arrived":
            self.past = True  # a parcel delivered on a day with no year was delivered on its latest such day
        return self


class EventSetOp(OpModel):
    """Move a calendar entry that is in the list: a new start, a new end, or both, when the input says that real event
    now happens at another time ("the walkthrough moved to Tuesday at 3 pm"). Never add a second entry for it. Leave out
    what doesn't change. A new time as the input states it; a vague time ("next week", "later") is not one. Evidence is
    required."""

    op: Literal["event.set"]
    id: Annotated[str, RefTo("event")] = Field(description="The id of the calendar entry that moves.")
    start: str | None = Field(
        None,
        description="The new start, written YYYY-MM-DD, or "
        + _YEARLESS
        + ", or a date-time with its offset when the input gives a time; leave out when the start doesn't change.",
    )
    end: str | None = Field(
        None,
        description="The new end (the last day or moment), in the same form as start; leave out when the end doesn't "
        "change.",
    )
    past: bool = Field(
        False,
        description="True only when the input says the new time already happened, so a day with no year takes the "
        "latest such day before the input came, not the next one.",
    )
    #: For an entry that repeats, moved as a whole by the person: which of its dates the new start stands for.
    moves: SkipJsonSchema[str | None] = None
    #: Whether that date is an earlier one than the person moved, so a change made to it alone stays with it.
    moves_earlier: SkipJsonSchema[bool] = False
    evidence: EvidenceIn = Field(description="The exact words from the input that give the new time.")

    @field_validator("start", "end")
    @classmethod
    def _readable(cls, value: str | None) -> str | None:
        return _entry_time_text(value)

    @model_validator(mode="after")
    def _moves_something(self) -> EventSetOp:
        if self.start is None and self.end is None:
            raise ValueError("give the new start, the new end or both")
        return self

    def describe(self, view: Any = None) -> str | None:
        parts = [f"starts {self.start}" if self.start else None, f"ends {self.end}" if self.end else None]
        return f"Change the time of {named(view, 'event', self.id)}: " + " and ".join(p for p in parts if p)


class EventGuestsOp(OpModel):
    """Say who is on a calendar entry that is in the list, when the input says so ("lunch with Sam is confirmed", the
    guests proposed for an entry in the list and the words that show they are right). The people are then recorded as
    on it, and a proposal for it is cleared. Refused if the entry doesn't exist or is called off, or a name is not one
    known person; evidence is required."""

    op: Literal["event.guests"] = "event.guests"
    id: Annotated[str, RefTo("event")] = Field(description="The id of the calendar entry.")
    people: list[str] = Field(
        min_length=1, description="The people on it, each by name or id; each must be one known person."
    )
    evidence: EvidenceIn = Field(description="The exact words from the input that say who is on it.")

    def describe(self, view: Any = None) -> str | None:
        return f"Say who is on {named(view, 'event', self.id)}"


class EventCancelOp(OpModel):
    """Mark a calendar entry in the list called off, when a later input cancels the booking, appointment or delivery
    that entry was made from ("your reservation has been canceled"). Only an entry the assistant made from mail: never
    the person's own entry, never one a connected calendar holds (the calendar says so itself), and never one the
    person has changed. The entry stays on the schedule, struck through with the quoted words as the reason, and the
    person can Undo. Leave the entry as it is when the input leaves it unclear that it is the same booking. Evidence is
    required."""

    op: Literal["event.cancel"] = "event.cancel"
    id: Annotated[str, RefTo("event")] = Field(description="The id of the calendar entry that is called off.")
    evidence: EvidenceIn = Field(description="The exact words from the input that cancel it.")

    def describe(self, view: Any = None) -> str | None:
        return f"Call off {named(view, 'event', self.id)}"


class SeriesAddOp(OpModel):
    """A meeting or check-in that repeats, when the input says so ("every Tuesday"). `events` names existing entries
    that are instances of it. Never add one that is already in the lists. Evidence is required."""

    op: Literal["series.add"]
    title: str = Field(min_length=1, max_length=200, description="What the series is, in a few words.")
    repeats: str | None = Field(None, description="How often, in the input's words.")
    project: str | None = Field(None, description="Project id, if the series belongs to one.")
    events: list[Annotated[str, RefTo("event")]] = Field(
        default_factory=list, description="The ids of existing entries that are instances of it."
    )
    evidence: EvidenceIn = Field(description="The exact words from the input that say it repeats.")

    def describe(self) -> str | None:
        return f"Series {' '.join(self.title.split())[:60]}"


class SeriesLinkOp(OpModel):
    """Make an existing calendar entry an instance of a series, or take it out of its series (leave `series` out).
    Evidence is required."""

    op: Literal["series.link"]
    event: Annotated[str, RefTo("event")] = Field(description="The id of the calendar entry.")
    series: Annotated[str | None, RefTo("series")] = Field(
        None, description="The id of the series; leave out to take the entry out of its series."
    )
    evidence: EvidenceIn = Field(description="The exact words from the input that say so.")

    def describe(self, view: Any = None) -> str | None:
        entry = named(view, "event", self.event)
        return (
            f"Put {entry} in {named(view, 'series', self.series)}" if self.series else f"Take {entry} out of its series"
        )


class AgendaAddOp(OpModel):
    """Put an action, a question or a note on a meeting's agenda, linked to it, when the input says it is to be taken up
    at that meeting ("we'll cover it at the print sync"): the calendar entry (`event`) or the series of a repeating
    meeting (`series`), whichever the words name. The item is not changed, closed or moved; it is listed on the meeting.
    Never add one that is already on it. Evidence is required."""

    op: Literal["agenda.add"] = "agenda.add"
    event: Annotated[str | None, RefTo("event")] = Field(None, description="The id of the calendar entry.")
    series: Annotated[str | None, RefTo("series")] = Field(
        None, description="The id of the series, for a repeating meeting named in general."
    )
    action: Annotated[str | None, RefTo("action")] = Field(None, description="The id of the action to put on it.")
    question: Annotated[str | None, RefTo("question")] = Field(None, description="The id of the question to put on it.")
    note: Annotated[str | None, RefTo("note")] = Field(None, description="The id of the note to put on it.")
    text: str | None = Field(
        None, description="The words it is on the agenda under; left out, the item's own words are used."
    )
    evidence: EvidenceIn | None = Field(
        None, description="The exact words from the input that say it is for the meeting."
    )

    @model_validator(mode="after")
    def _one_meeting_one_item(self) -> AgendaAddOp:
        if (self.event is None) == (self.series is None):
            raise ValueError("name one meeting: a calendar entry or a series")
        if sum(x is not None for x in (self.action, self.question, self.note)) != 1:
            raise ValueError("name one action, question or note to put on it")
        return self

    def describe(self, view: Any = None) -> str | None:
        kind, item = next(
            (k, v) for k, v in (("action", self.action), ("question", self.question), ("note", self.note)) if v
        )
        meeting = named(view, "event", self.event) if self.event else named(view, "series", self.series)
        return f"Put {named(view, kind, item)} on the agenda of {meeting}"


class RecordSetOp(OpModel):
    """Change one field of an existing record. Allowed fields: project status, phase, target, priority, summary, parent
    (the id of the project it belongs to), language (a tag such as en-US) and owner (a person's id); action text, due,
    notes, effort_minutes (about how long it takes, in whole minutes; set at once when the words quoted say it plainly
    and nobody set one, else asked) and remind_at (when to remind the person of a to-do or a dated fact, an ISO 8601
    date-time with its offset; set at once when the quoted words hold the day); the entry (event) or series an action,
    question or fact belongs to (an id, or null); question title, text and needed_by (when it is needed: YYYY-MM-DD, or
    YYYY-MM-DDTHH:MM only when the words give a time; a vague time is left unset); person role, org, why_they_matter,
    side (personal, business or both) and relation (how they relate to the person, such as "my sister"). The new value
    must be valid for the field. Evidence is required for due, status, owners, target, owner, effort_minutes, remind_at
    and needed_by, for a project's summary and phase, and, when the input is someone else's (a mail, a page), for text,
    notes, role and why_they_matter too."""

    op: Literal["record.set"]
    kind: Literal["project", "action", "question", "person", "fact"] = Field(
        description="The kind of record to change."
    )
    id: str = Field(description="The id of the record to change.")
    field: str = Field(description="The field to set; only the fields listed for this kind are allowed.")
    value: Any = Field(description="The new value, in the field's own type; a date is written YYYY-MM-DD.")
    evidence: EvidenceIn | None = Field(
        None, description="The words that justify the change; see the fields needing it."
    )


class RecordLogOp(OpModel):
    """Add a dated line to a project's update log. The line is dated the day it is applied."""

    op: Literal["record.log"]
    project: str = Field(description="The id of the project whose log gets the line.")
    text: str = Field(min_length=1, description="The line to add.")


class DraftOfferIn(BaseModel):
    """An offer to draft a message for a to-do: whom it would be to, what it is about and the words that ask for it."""

    model_config = ConfigDict(extra="forbid")

    to: str = Field(
        min_length=1,
        description="The person the message would be to, a person the workspace knows, by name or id. Someone named "
        "only in the input, or an address found only there, is not a person it can be to: leave the offer out.",
    )
    about: str = Field(min_length=1, max_length=80, description="What the message is about, in a few plain words.")
    quote: str = Field(min_length=1, description="The exact words from the input that ask for the message.")


class ActionAddOp(OpModel):
    """A new action: something a person will do. Owners are people (name or id); leave empty if nobody is named.
    With no owner the action is made and the user is asked who does it. Evidence is required."""

    op: Literal["action.add"]
    text: str = Field(
        min_length=1, description="A verb that does something, e.g. 'Send the final file to the printer'."
    )
    owners: list[str] = Field(
        default_factory=list,
        description="The people who do it, each by name or id; empty if nobody is named. A name that isn't one "
        "known person is left open and the user is asked who it is. Only people: a shop, a company or a service "
        "never goes here.",
    )
    due: DayOrMonthDay | None = Field(
        None, description="The day it is due, if one is stated: YYYY-MM-DD, or --MM-DD when it has no year."
    )
    past: bool = Field(
        False,
        description="True only when the input says the day in `due` already happened, so a day with no year takes the "
        "latest such day before the input came.",
    )
    due_words: str | None = Field(
        None,
        max_length=120,
        description="The exact words the date comes from ('by Friday', 'early next week'), copied from the input. The "
        "rules also read them and send the answer back once when their day differs from your `due`; your date "
        "stands after that.",
    )
    promised_to: list[str] = Field(
        default_factory=list,
        description="For a promise: the people it was promised to, each by name or id (the person this app is for, "
        "when someone else promised them something). Empty for a plain to-do. Only people: a shop, a company or a "
        "service never goes here.",
    )
    basis: Literal["inferred", "said"] | None = Field(
        None,
        description="For a promise: said, when someone said it outright; inferred, when you read it between the lines.",
    )
    said_by: str | None = Field(None, description="Who said it, by name or id, when the input names them.")
    waiting_for: str | None = Field(
        None,
        max_length=200,
        description="For a promise that holds only once something happens ('once the keys arrive', 'if the board "
        "agrees'): the condition, in plain words. The action starts on hold until it is met.",
    )
    due_at_event: bool = Field(
        False,
        description="The date is the calendar entry's in `event` ('by Thursday's meeting', 'after the review'): it is "
        "due on the entry's day and moves when the entry moves.",
    )
    project: str | None = Field(None, description="Project id, if the action belongs to one.")
    filed_by: FiledByField = None
    reply: Annotated[str | None, WRITTEN] = Field(
        None,
        description="For an action that is a reply the person owes: the drafted reply, ready to copy, only when a "
        "recorded fact holds the answer. Plain words to the one who asked, as the person would write them, with a "
        "greeting by name when it is known; never a mention of facts, records or the app. Left out when nothing "
        "recorded holds the answer. It stays marked as a draft until the person approves it.",
    )
    reply_from: list[str] = Field(
        default_factory=list,
        description="The ids of the facts the answer in `reply` comes from. The person alone sees them, beside the "
        "draft.",
    )
    reply_needs: str | None = Field(
        None,
        max_length=160,
        description="For a reply the person owes whose answer nothing recorded holds: what they will have to add, in a "
        "few words that finish \"You'll need to add ...\" ('the date the proofs ship'). It never goes in `text`.",
    )
    asked: bool = Field(
        False,
        description="True only when the user, in a message they sent, asks its reader for this. `owners` is then the "
        "one reader who was asked, as the To line gives them, and the action counts as asked on the day the message "
        "was sent, so it waits for their answer. Refused for any other input and for words the message only quotes.",
    )
    reply_owed: bool = Field(
        False,
        description="True for the one action that is the reply the person owes to a message that asks them something "
        "(owned by the person). Nobody waits for a reply to automatic mail, mail the person sent or a message that "
        "says no reply is needed: leave it false for those and for any other action.",
    )
    event: Annotated[str | None, RefTo("event")] = Field(
        None, description="The calendar entry it is for, when the input ties it to one."
    )
    series: Annotated[str | None, RefTo("series")] = Field(
        None, description="The series of a repeating meeting it is for; it sits on the next instance."
    )
    cant_wait: str | None = Field(
        None,
        max_length=200,
        description="The exact words of the input in which a person says that what they ask of the user can't wait ('I "
        "need this today', 'as soon as you can'), copied. Never for an advertisement, a newsletter, an automatic "
        "notice or loud words alone.",
    )
    offer_draft: DraftOfferIn | None = Field(
        None,
        description="Only when the input asks the person for a message to someone the workspace knows (or plainly "
        "needs one) and this to-do is the writing of it: offer to draft it. Nothing is drafted by this; the person "
        "says yes first. Leave it out for a to-do that is not a message, for a newsletter or automatic mail, and for "
        "anyone not on file.",
    )
    evidence: EvidenceIn = Field(description="The exact words from the input that justify this op.")


class ActionReplyOp(OpModel):
    """Approve the drafted reply of an action as it is, or replace it with the person's own words; either marks it
    reviewed. Only the person uses it; Undo puts the reply and its mark back."""

    op: Literal["action.reply"] = "action.reply"
    id: str = Field(description="The id of the action.")
    text: Annotated[str | None, WRITTEN] = Field(
        None, min_length=1, description="The person's own wording of the reply; left out, the draft is approved."
    )

    def describe(self, view: Any = None) -> str | None:
        what = named(view, "action", self.id)
        return f"Approve the reply of {what}" if self.text is None else f"Reword the reply of {what}"


class ActionCloseOp(OpModel):
    """Close an open action the input says is done. Refused if the action doesn't exist or is already done; evidence
    is required (the input's words, or the person's note)."""

    op: Literal["action.close"]
    id: str = Field(description="The id of the open action that is done.")
    evidence: EvidenceIn | None = Field(
        None, description="The exact words from the input that justify this op; required unless the person makes it."
    )


class ActionHoldOp(OpModel):
    """Put an open action on hold: it waits for something outside the person's control and is never due, overdue or
    chased while it does. Say what it waits for in plain words. Refused if the action doesn't exist or isn't open;
    evidence is required (the input's words, or the person's note)."""

    op: Literal["action.hold"] = "action.hold"
    id: str = Field(description="The id of the open action to put on hold.")
    waiting_for: str = Field(min_length=1, max_length=200, description="What it waits for, in plain words.")
    on: str | None = Field(
        None,
        description="When the input names what blocks it, the id of that person, action or question (one the context "
        "lists); the action is then blocked on it. Leave it out when the wait is only words.",
    )
    until: date | None = Field(
        None,
        description="The day it comes back on its own, when the input gives one ('on hold until Jan 5'): a full date "
        "after today, YYYY-MM-DD. From that day, in the person's time zone, it is due and chased again by its own "
        "dates. Leave it out when no day is given.",
    )
    evidence: EvidenceIn | None = Field(
        None, description="The exact words from the input that justify this op; required unless the person makes it."
    )

    def describe(self, view: Any = None) -> str | None:
        return f"Pause {named(view, 'action', self.id)}"


class ActionUnholdOp(OpModel):
    """Take an action off hold when the input says the thing it was waiting for has happened: it is due, chased and
    shown again by its own due date. Refused if the action doesn't exist, isn't open or isn't on hold; evidence is
    required (the input's words, or the person's note)."""

    op: Literal["action.unhold"] = "action.unhold"
    id: str = Field(description="The id of the action that is on hold and no longer waits.")
    due_words: str | None = Field(
        None, max_length=120, description="The exact words of its new date, when the input gives one ('by Monday')."
    )
    due: DayOrMonthDay | None = Field(
        None,
        description="Its new date, when there are no words to read it from: YYYY-MM-DD, or --MM-DD when it has no "
        "year.",
    )
    past: bool = Field(
        False, description="True only when the input says the day in `due` already happened (a day with no year)."
    )
    evidence: EvidenceIn | None = Field(
        None, description="The exact words from the input that justify this op; required unless the person makes it."
    )

    def describe(self, view: Any = None) -> str | None:
        return f"Resume {named(view, 'action', self.id)}"


class ActionOwnersOp(OpModel):
    """Change who owes an open action, when the input says so ("the invitations are Dana's to send, not mine", "Marco
    will take the crates instead"): the owners given replace the ones it has. An action still waiting for an owner gets
    them and opens, and its "Pick an owner" question is answered. Evidence is required (the input's words, or the
    person's note)."""

    op: Literal["action.owners"] = "action.owners"
    id: str = Field(description="The id of the open action, or of one waiting for an owner.")
    owners: list[str] = Field(min_length=1, description="Who owes it now, by name or id (the user's id for I and me).")
    evidence: EvidenceIn | None = Field(
        None, description="The exact words from the input that say who owes it; required unless the person makes it."
    )

    def describe(self, view: Any = None) -> str | None:
        return f"Change who owes {named(view, 'action', self.id)}"


class ActionDropOp(OpModel):
    """Drop an action that is no longer needed, with the reason. It stays on record as dropped: never done, never
    credited to its owners, never chased, and gone from to-do lists. Refused if the action doesn't exist or is already
    done or dropped; evidence is required (the input's words, or the person's note). When the words say it moved into
    a meeting ("we'll cover it at the print sync"), name that meeting in `event` or `series`: the action is put on its
    agenda, linked, so it isn't lost."""

    op: Literal["action.drop"] = "action.drop"
    id: str = Field(description="The id of the action that is no longer needed.")
    reason: str = Field(min_length=1, max_length=500, description="Why it is no longer needed, in plain words.")
    evidence: EvidenceIn | None = Field(
        None, description="The exact words from the input that justify this op; required unless the person makes it."
    )
    event: Annotated[str | None, RefTo("event")] = Field(
        None, description="The id of the calendar entry it moved into, when the words say it did."
    )
    series: Annotated[str | None, RefTo("series")] = Field(
        None,
        description="The id of the series of a repeating meeting it moved into, when the words name it in general.",
    )

    @model_validator(mode="after")
    def _one_meeting(self) -> ActionDropOp:
        if self.event is not None and self.series is not None:
            raise ValueError("name one meeting: a calendar entry or a series")
        return self

    def describe(self, view: Any = None) -> str | None:
        return f"Drop {named(view, 'action', self.id)}"


class ActionMoveOp(OpModel):
    """The input says an open action's date changed: give the new date's exact words, or a date. Refused if the action
    doesn't exist or isn't open; evidence is required (the input's words, or the person's note)."""

    op: Literal["action.move"] = "action.move"
    id: str = Field(description="The id of the open action whose date changed.")
    due_words: str | None = Field(
        None, max_length=120, description="The exact words of the new date, copied from the input ('next Tuesday')."
    )
    due: DayOrMonthDay | None = Field(
        None,
        description="The new date, when there are no words to read it from: YYYY-MM-DD, or --MM-DD when it has no "
        "year.",
    )
    past: bool = Field(
        False, description="True only when the input says the day in `due` already happened (a day with no year)."
    )
    evidence: EvidenceIn | None = Field(
        None, description="The exact words from the input that justify this op; required unless the person makes it."
    )

    @model_validator(mode="after")
    def _a_date(self) -> ActionMoveOp:
        if not (self.due_words or "").strip() and self.due is None:
            raise ValueError("give the new date's words or the date")
        return self

    def describe(self, view: Any = None) -> str | None:
        return f"Move the date of {named(view, 'action', self.id)}"


class ActionTieOp(OpModel):
    """Tie an open action to the calendar entry it is due at, when the words or the calendar show it is that entry
    ("the contract is due at the print sync", an entry proposed for it in the list of open actions): the action is then
    due on the entry's day and moves with the entry, and is told when the entry is called off. Refused if the action
    doesn't exist or isn't open, or the entry doesn't exist or is called off; evidence is required."""

    op: Literal["action.tie"] = "action.tie"
    id: str = Field(description="The id of the open action that is due at the entry.")
    event: Annotated[str, RefTo("event")] = Field(description="The id of the calendar entry it is due at.")
    evidence: EvidenceIn | None = Field(
        None, description="The exact words from the input that justify this op; required unless the person makes it."
    )

    def describe(self, view: Any = None) -> str | None:
        return f"Tie {named(view, 'action', self.id)} to {named(view, 'event', self.event)}"


class ActionRepeatOp(OpModel):
    """Set how an open action repeats, or stop it repeating. There are three shapes. To stop it repeating, leave out
    `rule`, `phrase`, `start` and `words`. To set one from a rule, give the repeat rule the grammar read from the
    person's words (`rule`), the words themselves (`phrase`) and the day of the first occurrence (`start`, the
    action's own due day when it has one); the rule must be one the repeat grammar can say back, or the op is
    refused. To set one from an input's words, give only `words`, copied exactly from the input: the engine reads
    them with the repeat grammar from the action's due day (else the day the input was received), and words it
    can't read repeat nothing and refuse only this op. `id` may be `@<n>`: the action made by op `n` of the same
    answer (counting from 0), which must be an `action.add` earlier in the list. When the action has no due day it is
    due on the first day of the repeat. Refused if the action doesn't exist or isn't open. From the person it applies
    at once, and so does one an input's words say plainly; words that aren't sure are asked about. Evidence is
    required from the assistant: the exact words from the input that say it repeats."""

    op: Literal["action.repeat"] = "action.repeat"
    id: str = Field(description='The id of the open action, or "@<n>" for the action made by op n of this answer.')
    rule: str | None = Field(
        None,
        max_length=200,
        description="The repeat rule (an iCalendar RRULE value) the phrase reads as; left out to stop repeating.",
    )
    phrase: str | None = Field(
        None, min_length=1, max_length=120, description="The words the repeat was read from, as written."
    )
    start: DayOrMonthDay | None = Field(
        None, description="The day of the first occurrence, YYYY-MM-DD or --MM-DD with no year; a rule needs one."
    )
    words: str | None = Field(
        None,
        min_length=1,
        max_length=120,
        description='The input\'s exact words that say how often it repeats ("every Friday"), copied from the input '
        "with no other words; give these instead of a rule, a phrase and a start.",
    )
    evidence: EvidenceIn | None = Field(
        None, description="The exact words from the input that justify this op; required unless the person makes it."
    )

    @model_validator(mode="after")
    def _one_shape(self) -> ActionRepeatOp:
        by_rule = [self.rule is not None, bool((self.phrase or "").strip()), self.start is not None]
        by_words = bool((self.words or "").strip())
        if by_words and any(by_rule):
            raise ValueError("give the words of a repeat, or its rule, words and first day; not both")
        if any(by_rule) and not all(by_rule):
            raise ValueError("a repeat needs its rule, its words and its first day; leave all three out to stop it")
        if self.words is not None and not by_words:
            raise ValueError("the words of a repeat can't be empty; leave them out to stop it")
        # The words come from the input: they sit inside the quoted evidence, which the applier finds in the input.
        if by_words and self.evidence is not None:
            said = " ".join(self.evidence.quote.split()).casefold()
            if " ".join((self.words or "").split()).casefold() not in said:
                raise ValueError("the words of a repeat are copied from the quoted evidence; these aren't in it")
        if self.id.startswith("@") and not re.fullmatch(r"@\d{1,3}", self.id):
            raise ValueError('a to-do made in the same answer is named "@" and the number of the op that adds it')
        return self

    def describe(self, view: Any = None) -> str | None:
        what = "the new to-do" if self.id.startswith("@") else named(view, "action", self.id)
        if self.words is not None:
            return f"Make {what} repeat: {self.words}"
        return f"Stop {what} repeating" if self.rule is None else f"Make {what} repeat"


class ActionPartOp(OpModel):
    """The input says part of an open action was delivered: say what was delivered and what is left. What was
    delivered is credited in its news; the action's text becomes what is left, which stays open. Refused if the action
    doesn't exist or isn't open; evidence is required (the input's words, or the person's note)."""

    op: Literal["action.part"] = "action.part"
    id: str = Field(description="The id of the open action that was partly delivered.")
    delivered: str = Field(min_length=1, max_length=300, description="What was delivered, in plain words.")
    left: str = Field(min_length=1, max_length=300, description="What is left to do, starting with a verb.")
    evidence: EvidenceIn | None = Field(
        None, description="The exact words from the input that justify this op; required unless the person makes it."
    )

    def describe(self, view: Any = None) -> str | None:
        return f"Mark part of {named(view, 'action', self.id)} delivered"


class ActionNewsOp(OpModel):
    """News about an open action that doesn't end it or change its date, such as a reply that didn't answer or a
    notice: it stays open and says what was heard. Refused if the action doesn't exist or isn't open; evidence is
    required."""

    op: Literal["action.news"] = "action.news"
    id: str = Field(description="The id of the open action the news is about.")
    text: str = Field(min_length=1, max_length=300, description="What was heard, in plain words.")
    evidence: EvidenceIn = Field(description="The exact words from the input that justify this op.")
    reply: bool = Field(
        False,
        description="True only when this is a reply from the person the to-do waits on that doesn't answer it: an "
        "acknowledgement, thanks, a deferral or a change of subject. A notice, a status change or an update from "
        "anyone else is news with this false.",
    )

    def describe(self, view: Any = None) -> str | None:
        return f"Add news to {named(view, 'action', self.id)}"


class WouldChange(BaseModel):
    """What a question's answer would change: a field of a record, a setting, or the owner of an item."""

    model_config = ConfigDict(extra="forbid")

    what: Literal["field", "setting", "owner"] = Field(
        description="field: a field of a record. setting: one of the app's settings. owner: who owns an item."
    )
    record: str | None = Field(None, description="For field or owner: the id of the record it changes.")
    field: str | None = Field(None, description="For field: the name of the field.")
    setting: str | None = Field(None, description="For setting: the setting's code from the settings list.")

    @model_validator(mode="before")
    @classmethod
    def _plain_shapes(cls, data: Any) -> Any:
        """Accept the plain shapes that mean the same thing: another name for the record, the kind left out when the
        other keys say it, and a field written as "record.field"."""
        if not isinstance(data, dict):
            return data
        data = dict(data)
        for alias in ("record_id", "target", "id", "item"):
            if alias in data and "record" not in data:
                data["record"] = data.pop(alias)
        if isinstance(data.get("what"), str):
            data["what"] = data["what"].strip().lower()
        elif "what" not in data:
            if data.get("setting"):
                data["what"] = "setting"
            elif data.get("record") and data.get("field"):
                data["what"] = "field"
        if data.get("what") == "field" and not data.get("record") and isinstance(data.get("field"), str):
            head, dot, tail = data["field"].partition(".")
            if dot and head and tail:
                data["record"], data["field"] = head, tail
        return data

    @model_validator(mode="after")
    def _names_it(self) -> WouldChange:
        if self.what == "field" and not (self.record and self.field):
            raise ValueError("a field names its record and its field")
        if self.what == "owner" and not self.record:
            raise ValueError("an owner names the item")
        if self.what == "setting" and not self.setting:
            raise ValueError("a setting names its code")
        return self


class ConflictSideIn(BaseModel):
    """One side of a conflict a question is about: where it was said, by whom, when, and the exact words."""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(
        description='The record or document the words are from, by its id from the lists you were given, or "input" '
        "for the input being read. Never the assistant's own summary of a record."
    )
    author: str = Field(min_length=1, description="Who said or wrote it, by name or id, as the source gives it.")
    date: date_type = Field(description="The day it was said or written, as the source gives it (YYYY-MM-DD).")
    quote: str = Field(
        min_length=3,
        description="The exact words of this side, copied from that source. A quote that isn't in the source is "
        "refused.",
    )


class QuestionAddOp(OpModel):
    """A question for a person, written for its reader. A decision is a question to whoever decides, the user when
    nobody is named. A question to anyone else needs at least one link the recipient can open."""

    op: Literal["question.add"]
    to: str = Field(
        "", description="The person, by name or id. Leave it out only for a decision or a `term`, which go to the user."
    )
    title: str = Field("", description="The question in one line. Leave it out when `term` is set: the app writes it.")
    text: Annotated[str, WRITTEN] = Field("", description="The detail the reader needs to answer.")
    links: list[LinkIn] = Field(default_factory=list, description="Pages the reader can open to see what it is about.")
    project: str | None = Field(None, description="Project id, if the question is about one.")
    filed_by: FiledByField = None
    event: Annotated[str | None, RefTo("event")] = Field(
        None, description="The calendar entry it is for, when the input ties it to one."
    )
    series: Annotated[str | None, RefTo("series")] = Field(
        None, description="The series of a repeating meeting it is for; it sits on the next instance."
    )
    asks_about: Literal["date", "decision", "design", "mistake", "sender", "other"] = Field(
        "other",
        description="What the question asks about: date (chasing when something will be done, or a promise), "
        "decision, design (how they do their own work, or its detail), mistake (an apparent contradiction with a "
        "recorded decision or fact: link both sides), sender (who the input is from, or whether it is really from "
        "who it says; the answer has the input read again), or other.",
    )
    kind: Literal["question", "decision"] = Field(
        "question",
        description="question: an ordinary question. decision: a choice for whoever decides, the user when nobody is "
        "named.",
    )
    matters_for: str | None = Field(
        None,
        description="For a question to anyone but the user: which of the user's decisions, designs or dated items "
        "depends on the answer, by id or in words. Without one the question isn't asked: record it as a fact instead "
        "and say so in the change's note.",
    )
    would_change: WouldChange | None = Field(
        None,
        description="What the answer would change: a field of a record (what: field, record, field), a setting "
        "(what: setting, setting), or the owner of an item (what: owner, record). A question whose answer would "
        "change nothing concrete isn't asked: record what was learned as a fact or a note instead.",
    )
    asker: str | None = Field(
        None,
        description='Who asked it, by name or id, when the input says who put the question to the user ("Ana asks '
        "which trim size to use\"). Leave it out when the input doesn't say; never guess.",
    )
    sides: list[ConflictSideIn] = Field(
        default_factory=list,
        description="For a question about a conflict (asks_about mistake): each side, with the record or document its "
        "words are from, its author, its date and the exact words. Two or more. Put each side's words in the "
        "question's text, quoted, and never describe a side in your own words as if a source said them (not "
        '"the direction recorded"): the reader must see whose words each is.',
    )
    term: str | None = Field(
        None,
        description="A question to the user asking what a word or acronym means here: the word, copied from the "
        '"unknown_words" block of the request. The title and text are then written for you and the question goes '
        "to the user. Leave it out for every other question.",
    )

    @model_validator(mode="after")
    def _a_title_unless_a_term(self) -> QuestionAddOp:
        """Every question has a title, except one asking what a word means, whose title the app writes."""
        if not self.term and not self.title.strip():
            raise ValueError("title: give the question in one line")
        return self

    @model_validator(mode="after")
    def _someone_to_ask(self) -> QuestionAddOp:
        """A decision with nobody named, and a word's meaning, are asked of the user; any other question says whom."""
        if not self.to.strip():
            if self.kind != "decision" and not self.term:
                raise ValueError("to: name the person the question is for")
            self.to = "me"
        return self


class QuestionUpdateOp(OpModel):
    """Reword a question: its title, its text or both. Only the person uses it; Undo puts the old wording back."""

    op: Literal["question.update"] = "question.update"
    id: str = Field(description="The id of the question.")
    title: str | None = Field(None, min_length=1, description="The new title.")
    text: str | None = Field(None, description="The new text.")
    read_version: ReadVersionField = None

    @model_validator(mode="after")
    def _changes_something(self) -> QuestionUpdateOp:
        if self.title is None and self.text is None:
            raise ValueError("name what to change")
        return self

    def describe(self, view: Any = None) -> str | None:
        return f"Reword {named(view, 'question', self.id)}"


class QuestionKeepOpenOp(OpModel):
    """Say why the question whose answer you are judging stays open. Either the answer depends on material you weren't
    given and names no link or file ("See my comment on the ticket"): give each place that points at it in `unread`. Or
    it says the question can't be answered until something has happened ("The parcel hasn't come yet, so I can't say"):
    give those words in `waits_for`, and the question is asked again when there is news of it, or in a few days. Copy
    the words exactly from the answer. It only records that; it never closes the question, changes its words, or reads
    anything. Only for the question whose answer you are judging."""

    op: Literal["question.keep_open"] = "question.keep_open"
    id: str = Field(description="The id of the question whose answer you are judging.")
    unread: list[str] = Field(
        default_factory=list,
        max_length=10,
        description="The words of the answer that point at material you weren't given, each copied exactly from it.",
    )
    waits_for: str | None = Field(
        None,
        min_length=1,
        max_length=300,
        description="The words of the answer that say what has to happen before it can be answered, copied exactly.",
    )

    @field_validator("unread")
    @classmethod
    def _each_has_words(cls, value: list[str]) -> list[str]:
        if any(not words.strip() or len(words) > 300 for words in value):
            raise ValueError("give each place in the answer as a few words, copied exactly")
        return value

    @model_validator(mode="after")
    def _says_why(self) -> QuestionKeepOpenOp:
        if not self.unread and not (self.waits_for or "").strip():
            raise ValueError("say why it stays open: the words that point at what wasn't read, or what it waits for")
        return self

    def describe(self, view: Any = None) -> str | None:
        return f"Keep open: {named(view, 'question', self.id)}"


class QuestionMoveOp(OpModel):
    """Ask someone else instead: the question goes to another person, by name or id, and keeps its kind: a decision
    stays a decision for the new person. Only the person uses it; Undo sends it back to the one it was for."""

    op: Literal["question.move"] = "question.move"
    id: str = Field(description="The id of the question.")
    to: str = Field(min_length=1, description="The person it goes to now, by name or id.")

    def describe(self, view: Any = None) -> str | None:
        return f"Ask someone else instead: {named(view, 'question', self.id)}"


class QuestionDropOp(OpModel):
    """Drop a question that isn't needed, with the reason. It stays on record as dropped; Undo opens it again. Use it
    only when the input or the person's note says the question is no longer needed; evidence is required."""

    op: Literal["question.drop"] = "question.drop"
    id: str = Field(description="The id of the question.")
    reason: str = Field(min_length=1, max_length=500, description="Why it is dropped, in plain words.")
    evidence: EvidenceIn | None = Field(
        None, description="The exact words from the input that justify this op; required unless the person makes it."
    )

    def describe(self, view: Any = None) -> str | None:
        return f"Drop {named(view, 'question', self.id)}"


class QuestionAskAgainOp(OpModel):
    """Open a dropped question again, so it is asked as it was. Only the person uses it (the assistant never asks
    again what the person dropped); Undo drops it again."""

    op: Literal["question.ask_again"] = "question.ask_again"
    id: str = Field(description="The id of the dropped question.")

    def describe(self, view: Any = None) -> str | None:
        return f"Ask again: {named(view, 'question', self.id)}"


class QuestionMarkSentOp(OpModel):
    """Record that the person already sent an open question themselves, the day they did (today when left out). The
    person uses it, or the assistant when the person's own note says they asked; Undo makes it open again."""

    op: Literal["question.mark_sent"] = "question.mark_sent"
    id: str = Field(description="The id of the open question.")
    on: date | None = Field(None, description="The day it was sent, written YYYY-MM-DD; today when left out.")

    def describe(self, view: Any = None) -> str | None:
        return f"Mark {named(view, 'question', self.id)} as sent"


class QuestionDoneOp(OpModel):
    """Record the answer to an open question and close it. Also records the answer as a fact. Refused if the question
    doesn't exist or is already closed; evidence is required."""

    op: Literal["question.done"]
    id: str = Field(description="The id of the open question that was answered.")
    answer: str = Field(min_length=1, description="The answer, in words.")
    evidence: EvidenceIn = Field(description="The exact words from the input that justify this op.")


class PersonAddOp(OpModel):
    """Someone the input names who isn't on file yet. From outside content they are added when the person has written to
    them; anyone else is left out and nobody is asked, though a to-do that names them asks who they are."""

    op: Literal["person.add"]
    full_name: str = Field(min_length=1, description="The person's full name.")
    role: str | None = Field(None, description="Their job or part in the work, if stated.")
    org: str | None = Field(None, description="The organization they work for, if stated.")
    aliases: list[str] = Field(default_factory=list, description="Other names the input uses for them.")
    first_name: str | None = Field(
        None, description="The name a greeting to them uses, if the input shows how they sign it."
    )
    #: The people on file with the same name whom the person said they are not; from anyone else it is not kept.
    not_same_as: SkipJsonSchema[list[str]] = Field(default_factory=list)


class PersonContactOp(OpModel):
    """A way to reach a person that the input gives, such as a phone number or an address in their signature. It is
    added at once when they have none of that kind, nobody else on file has it, and it comes in the person's own words
    or from a sender on file whose mail was proved to be theirs, about nobody else. Anything else is asked: a detail
    from outside content would otherwise become a way to reach someone. Confirming adds the detail to those of that kind
    the person already has (one they already have is left as it is). The kind is one of the contact kinds the workspace
    offers; evidence is required."""

    op: Literal["person.contact"] = "person.contact"
    person: str = Field(description="The id of the person the detail belongs to.")
    kind: str = Field(min_length=1, description="What the detail is: one of the contact kinds listed in the request.")
    value: str = Field(min_length=1, max_length=300, description="The detail itself, as the input gives it.")
    evidence: EvidenceIn | None = Field(
        None, description="The exact words from the input that give it; required unless the person makes it."
    )

    @field_validator("value", mode="after")
    @classmethod
    def _one_line(cls, value: str) -> str:
        text = " ".join(value.split())
        if not text:
            raise ValueError("name the detail")
        return text

    def describe(self, view: Any = None) -> str | None:
        return f"Add a {self.kind} for {named(view, 'person', self.person)}"


class PersonAwayOp(OpModel):
    """A period a person is away that the input states ("I'm out Nov 20-24", "Sam is on leave until the 3rd"): its first
    day, its last day (leave it out for one day) and a label such as vacation. When the input says they are out with no
    return date ("out until further notice", "back date unknown"), set `open` and leave the last day out: they count as
    away from the first day on until a return date comes. When a return date comes for such a period, give the same
    first day and the last day: it replaces the open one. Days away change who a to-do is given to and on which day, so
    give every day as a full date, and only for words that say the person is away. Evidence is required unless the
    person makes it. It adds to the days the person is already away and never removes one."""

    op: Literal["person.away"] = "person.away"
    person: str = Field(description="The id of the person who is away.")
    start: DayOrMonthDay = Field(description="The first day away, YYYY-MM-DD, or " + _YEARLESS + ".")
    end: DayOrMonthDay | None = Field(
        None, description="The last day away, YYYY-MM-DD or --MM-DD; left out for a single day."
    )
    past: bool = Field(
        False,
        description="True only when the input says the days already happened, so a day with no year takes the latest "
        "such day before the input came.",
    )
    label: str | None = Field(None, max_length=80, description="What it is, in plain words (vacation, leave).")
    open: bool = Field(
        False,
        description="True only when the input says the person is out with no return date; then leave `end` out.",
    )
    evidence: EvidenceIn | None = Field(
        None, description="The exact words from the input that give it; required unless the person makes it."
    )

    @model_validator(mode="after")
    def _in_order(self) -> PersonAwayOp:
        # A day with no year is placed by the applier, which checks the order once both have their year.
        if isinstance(self.start, date) and isinstance(self.end, date) and self.end < self.start:
            raise ValueError("the last day away can't come before the first")
        if self.open and self.end is not None:
            raise ValueError("away with no return date has no last day")
        return self

    def describe(self, view: Any = None) -> str | None:
        return f"Note that {named(view, 'person', self.person)} is away"


class AwayReadOp(OpModel):
    """The engine reads one entry of an absence calendar into the days a person is away: it adds the period, moves it
    when the entry moved, or removes it when the entry was called off. The period keeps only its days, a label from the
    workspace's away words, and which source and entry it came from; a period the person has edited is theirs and is
    left as it is. Only the engine's own absence reading uses it; Undo takes the change back."""

    op: Literal["away.read"] = "away.read"
    person: str = Field(description="The id of the person who is away.")
    source: str = Field(min_length=1, description="The id of the absence calendar.")
    entry: str = Field(min_length=1, description="The entry's key in that calendar.")
    series: str | None = Field(None, description="The key of the entry's series.")
    start: date = Field(description="The first day away.")
    end: date | None = Field(None, description="The last day away; empty for a single day.")
    label: str | None = Field(None, max_length=80, description="An away word from the entry's title, if it had one.")
    gone: bool = Field(False, description="The entry was called off or removed: take its period away.")

    @model_validator(mode="after")
    def _in_order(self) -> AwayReadOp:
        if self.end is not None and self.end < self.start:
            raise ValueError("the last day away can't come before the first")
        return self

    def describe(self, view: Any = None) -> str | None:
        who = named(view, "person", self.person)
        return f"Take {who}'s days away off the calendar" if self.gone else f"Note that {who} is away"


class WeekRowIn(BaseModel):
    """One row of the week ahead as the assistant gives it: the day or window, a few words and the record it comes
    from."""

    model_config = ConfigDict(extra="forbid")

    from_day: date = Field(description="The day it falls on, or the first day of its window (YYYY-MM-DD).")
    to_day: date | None = Field(None, description="The last day of its window; leave out for a single day.")
    words: str = Field(min_length=1, max_length=160, description="A few words on what it is and why it matters.")
    source: str = Field(min_length=1, description="The id of the record it comes from, exactly as the packet lists it.")

    @model_validator(mode="after")
    def _in_order(self) -> WeekRowIn:
        if self.to_day is not None and self.to_day < self.from_day:
            raise ValueError("the last day of a window can't come before the first")
        return self


class WeekReadOp(OpModel):
    """The assistant's reading of the coming week, kept on the person's record for the week: one sentence and one row
    for each thing that happens in it. Every row names a record that exists and falls in the week, each record has one
    row, nothing Today already holds a line for is repeated, and there are at most the configured number of rows.
    The week is the one the request is for."""

    op: Literal["week.read"] = "week.read"
    sentence: str = Field(min_length=1, max_length=400, description="One sentence that reads the week as a whole.")
    rows: list[WeekRowIn] = Field(default_factory=list, description="One row for each thing that happens in the week.")

    def describe(self, view: Any = None) -> str | None:
        return "Read the week ahead"


class GoalIn(BaseModel):
    """One goal the assistant offers for the week: a few plain words and the record it comes from."""

    model_config = ConfigDict(extra="forbid")

    words: str = Field(min_length=1, max_length=200, description="The goal, in a few plain words.")
    source: str | None = Field(
        None,
        description="The id of the to-do, promise or calendar entry the goal comes from, exactly as the packet lists "
        "it; leave out for a goal that comes from several.",
    )


class WeekGoalsOp(OpModel):
    """The assistant's offer of goals for the coming week, kept on the person's record for the week: what matters most
    in it, read from their open items due in the week, the promises, the calendar and the goals they kept before. Each
    goal that names a record names one the packet listed; there are at most the configured most goals; none is the
    right offer for a week with nothing that matters. The offer is never a confirmed goal: the person confirms,
    changes or drops it. The week is the one the request is for."""

    op: Literal["week.goals"] = "week.goals"
    goals: list[GoalIn] = Field(default_factory=list, description="The goals offered, the most important first.")

    def describe(self, view: Any = None) -> str | None:
        return "Offer goals for the week"


class RequestNeedsSideOp(OpModel):
    """Say that the person asked for work that would reach someone else (a message, a question, a report) and that the
    note is on no side: the run read the whole workspace for the person alone, so it makes none of that work here. Give
    `wants`, one short plain sentence of the work asked for. The engine records it, asks the person which side it is
    for and, once they pick, a drafting run limited to that side writes it; never name a side. Everything else the run
    proposes (filing, to-dos, notes) is unaffected. Offered only to a run on no side."""

    op: Literal["request.needs_side"] = "request.needs_side"
    wants: str = Field(
        min_length=1, max_length=200, description="One short plain sentence of the outward work the person asked for."
    )

    def describe(self, view: Any = None) -> str | None:
        return "Ask which side the work is for"


class RequestPickSideOp(OpModel):
    """The person's pick of the side the outward work a run on no side asked for is for: it sets the side and queues a
    drafting run limited to that side, with the person's own words and what was asked. With no side it leaves the work,
    and nothing is drafted. Only the person makes it. Undo takes it back while the drafting run has not started."""

    op: Literal["request.pick_side"] = "request.pick_side"
    id: str = Field(description="The id of the request that asked which side.")
    side: str | None = Field(
        None, description="The side picked (the id of its top project); leave out to leave it with no side."
    )

    def describe(self, view: Any = None) -> str | None:
        return "Pick the side for work that was asked" if self.side else "Leave work that was asked for no side"


class ActionCreateDraftOp(OpModel):
    """The person's own go to write the message the assistant offered for a to-do: it queues one drafting run,
    limited to the to-do's side and offered only `act.draft`, whose request is this go. It carries the offer as the
    person saw it (`seen`); if the recipient or the to-do's side changed since, it is refused and nothing is queued. A
    second one for the same offer queues nothing more. Only the person makes it. Undo takes it back while the run has
    not started."""

    op: Literal["action.create_draft"] = "action.create_draft"
    id: str = Field(description="The id of the to-do that carries the offer.")
    seen: str = Field(min_length=1, description="The version of the offer the person saw, as the screen gave it.")

    def describe(self, view: Any = None) -> str | None:
        return f"Create the draft offered for {named(view, 'action', self.id)}"


class ActionDeclineDraftOp(OpModel):
    """The person's "Not now" to the message the assistant offered for a to-do: the offer is taken away, the to-do stays
    open and nothing is drafted. It records that the person put the offer off. Only the person makes it. Undo puts the
    offer back."""

    op: Literal["action.decline_draft"] = "action.decline_draft"
    id: str = Field(description="The id of the to-do that carries the offer.")

    def describe(self, view: Any = None) -> str | None:
        return f"Put off the draft offered for {named(view, 'action', self.id)}"


class PersonFactsSideOp(OpModel):
    """The person's own answer to which side a person's role, organization, team, stance and reason they matter hold
    for, when that person is on two or more sides: one of the sides they are on, or `all`. Until it is said, those
    values apply to no side's work. Only the person's own choice makes it. Undo takes it back."""

    op: Literal["person.facts_side"] = "person.facts_side"
    id: str = Field(description="The id of the person.")
    side: str = Field(description="The side they hold for (the id of its top project), or `all` for every side.")

    def describe(self, view: Any = None) -> str | None:
        return f"Say which side the details of {named(view, 'person', self.id)} are for"


class PersonJoinOp(OpModel):
    """The person's own choice to put someone already saved on one of their sides, with what they are there (design
    6.34): their roles, organization, team, stance and why they matter on that side. Only the person makes it. Undo
    takes them off again."""

    op: Literal["person.join"] = "person.join"
    id: str = Field(description="The id of the person.")
    side: str = Field(description="The side (the id of its top project).")
    fields: dict[str, Any] = Field(
        default_factory=dict,
        description="What they are on that side: roles (a list of {name, note}), org, team, stance, why_they_matter, "
        "track_only, since.",
    )

    def describe(self, view: Any = None) -> str | None:
        return f"Add {named(view, 'person', self.id)} to {named(view, 'project', self.side)}"


class PersonMembershipOp(OpModel):
    """The person's own change to what someone is on one side (design 6.34): the fields named are replaced on that
    side's membership, and no other side's changes. Only the person makes it. Undo takes it back."""

    op: Literal["person.membership"] = "person.membership"
    id: str = Field(description="The id of the person.")
    side: str = Field(description="The side (the id of its top project).")
    fields: dict[str, Any] = Field(
        description="The fields to set: roles (a list of {name, note}), org, team, stance, why_they_matter, "
        "track_only, since."
    )
    read_version: ReadVersionField = None

    def describe(self, view: Any = None) -> str | None:
        return f"Change what {named(view, 'person', self.id)} is on {named(view, 'project', self.side)}"


class PersonLeaveOp(OpModel):
    """The person's own choice to take someone off one of their sides: that side's membership goes, the person record
    stays, and what that side holds that names them keeps naming them. Only the person makes it. Undo puts them back."""

    op: Literal["person.leave"] = "person.leave"
    id: str = Field(description="The id of the person.")
    side: str = Field(description="The side (the id of its top project).")

    def describe(self, view: Any = None) -> str | None:
        return f"Take {named(view, 'person', self.id)} off {named(view, 'project', self.side)}"


class QuestionAllowSidesOp(OpModel):
    """The person's explicit allowance of the information a question uses from sides other than its own: exactly the
    added sides it names (and `unknown` when it may use a side that could not be told), so that a message with it can be
    copied and marked sent. With none named it takes an allowance back. It covers the question only as it is now: a
    change to its words voids it. Only the person's own choice makes it. Undo takes it back."""

    op: Literal["question.allow_sides"] = "question.allow_sides"
    id: str = Field(description="The id of the question.")
    sides: list[str] = Field(
        default_factory=list, description="The added sides allowed, by side id: exactly the ones the question has."
    )
    unknown: bool = Field(False, description="Whether a side that could not be told is allowed as well.")
    read_version: ReadVersionField = None

    def describe(self, view: Any = None) -> str | None:
        return f"Allow information from other sides in {named(view, 'question', self.id)}"


class AreaItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["action", "question", "fact", "event"] = Field(description="What kind of record it is.")
    id: str = Field(min_length=1, description="Its id, exactly as the packet lists it.")


class AreaIn(BaseModel):
    """One area of the person's life the assistant offers: its name, why, and the items it would take."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        min_length=1,
        max_length=60,
        description="The area's name, by what its items are about (a hobby, a household matter, a part of life), "
        "never a shop, a service or a sender.",
    )
    why: str = Field(
        min_length=1, max_length=240, description="In a sentence, why these items belong together as one area of life."
    )
    items: list[AreaItemIn] = Field(min_length=1, description="The items it would take, from the packet's list only.")


class AreaOfferOp(OpModel):
    """The assistant's offer of areas of the person's life, read from items filed under their personal project that
    share a word: for each, a name by what the items are about, a reason and the items it would take, whichever shop or
    sender they came from. Every item is one the packet listed and goes in one offer at most, an area is never named for
    a shop, a service, a sender or a person, and none is the right answer when the items do not make an area. Offers
    wait for the person's yes; nothing is moved until they keep one."""

    op: Literal["area.offer"] = "area.offer"
    areas: list[AreaIn] = Field(default_factory=list, description="The areas offered; none when none stands.")

    def describe(self, view: Any = None) -> str | None:
        return "Offer areas of your life"


class PersonOfferIn(BaseModel):
    """One person the assistant offers to add: who, the address, and why they are someone the person deals with."""

    model_config = ConfigDict(extra="forbid")

    address: str = Field(min_length=3, description="Their address, exactly as the list shows it.")
    name: str = Field(
        min_length=1,
        max_length=80,
        description="The name to add them under, as the list shows it: a person's own, never a business's.",
    )
    why: str = Field(
        min_length=1,
        max_length=240,
        description="In a sentence, why this is someone the person deals with, from the counts and the name.",
    )
    relation: str | None = Field(
        None,
        max_length=60,
        description="How they relate to the user in a few plain words ('your accountant'), only when the counts and "
        "the name make it plain; leave it out otherwise. Never a guess about private life.",
    )


class PersonKeepOfferOp(OpModel):
    """The person keeps someone the assistant offered (a person.offer): they are added to the people on file with the
    relation the offer gave and the sides of the accounts their mail came from, and the offer is settled, all in one
    change. Only the person makes it, from their own screen; the assistant never does."""

    op: Literal["person.keep_offer"] = "person.keep_offer"
    offer: str = Field(description="The id of the offer being kept.")
    sides: list[str] | None = Field(
        None,
        description="The ids of the sides to put them on when the person chose; none puts them on the sides their mail "
        "came from.",
    )
    side: Literal["personal", "business", "both"] | None = Field(
        None, description="The side of life to put them on, by word, when the person chose that way instead of `sides`."
    )

    def describe(self, view: Any = None) -> str | None:
        return "Add someone the assistant offered"


class PersonOfferOp(OpModel):
    """The assistant's offer of people to add, read from the contact tally: each is an address the packet listed that is
    not on file and was not offered or left out before, with the reason. It is for someone who is a person to the
    user (a colleague, a client, a tradesperson, a relative, a recruiter), whatever shape their address or the name
    they write under has; it is never for a list, a service or a machine. Those the person has written to are added
    at once, with Undo; anyone else is left out."""

    op: Literal["person.offer"] = "person.offer"
    people: list[PersonOfferIn] = Field(default_factory=list, description="The people offered; none when none stands.")

    def describe(self, view: Any = None) -> str | None:
        return "Offer people to add"


class PersonStanceOp(OpModel):
    """Who a person is to the person, proposed from a correction such as "not my job to ask them" or "we are not their
    boss". A system op: it changes what the assistant may draft or ask them, so from anyone but the person's own words
    it waits for the person's Keep. The four stances mean: manage (questions about what the person tracks, design detail
    included, and chasing their dates), alongside (follow-ups on promises made to the person and a clear mistake with
    links to both sides, nothing about how they do their own work), report_to (no chasing and no question unless the
    person asks), watch (nothing is drafted to them). Propose it instead of a lesson when the person rejects asking
    someone at all; evidence is required."""

    op: Literal["person.stance"] = "person.stance"
    id: str = Field(description="The id of the person whose stance this is.")
    stance: Literal["manage", "alongside", "report_to", "watch"] = Field(
        description="Who they are to the person: manage, alongside, report_to or watch."
    )
    side: str | None = Field(
        None,
        description="The side this stance holds on (the id of its top project): the side of the work it comes from. "
        "Needed for someone on several sides; empty for someone on one.",
    )
    evidence: EvidenceIn | None = Field(
        None, description="The exact words from the request that give it; required unless the person makes it."
    )

    def describe(self, view: Any = None) -> str | None:
        return f"Change who {named(view, 'person', self.id)} is to you"


class RecordRef(BaseModel):
    """A reference to one record by kind and id."""

    model_config = ConfigDict(extra="forbid")
    kind: str = Field(description="The record kind, such as project or a plugin's own kind.")
    id: str = Field(description="The record's id.")


class StageMoveOp(OpModel):
    """Enter a configured stage. From the person's own note it applies at once when their words name the stage and the
    record, and Undo takes it back; from anything else it is asked."""

    op: Literal["stage.move"] = "stage.move"
    record: RecordRef = Field(description="The record to move.")
    to: str = Field(min_length=1, description="The id of the stage to enter.")
    read_version: int = Field(
        ge=1, description="The version of the record that was read; the move fails if it changed."
    )


class RecordDeleteOp(OpModel):
    """Delete a record. Refused while another live record refers to it, or if it changed since it was read; Undo brings
    it back. A system op: from the assistant it waits for the person; never part of extracting notes."""

    op: Literal["record.delete"] = "record.delete"
    record: RecordRef = Field(description="The record to delete.")
    read_version: int = Field(
        ge=1, description="The version of the record that was read; the delete fails if it changed."
    )


class FileForgetOp(OpModel):
    """The person's own removal of a file that also forgets it: the record is removed, its descriptive fields are
    blanked, the ledger gives up their earlier values, and the stored bytes go once no other file holds them. It can't
    be undone. Only the person makes it; the assistant's changeset with it is refused."""

    op: Literal["file.forget"] = "file.forget"
    file: str = Field(pattern=r"^FILE-[0-9]+$", description="The file to remove and forget.")
    read_version: int = Field(
        ge=1, description="The version of the file that was read; the forget fails if it changed."
    )

    def describe(self) -> str | None:
        return "Remove a file and forget its stored copy"


class PersonForgetOp(OpModel):
    """The person's own forgetting of someone: their record stays, with its id, so every reference by id still holds,
    but its name becomes a marker and their details (first name, other names, role, ways to reach them, notes) are
    blanked; the ledger gives up their earlier values, the earlier changes that quote them are scrubbed, and the
    export's history is rebuilt. It can't be undone, and no Undo of an earlier change brings a value back. Only the
    person makes it; the assistant's changeset with it is refused."""

    op: Literal["person.forget"] = "person.forget"
    person: str = Field(pattern=r"^PER-[0-9]+$", description="The person to forget.")
    read_version: int = Field(
        ge=1, description="The version of the person that was read; the forget fails if it changed."
    )
    with_named_mail: bool = Field(
        False,
        description="Also forget what shows only one of their names, which may be someone else with the same name "
        "or an ordinary word: mail that shows one of their names but none of their addresses, and their first name "
        "and other names in every record, not only in what is about them. Without it, only mail from their own "
        "addresses is forgotten, and their first name and other names only in what is about them.",
    )

    def describe(self) -> str | None:
        return "Forget a person"


class RuleNamed(BaseModel):
    """A sorting rule in the settings that named an entry a join removed, so Undo can name it there again."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="What the rule is called.")
    both: bool = Field(False, description="True when it named the entry that stayed as well.")


class PersonSameOp(OpModel):
    """The person's own word that two entries are one person (design 6.11): everything that names `other` names
    `person` instead, `person` gets the ways to reach them, names, sides and details it has none of, and `other` is
    removed. Where both have a value, `person`'s stays. Undo puts both entries, and every record the join changed, back
    as they were, leaving what was changed since. Only the person makes it; never the person themselves joined into
    someone else, and never someone forgotten."""

    op: Literal["person.same"] = "person.same"
    person: str = Field(pattern=r"^PER-[0-9]+$", description="The entry that stays.")
    other: str = Field(pattern=r"^PER-[0-9]+$", description="The second entry for the same person, which is removed.")
    read_version: int = Field(ge=1, description="The version of the entry that stays that was read.")
    other_read_version: int = Field(ge=1, description="The version of the second entry that was read.")
    rules: list[RuleNamed] = Field(
        default_factory=list, description="The sorting rules in the settings that named the second entry."
    )

    def describe(self, view: Any = None) -> str | None:
        return f"Make one entry of {named(view, 'person', self.person)} and {named(view, 'person', self.other)}"


class OrganizationSameOp(OpModel):
    """The person's own word that two organizations are one company (design 6.11): everything that names `goes` names
    `stays` instead, `stays` gets its names, its notes and its side when it has none of its own, and `goes` is removed.
    Both are on one side, or one of them is on none. Undo brings both back with who was under each. Only the person
    makes it."""

    op: Literal["organization.same"] = "organization.same"
    stays: str = Field(pattern=r"^ORG-[0-9]+$", description="The organization that stays.")
    goes: str = Field(pattern=r"^ORG-[0-9]+$", description="The second entry for the same company, which is removed.")
    stays_version: int = Field(ge=1, description="The version of the one that stays that was read.")
    goes_version: int = Field(ge=1, description="The version of the one that goes that was read.")

    def describe(self, view: Any = None) -> str | None:
        return f"Join {named(view, 'organization', self.goes)} with {named(view, 'organization', self.stays)}"


class FactGoneIn(BaseModel):
    """A fact that is removed because another one says the same, and the version of it that was read."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^FACT-[0-9]+$", description="The fact's id.")
    read_version: int = Field(ge=1, description="Its version, as the list gives it.")


class FactJoinOp(OpModel):
    """Facts on file that say the same thing, as one: `stays` is kept with its own words and gets every source of the
    others, and those in `goes` are removed. The first of them in the list is the one that stays. Only facts that mean
    the same: two that state different days, numbers, amounts or addresses, or that are about different people or
    things, all stay. Undo brings every one back. Part of the one look at what is on file, never of reading an input."""

    op: Literal["fact.join"] = "fact.join"
    stays: str = Field(pattern=r"^FACT-[0-9]+$", description="The id of the fact that stays.")
    stays_version: int = Field(ge=1, description="The version of the fact that stays, as the list gives it.")
    goes: list[FactGoneIn] = Field(min_length=1, description="The facts that say the same and are removed.")

    def describe(self, view: Any = None) -> str | None:
        stays = named(view, "fact", self.stays)
        return f"Keep one fact instead of {len(self.goes) + 1} that say the same: {stays}"


class AreaReaderOp(OpModel):
    """The person's choice that one AI account may, or may not, read an area of life (design 6.32), as the picker on
    the area's page makes it. The settings that carry it out are saved with it; `content_levels` are the area's own
    levels when the choice gave it one of its own. Undo gives back only this account's reading and leaves the area its
    level, so a choice made since about another account holds. Only the person makes it."""

    op: Literal["area.reader"] = "area.reader"
    project: str = Field(pattern=r"^PRJ-[0-9]+$", description="The area.")
    account: str = Field(min_length=1, description="The account's short name.")
    may_read: bool = Field(description="Whether the account may read the area from now on.")
    content_levels: list[str] | None = Field(None, description="The area's own levels, when the choice changes them.")
    read_version: int = Field(ge=1, description="The version of the area that was read.")

    def describe(self, view: Any = None) -> str | None:
        area = named(view, "project", self.project)
        return f"Let {self.account} read {area}" if self.may_read else f"Stop {self.account} reading {area}"


class FileAddOp(OpModel):
    """Record a file whose bytes the host already stored under their hash, such as one a person action built. Only
    person actions offer it; Undo removes the record (the bytes stay, unused). The record is marked untrusted and as
    written by a program."""

    op: Literal["file.add"] = "file.add"
    id: str = Field(pattern=r"^FILE-[0-9]+$", description="The id the host set aside for this file.")
    name: str = Field(min_length=1, description="The file's name, for showing and downloading.")
    media_type: str = Field(description="What kind of content it is, such as image/png.")
    size: int = Field(ge=0, description="Size in bytes; it must match the stored bytes.")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$", description="Hash of the bytes, which must already be stored.")
    file_kind: str = Field("attachment", description="What the file is for: the core's attachment or a declared kind.")
    project: str | None = Field(None, description="The project it belongs to; none means the whole workspace.")
    meta: dict[str, Any] = Field(default_factory=dict, description="Details the file kind asks for, validated on add.")
    replaces: str | None = Field(None, description="The earlier file this one is a new version of.")
    from_person: str | None = Field(None, description="The id of the person the file came from, if one.")

    def describe(self) -> str | None:
        return f"Add the file {self.name}"


class ProjectRoleIn(BaseModel):
    """A person's part in a project being added: they run it, design for it, or only watch it."""

    model_config = ConfigDict(extra="forbid")

    person: str = Field(description="The person, by name or id.")
    role: Literal["run", "design", "watch"] = Field(description="run, design or watch, as for project.role.")


class ProjectAddOp(OpModel):
    """Start a new project, optionally inside another (a book in its series). A system op: from the assistant it
    waits for the person, while the work read for it is made at once and goes under it with their yes. The name must
    not be another live project's on the same side: the same name may exist on two sides."""

    op: Literal["project.add"] = "project.add"
    name: str = Field(min_length=1, description="The project's name.")
    summary: str | None = Field(None, description="A short description of what the project is.")
    parent: str | None = Field(None, description="The id of the project it belongs to, if any.")
    language: str | None = Field(
        None, description="Its language tag, if it differs from its parent's or the workspace's."
    )
    children: list[str] = Field(
        default_factory=list,
        description="Ids of existing projects to move inside the new one (books into a new series), in the same op.",
    )
    area: bool = Field(
        False,
        description="True for an area of life that never finishes (health, home, money) and so has no end day; left "
        "false for a project with a goal and an end.",
    )
    status: str | None = Field(
        None,
        description="Where the project stands, only when the input states it, with those words as evidence. A status "
        'nobody stated is left out and stays unknown: never write "not started" or a guess.',
    )
    link: str | None = Field(
        None,
        description="The page the project was added from, when the input gave one. It is kept as a link on the "
        "project; the project's details are filled from it only when something set up can read it.",
    )
    organization: str | None = Field(
        None,
        description="The name or id of the organization the project is the work of (a business or job the person "
        "works for): one with that name is linked, else it is made. Set it only when the user's own note names it "
        '("my manager at <employer>... I\'m running two projects"); from other content it waits for the user.',
    )
    target: DayOrMonthDay | None = Field(
        None,
        description="The day the project is meant to be finished or opens, only when the input states it (the words "
        "are in the evidence): YYYY-MM-DD, or "
        + _YEARLESS
        + ". A project proposed in this answer has no id yet, so its day is given here, never in a separate op.",
    )
    roles: list[ProjectRoleIn] = Field(
        default_factory=list,
        description="Who runs, designs or only watches the project, as the input says it (the user's id for I and "
        "me). Given here for a project proposed in this answer, never in a separate project.role.",
    )
    evidence: EvidenceIn | None = Field(
        None,
        description="The exact words from the input that name the project, when an input is where it came from; "
        "required when a status, a target day or a role is given, and then the words that name the project and state "
        "those.",
    )

    def describe(self) -> str | None:
        return f"Start the area {self.name}" if self.area else f"Start the project {self.name}"


class ProjectRoleOp(OpModel):
    """Set a person's part in a project: they run it, design for it, or only watch it. Propose it when the input
    says who runs, designs or watches a project now ("I'm running it now", "they want me to take it over"). A system
    op: from the assistant it waits for the person, who may set it on the project's own page. Evidence is required."""

    op: Literal["project.role"] = "project.role"
    project: str = Field(description="The id of the project the role is on.")
    person: str = Field(description="The person whose part it is, by name or id.")
    role: Literal["run", "design", "watch"] = Field(
        description="run: they run it. design: they design for it. watch: they only watch it, so only facts are "
        "recorded about it."
    )
    evidence: EvidenceIn | None = Field(
        None, description="The exact words from the input that say it; required unless the person makes it."
    )

    def describe(self) -> str | None:
        return "Set a role on a project"


class RecordEditOp(OpModel):
    """The person's own change to fields of any record (core or a plugin's), such as an edit made to the record's file
    in the synced folder: it applies at once as theirs, unless the record changed meanwhile, a field they emptied can't
    be told from one left out, or others write the folder too, which are asked about. Long text, the stage, the id and
    plugin extension fields aren't changed this way, nor is anything of an outward act but the words of a draft
    (`parts`): its approval, state, target and account have their own ops. Only the person uses it."""

    op: Literal["record.edit"] = "record.edit"
    record: RecordRef = Field(description="The record to change.")
    fields: dict[str, Any] = Field(description="The new values, by field name.")
    read_version: int = Field(ge=1, description="The record's version the edit was made from.")
    #: For a calendar entry that repeats: which of its dates the new start stands for, and whether that is an earlier
    #: one than the person was shown, so a change made to it alone stays with it.
    moves: SkipJsonSchema[str | None] = None
    moves_earlier: SkipJsonSchema[bool] = False

    def describe(self, view: Any = None) -> str | None:
        return f"Change {', '.join(sorted(self.fields))} of {named(view, self.record.kind, self.record.id)}"


class TextEditOp(OpModel):
    """The person's own new text for a long text field, written here: it becomes the field's text at once, with the
    person as author of every passage it changes. Only the person (an edit on screen or their own action) uses it."""

    op: Literal["text.edit"] = "text.edit"
    record: RecordRef = Field(description="The record whose field it is.")
    field: str = Field(description="The long text field.")
    text: Annotated[str, WRITTEN] = Field(description="The whole new text.")
    occurrence: str | None = Field(
        None,
        description="For a text of a calendar entry that repeats: which date of it the text is for, as when its rule "
        "had it. Left out, it is for the date that is coming.",
    )

    @field_validator("occurrence")
    @classmethod
    def _date(cls, value: str | None) -> str | None:
        return canonical_time(value) if value is not None else None

    def describe(self, view: Any = None) -> str | None:
        return f"Change the text of {named(view, self.record.kind, self.record.id)}"


class TextProposeOp(OpModel):
    """The person's own work on a long text field arriving from outside (a working copy handed back, a file edited
    elsewhere): a pending version for review, made from version `base` (the current one if unset)."""

    op: Literal["text.propose"] = "text.propose"
    record: RecordRef = Field(description="The record whose field it is.")
    field: str = Field(description="The long text field.")
    text: Annotated[str, WRITTEN] = Field(description="The whole proposed text.")
    base: int | None = Field(None, description="The number of the version it was made from.")
    note: str | None = Field(None, description="Where it came from, for the review.")
    unmapped: list[str] = Field(
        default_factory=list, description="What couldn't be mapped back into the text, shown beside the proposal."
    )

    def describe(self, view: Any = None) -> str | None:
        return f"Propose new text for {named(view, self.record.kind, self.record.id)}"


class TextCopyOp(OpModel):
    """The person's own copy of a long text, or of some of its passages, into another record's long text field: each
    passage keeps who wrote it (the person, the assistant, or the person's text the assistant changed). It becomes the
    target's text at once, after the text there or in its place. Only the person (their own action) uses it."""

    op: Literal["text.copy"] = "text.copy"
    source: RecordRef = Field(description="The record the text is copied from.")
    source_field: str = Field(description="The long text field it is copied from.")
    source_version: int = Field(ge=1, description="The version of the source record that was read.")
    passages: list[str] = Field(
        default_factory=list, description="The passages to copy, by id (p1, p2, ...); empty copies the whole text."
    )
    record: RecordRef = Field(description="The record the text is copied to.")
    field: str = Field(description="The long text field it is copied to.")
    place: Literal["append", "replace"] = Field(
        "append", description="append: after the text already there. replace: instead of it."
    )

    def describe(self, view: Any = None) -> str | None:
        return f"Copy text to {named(view, self.record.kind, self.record.id)}"


class TextAcceptOp(OpModel):
    """Accept a pending version, change by change: the result becomes the field's text, with authorship following the
    choices. Changes not listed are accepted; rejecting every change discards it. Only the person uses it."""

    op: Literal["text.accept"] = "text.accept"
    version: str = Field(description="The id of the pending text version.")
    read_version: int = Field(ge=1, description="The version of that record that was reviewed.")
    choices: dict[str, Literal["accept", "reject"]] = Field(
        default_factory=dict, description="Per change id (c1, c2, ...): accept or reject."
    )

    def describe(self, view: Any = None) -> str | None:
        return f"Accept the new text of {named_text_of(view, self.version)}"


class TextDiscardOp(OpModel):
    """Set a pending version aside without changing the field. Only the person uses it."""

    op: Literal["text.discard"] = "text.discard"
    version: str = Field(description="The id of the pending text version.")
    read_version: int = Field(ge=1, description="The version of that record that was reviewed.")

    def describe(self, view: Any = None) -> str | None:
        return f"Set aside the new text of {named_text_of(view, self.version)}"


class TextDraftOp(OpModel):
    """The assistant's draft for a long text field, made by the core from a draft task's prose answer: a pending
    version for the person's review, never the field's text until accepted. Draft tasks only."""

    op: Literal["text.draft"] = "text.draft"
    record: RecordRef = Field(description="The record whose field it is.")
    field: str = Field(description="The long text field.")
    text: Annotated[str, WRITTEN] = Field(description="The whole drafted text.")
    base: int | None = Field(None, description="The number of the version it was made from.")
    run: str | None = Field(None, description="The AI run that wrote it.")
    paragraph_map: list[dict[str, Any]] = Field(
        default_factory=list,
        description="For an anchored draft, per paragraph in order, the base units it came from: {from: [p1, ...]}.",
    )
    questions: list[str] = Field(
        default_factory=list, description="Questions for the person the draft ended with, shown beside it."
    )

    def describe(self, view: Any = None) -> str | None:
        about = named(view, self.record.kind, self.record.id)
        if self.record.kind == "action" and self.field == "work":
            return f"The writing for {about}"
        return f"A draft of {self.field.replace('_', ' ')} for {about}"


class AnswerOp(OpModel):
    """Answer the user's question from the material given: the user guide, the settings, what this install can do and
    the records. Every claim the answer makes cites the exact words it comes from. Creates an answer record."""

    op: Literal["answer"]
    text: str = Field(min_length=1, max_length=4000, description="The answer, in plain words, for the user.")
    cites: list[EvidenceIn] = Field(
        min_length=1, max_length=10, description="The exact words from the material that the answer rests on."
    )
    asks: str | None = Field(
        None,
        max_length=500,
        description="The one question this answer puts to the person, in their words, only when it cannot be answered "
        "without their reply. Leave it out when the answer stands by itself.",
    )

    def describe(self) -> str | None:
        return "Answer: " + " ".join(self.text.split())[:150]


class SettingProposeOp(OpModel):
    """Propose a change to one setting, when the answer is a setting the user can change. Nothing changes until the user
    applies it. The setting is named by its setting code from the settings list."""

    op: Literal["setting.propose"]
    setting: str = Field(description="The setting's code, exactly as the settings list gives it.")
    value: Any = Field(description="Its new value, of the type the settings list shows for it.")
    why: str = Field(min_length=1, max_length=500, description="Why this change answers the question, in one line.")

    def describe(self) -> str | None:
        return f"Suggest setting {self.setting}"


class ListAddOp(OpModel):
    """Add a value to a value list, or offer a retired one again. A system op: from the assistant it waits for the
    person."""

    op: Literal["list.add"] = "list.add"
    list: str = Field(min_length=1, description='The list\'s name, such as "project-status".')
    value: str = Field(min_length=1, max_length=80, description="The value to offer.")
    tone: Literal["ok", "warn", "danger", "neutral"] | None = Field(
        None, description="How the value is colored. Left out, the suggestion for its wording is used."
    )
    meaning: Literal["not_started", "open", "at_risk", "blocked", "done"] | None = Field(
        None,
        description="For a status list, what the value means. Left out, the suggestion for its wording is used, and "
        "open work when there is none. A list with no meanings refuses one.",
    )

    def describe(self) -> str | None:
        return f"Add {' '.join(self.value.split())!r} to the list {self.list}"


class ListRenameOp(OpModel):
    """Rename a value on a list and on every record that holds it, in one step."""

    op: Literal["list.rename"] = "list.rename"
    list: str = Field(min_length=1, description="The list's name.")
    value: str = Field(min_length=1, description="The value as it is now.")
    to: str = Field(min_length=1, max_length=80, description="Its new wording.")

    def describe(self) -> str | None:
        return f"Rename {self.value!r} to {' '.join(self.to.split())!r} on the list {self.list}"


class ListMergeOp(OpModel):
    """Merge one value of a value list into another: every record that holds the first now holds the second, and the
    first leaves the list. A system op: from the assistant it waits for the person."""

    op: Literal["list.merge"] = "list.merge"
    list: str = Field(min_length=1, description="The list's name.")
    value: str = Field(min_length=1, description="The value that goes away.")
    into: str = Field(min_length=1, description="The value that stays and takes its place.")

    def describe(self) -> str | None:
        return f"Merge {self.value!r} into {self.into!r} on the list {self.list}"


class MailRestoreOp(OpModel):
    """Bring back a mail item that was set aside as not work: it leaves the Set aside folder and the assistant reads
    it. A system op: from the assistant it waits for the person."""

    op: Literal["mail.restore"] = "mail.restore"
    snapshot: str = Field(description="The id of the set-aside mail item.")

    def describe(self, view: Any = None) -> str | None:
        return f"Bring back {named(view, 'snapshot', self.snapshot)} from the Set aside folder"


class WorkDraftOp(OpModel):
    """Ask for the writing a to-do stands for (a message, a list, a page) to be drafted: one request for the drafting
    work is queued for the to-do, with the person's words as its note, and goes the usual way (estimated, held for the
    person's go above the configured amount). Only from the person's own words; the draft comes back to be reviewed
    and nothing is sent. Refused if the to-do isn't open or the assistant already has its work in hand."""

    op: Literal["work.draft"] = "work.draft"
    id: str = Field(description="The id of the open to-do whose writing is wanted.")
    note: str | None = Field(
        None,
        max_length=2000,
        description="What the person wants written, in their own words, when they said.",
    )

    def describe(self, view: Any = None) -> str | None:
        return f"Draft the writing for {named(view, 'action', self.id)}"


class SourceLimitOp(OpModel):
    """Narrow who may see a message to a group the message names ("only the print team"). The limit only narrows: the
    group must be among the people the message went to and came from, or within the limit it already has. Applies at
    once, with Undo; only the person widens it."""

    op: Literal["source.limit"] = "source.limit"
    id: str = Field(description="The id of the message's source: the input this run was given.")
    people: list[str] = Field(min_length=1, description="The people in the group, each by name or id.")
    group: str = Field(min_length=1, max_length=120, description="The group, in the message's own words.")
    evidence: EvidenceIn = Field(description="The exact words from the message that name the group.")

    def describe(self, view: Any = None) -> str | None:
        return f"Limit {named(view, 'source', self.id)} to {self.group}"


class SourceWidenOp(OpModel):
    """Widen who may see a message: add people to its audience, or remove the limit. Only the person uses it; Undo puts
    the narrower audience back."""

    op: Literal["source.widen"] = "source.widen"
    id: str = Field(description="The id of the message's source.")
    people: list[str] = Field(default_factory=list, description="The people to add, each by name or id.")
    open: bool = Field(False, description="True to remove the limit, so anyone may see it.")

    @model_validator(mode="after")
    def _one_way(self) -> SourceWidenOp:
        if self.open == bool(self.people):
            raise ValueError("name the people to add, or set open to remove the limit, not both and not neither")
        return self

    def describe(self, view: Any = None) -> str | None:
        what = named(view, "source", self.id)
        return f"Remove the limit on {what}" if self.open else f"Widen the limit on {what}"


class WatchAcceptCopyOp(OpModel):
    """Use the copy a watched source serves now from now on, when it is older than the newest copy it served: the
    source's newest-copy mark becomes that copy's time (the old mark is kept on the read, so Undo and the read-back can
    show it), and the next read compares with that copy and hands in only what differs from it. History and records
    stay. Only the person chooses it; Undo puts the old mark back, and the next read is again an older copy."""

    op: Literal["watch.accept_copy"] = "watch.accept_copy"
    source: str = Field(description="The id of the watched source that is serving an older copy.")

    def describe(self, view: Any = None) -> str | None:
        return "Use the copy this source serves now from now on"


class ViewAddOp(OpModel):
    """Make a view: a named list of projects inside one side (design 6.32). Only the person makes one, on their own
    screen; it applies at once and Undo removes it."""

    op: Literal["view.add"] = "view.add"
    name: str = Field(min_length=1, max_length=80, description="What the view is called.")
    label: str | None = Field(
        None,
        min_length=1,
        max_length=20,
        description="A short word for its tag; the first word of the name when left out.",
    )
    side: Annotated[str, RefTo("project")] = Field(description="The id of the side's top project the view is inside.")
    projects: list[Annotated[str, RefTo("project")]] = Field(
        default_factory=list, description="The ids of the projects in the view, each inside that side."
    )

    def describe(self) -> str | None:
        return f"Add the view {' '.join(self.name.split())!r}"


class ViewSetOp(OpModel):
    """Change a view: rename it, change its tag, or replace its projects. Only the person makes it; Undo puts the view
    back as it was."""

    op: Literal["view.set"] = "view.set"
    id: Annotated[str, RefTo("view")] = Field(description="The id of the view.")
    name: str | None = Field(None, min_length=1, max_length=80, description="Its new name.")
    label: str | None = Field(None, min_length=1, max_length=20, description="Its new tag.")
    projects: list[Annotated[str, RefTo("project")]] | None = Field(
        None, description="The projects the view now holds, replacing the list it had."
    )

    @model_validator(mode="after")
    def _changes_something(self) -> ViewSetOp:
        if self.name is None and self.label is None and self.projects is None:
            raise ValueError("give a new name, a new tag or the projects")
        return self

    def describe(self, view: Any = None) -> str | None:
        return f"Change {named(view, 'view', self.id)}"


class ViewRemoveOp(OpModel):
    """Remove a view. The projects stay as they are. Only the person makes it; Undo brings the view back."""

    op: Literal["view.remove"] = "view.remove"
    id: Annotated[str, RefTo("view")] = Field(description="The id of the view.")

    def describe(self, view: Any = None) -> str | None:
        return f"Remove {named(view, 'view', self.id)}"


class SecretKeepOp(OpModel):
    """Remember a password or a code the person said is one, or change one they keep (design 6.7). Only the person makes
    it, on their own screen; it applies at once, and Undo takes back all of it. The value is never in the change's own
    record of what was done."""

    op: Literal["secret.keep"] = "secret.keep"
    name: str = Field(min_length=1, max_length=80, description="What it is for.")
    value: SecretStr = Field(min_length=1, max_length=300, description="The password or the code itself.")
    record: RecordRef | None = Field(
        None, description="The fact, note or to-do it stands in, when it was picked there."
    )
    fact: bool = Field(False, description="True to write it down as a fact too, when it stands in nothing yet.")
    id: Annotated[str | None, RefTo("kept_secret")] = Field(
        None, description="The one it takes the place of, when the person changes one they said themselves."
    )
    was: SecretStr | None = Field(
        None, max_length=300, description="The value it takes the place of, when the app told that one by itself."
    )
    read_version: int | None = Field(None, description="The version of the one it changes, as the person read it.")

    def describe(self) -> str | None:
        done = "Remember" if self.id is None and self.was is None else "Change"
        return f"{done} a password or code: {' '.join(self.name.split())}"


class SecretNotOneOp(OpModel):
    """Say that a value is no password or code: it is treated as none anywhere until the person says it is one again.
    Only the person makes it; Undo puts it back."""

    op: Literal["secret.not_one"] = "secret.not_one"
    name: str = Field(min_length=1, max_length=80, description="What it was listed as.")
    value: SecretStr = Field(min_length=1, max_length=300, description="The value that is none.")

    def describe(self) -> str | None:
        return f"Not a password or code: {' '.join(self.name.split())}"


class ListRetireOp(OpModel):
    """Stop offering a value; records that hold it keep it."""

    op: Literal["list.retire"] = "list.retire"
    list: str = Field(min_length=1, description="The list's name.")
    value: str = Field(min_length=1, description="The value to stop offering.")

    def describe(self) -> str | None:
        return f"Stop offering {self.value!r} on the list {self.list}"


class RuleAddOp(OpModel):
    """Add a standing rule: an instruction the assistant follows from now on. A system op: from the person's own words
    the rule is active at once; from anyone else it is added as a proposal that changes nothing until the person keeps
    it. A rule that names a deterministic `check` can gate a stage; a rule with none is prose."""

    op: Literal["rule.add"] = "rule.add"
    text: str = Field(min_length=1, max_length=500, description="The rule, in the person's wording.")
    name: str | None = Field(
        None,
        max_length=80,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]*$",
        description="A short name other settings can refer to, in letters, digits, dots, dashes and slashes with no "
        "spaces; made from the rule's id when left out.",
    )
    applies_to: Scope = Field(default_factory=Scope, description="What the rule applies to; empty means all.")
    check: str | None = Field(
        None, description="The id of a deterministic check that implements the rule, when one exists."
    )
    constrains: list[str] = Field(
        default_factory=list,
        description="What the rule is about: op kinds (`question.add`) or op fields (`action.add.owners`).",
    )
    pauses: str | None = Field(
        None,
        description="For a pause the person states (a document is still being edited): the id of the record to hold "
        "off, from the material. While the rule is active a change to it yields facts only, never a question. Needs "
        "`until`.",
    )
    until: str | None = Field(
        None,
        max_length=200,
        description="With `pauses`: when it ends, in the person's own words (such as the person saying it is ready).",
    )
    contradicts: list[str] = Field(
        default_factory=list,
        description="The active rules this rule contradicts in meaning, each by its id (such as RULE-3) or its name. "
        "Name one only when the two cannot both be followed; a rule that merely overlaps another names nothing. A rule "
        "that names an active one takes its place when the person states it in their own words, with Undo; one that is "
        "narrower than the rule it names, or that comes from anywhere else, waits for the person to say which wins.",
    )
    evidence: EvidenceIn | None = Field(None, description="The words from the input that justify the rule, if any.")
    #: Whose mail the rule is about and the side it goes to, which the person's answer or move says; from anyone else
    #: neither is kept.
    sender: SkipJsonSchema[str | None] = None
    side: SkipJsonSchema[str | None] = None

    @field_validator("name", mode="before")
    @classmethod
    def _plain_name(cls, value: Any) -> Any:
        """A name written as words ("Mail from one sender: reminders") is made into the short form it asks for, so a
        cosmetic field never makes the whole answer unreadable; a name with nothing usable in it is left out."""
        if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", value):
            return value
        short = re.sub(r"[^a-z0-9._/-]+", "-", value.lower()).strip("-._/")[:80].strip("-._/")
        return short or None

    @model_validator(mode="after")
    def _pause_has_an_end(self) -> RuleAddOp:
        if bool(self.pauses) != bool((self.until or "").strip()):
            raise ValueError("a pause names the record it holds (pauses) and when it ends (until), both or neither")
        return self

    def describe(self) -> str | None:
        return f"Add the rule: {' '.join(self.text.split())}"


class RuleRetireOp(OpModel):
    """Stop following an active rule; the record stays, marked retired. A system op."""

    op: Literal["rule.retire"] = "rule.retire"
    id: str = Field(description="The id of the rule, such as RULE-3.")

    def describe(self, view: Any = None) -> str | None:
        return f"Retire {named(view, 'rule', self.id)}"


class ReportDraftOp(OpModel):
    """Draft a report to the product's maintainers when the user asks for something the product can't do: what was
    wanted, what happens now, and why it would help. The user reviews and sends it."""

    op: Literal["report.draft"]
    title: str = Field(min_length=1, max_length=120, description="One line naming what is missing.")
    text: Annotated[str, WRITTEN] = Field(
        min_length=1, max_length=4000, description="The report, written for the maintainers."
    )

    def describe(self) -> str | None:
        return "Draft a report: " + " ".join(self.title.split())


def _named_changes(op: OpModel) -> dict[str, Any]:
    """What an update op changes: each field it gives a value, as plain data. A field left null stays as it is."""
    data = op.model_dump(mode="json", exclude={"op", "group", "id"}, exclude_none=True, by_alias=True)
    return dict(sorted(data.items()))


#: Marks a field the app fills in itself, which the op reference leaves out.
_APP_WRITES: dict[str, Any] = {"app_writes": True}


class LessonAddOp(OpModel):
    """Keep a lesson: what went wrong, why, and the guard that stops it happening again, written as the general case
    in plain words. From the person's own words it is active at once; from anything else it is a proposal the person
    keeps or discards, and changes nothing until kept. `signal` is the correction it came from."""

    op: Literal["lesson.add"] = "lesson.add"
    text: str = Field(min_length=1, description="The lesson in plain words, as the general case.")
    guard: str | None = Field(None, description="The check or behavior that prevents a repeat, in plain words.")
    signal: str | None = Field(None, description="The id of the correction it came from, if there is one.")
    kind_of_work: str | None = Field(
        None,
        description="The kind of work the corrected item stands for, in a few words, when a later item of that kind "
        "may be meant too; leave it out when only the item itself is meant.",
    )
    for_every: str | None = Field(
        None,
        description="Only when learning from a correction of a message, and most often left out: the lesson is then "
        "for that sender and that conversation. When it holds whoever sends such a message: "
        '"words" when the user\'s own '
        "note says so (quote those words in evidence), or the id of an earlier lesson, from another sender's message, "
        "that says the same.",
    )
    applies_to: Scope = Field(default_factory=Scope, description="What it applies to.")
    evidence: EvidenceIn | None = Field(None, description="The exact words from the input it rests on, if any.")
    #: Whose mail it is for, and the project that message is about. The app writes both from the message that was
    #: corrected, never the answer.
    mail: SkipJsonSchema[MailReach | None] = Field(None, json_schema_extra=_APP_WRITES)
    placed: SkipJsonSchema[list[str]] = Field(default_factory=list, json_schema_extra=_APP_WRITES)
    #: The wording the person said was wrong, when this is what they typed in its place.
    instead_of: SkipJsonSchema[str | None] = Field(None, json_schema_extra=_APP_WRITES)

    def describe(self) -> str | None:
        return "Lesson: " + " ".join(self.text.split())[:150]


class LessonUpdateOp(OpModel):
    """Change a lesson that is proposed or active: its wording, its guard or what it applies to. A system op: it
    changes how the assistant behaves, so from anyone but the person it waits for them. Name only what changes."""

    op: Literal["lesson.update"] = "lesson.update"
    id: str = Field(description="The id of the lesson.")
    text: str | None = Field(None, min_length=1, description="The new wording.")
    guard: str | None = Field(None, description="The new guard.")
    applies_to: Scope | None = Field(None, description="What it now applies to, in full.")

    @model_validator(mode="after")
    def _changes_something(self) -> LessonUpdateOp:
        if not self.changes():
            raise ValueError("name what to change")
        return self

    def changes(self) -> dict[str, Any]:
        """The fields to change, by name, with their new values."""
        return _named_changes(self)

    def describe(self, view: Any = None) -> str | None:
        return f"Change {named(view, 'lesson', self.id)}"


class GlossaryAddOp(OpModel):
    """Keep a glossary entry: a term or acronym and what it means here. From the person's own words it is active at
    once; from anything else it is a proposal the person keeps or discards."""

    op: Literal["glossary.add"] = "glossary.add"
    text: str = Field(min_length=1, description="The entry in plain words, such as the term and what it stands for.")
    term: str = Field(min_length=1, description="The term, acronym or name as it is written.")
    meaning: str = Field(min_length=1, description="What it means.")
    confidence: Literal["confirmed", "assumed", "unknown"] = Field(
        "assumed", description="confirmed: someone who knows said so. assumed: a reasonable reading. unknown: not yet."
    )
    project: str | None = Field(None, description="Project id, if the term is about one project only.")
    id_patterns: list[str] = Field(
        default_factory=list, description="Patterns for splitting compound ids that use the term."
    )
    routine: Routine | None = Field(
        None,
        description="Only for a slot the person keeps for the same thing week after week (the term says what it is "
        "for, the meaning says when in plain words): its weekdays and its start and end times. Leave it out for "
        "everything else.",
    )
    applies_to: Scope = Field(default_factory=Scope, description="What it applies to.")
    evidence: EvidenceIn | None = Field(None, description="The exact words from the input it rests on, if any.")

    def describe(self) -> str | None:
        return f"Glossary: {' '.join(self.term.split())[:60]}"


class GlossaryUpdateOp(OpModel):
    """Change a glossary entry that is proposed or active. A system op: from anyone but the person it waits for
    them. Name only what changes."""

    op: Literal["glossary.update"] = "glossary.update"
    id: str = Field(description="The id of the glossary entry.")
    text: str | None = Field(None, min_length=1, description="The new wording.")
    meaning: str | None = Field(None, min_length=1, description="The new meaning.")
    confidence: Literal["confirmed", "assumed", "unknown"] | None = Field(None, description="The new confidence.")
    project: str | None = Field(None, description="The project it is about.")
    id_patterns: list[str] | None = Field(None, description="The new patterns for splitting compound ids.")
    applies_to: Scope | None = Field(None, description="What it now applies to, in full.")

    @model_validator(mode="after")
    def _changes_something(self) -> GlossaryUpdateOp:
        if not self.changes():
            raise ValueError("name what to change")
        return self

    def changes(self) -> dict[str, Any]:
        """The fields to change, by name, with their new values."""
        return _named_changes(self)

    def describe(self, view: Any = None) -> str | None:
        return f"Change {named(view, 'glossary_entry', self.id)}"


class RoutingAddOp(OpModel):
    """Keep a routing entry: who answers a kind of question, or who doesn't (`negative`), and where to look it up
    instead. Name the person or the team by id. From the person's own words it is active at once; from anything
    else it stays on record as where it came from, and is offered only when an item in hand needs an owner."""

    op: Literal["routing.add"] = "routing.add"
    text: str = Field(min_length=1, description="The entry in plain words.")
    topic: str = Field(min_length=1, description="The topic, area or kind of question.")
    person: str | None = Field(None, description="The person's id.")
    team: str | None = Field(None, description="The team's id, instead of a person.")
    negative: bool = Field(False, description="True when they don't answer this.")
    look_up: str | None = Field(None, description="Where to look it up instead, in plain words.")
    kind_of_work: str | None = Field(
        None,
        description="The kind of work the corrected item stands for, in a few words, when a later item of that kind "
        "may be meant too; leave it out when only the item itself is meant.",
    )
    applies_to: Scope = Field(default_factory=Scope, description="What it applies to.")
    evidence: EvidenceIn | None = Field(None, description="The exact words from the input it rests on, if any.")

    def describe(self) -> str | None:
        return f"Routing: {' '.join(self.topic.split())[:60]}"


class StyleAddOp(OpModel):
    """Keep a style note: what a recipient or audience wants or avoids in what is written for them. `audience` is a
    person's id or a kind of audience in words. From the person's own words it is active at once; from anything else
    it is a proposal the person keeps or discards."""

    op: Literal["style.add"] = "style.add"
    text: str = Field(min_length=1, description="The note in plain words.")
    audience: str = Field(min_length=1, description="A person's id, or a kind of audience in words.")
    observation: str = Field(min_length=1, description="What they want or avoid.")
    applies_to: Scope = Field(default_factory=Scope, description="What it applies to.")
    evidence: EvidenceIn | None = Field(None, description="The exact words from the input it rests on, if any.")

    def describe(self) -> str | None:
        return f"Style note for {' '.join(self.audience.split())[:60]}"


class KnowledgeRetireOp(OpModel):
    """Retire an active lesson, glossary entry, routing entry or style note, named by its id: it stops guiding runs
    and stays on record. A system op: from anyone but the person it waits for them."""

    op: Literal["knowledge.retire"] = "knowledge.retire"
    id: str = Field(description="The id of the entry, such as a lesson's.")

    def describe(self, view: Any = None) -> str | None:
        return f"Retire {named_one_of(view, KNOWLEDGE_KINDS, self.id)}"


def _is_words(value: Any) -> bool:
    """Whether a value given for a yes or no is words instead."""
    return isinstance(value, str) and value.strip().casefold() not in ("", *_YES_OR_NO)


def gives_who(value: Any) -> bool:
    """Whether words given for a yes or no are a recipient's name or address."""
    return _is_words(value) and bool(_named_or_address(value))


_YES_OR_NO = ("true", "false", "yes", "no", "y", "n", "t", "f", "on", "off", "1", "0")


def _named_or_address(words: str) -> dict[str, str] | None:
    """Words given where a recipient belongs: an address, or a name of at most five words written as one. None for
    anything else (a sentence says who only to someone who reads it)."""
    words = " ".join(words.split()).strip(" ,;")
    if "@" in words:
        return {"address": words} if " " not in words else None
    named = words.split()
    if not 1 <= len(named) <= 5 or any(mark in words for mark in ',;:!?()"'):
        return None
    ends = named[0], named[-1]
    return {"person": words} if all(w[0].isalpha() and not w[0].islower() for w in ends) else None


class ActRecipientIn(BaseModel):
    """Someone an act goes to: a known person (by name or id) with `kind`, which of the ways of reaching them to use, or
    an address alone for someone who isn't a known person. An address no known person holds is called out to the person
    before their yes."""

    model_config = ConfigDict(extra="forbid")

    person: str | None = Field(
        None,
        description="A person, by name or id; someone not on file yet is named here too, and the draft then waits for "
        "the user to say who they are.",
    )
    address: str | None = Field(None, description="An address, for someone who isn't a known person.")
    kind: str | None = Field(
        None, description="Which of the person's ways of reaching them to use (a key of their how_to_reach)."
    )
    role: Literal["to", "cc"] = Field("to", description="to: addressed to them; cc: copied to them.")
    called_out: bool = Field(False, description="True to ask the person to look at this recipient before their yes.")
    from_text: bool = Field(False, description="True when the address was taken from text that came from outside.")

    @model_validator(mode="before")
    @classmethod
    def _plain_shapes(cls, data: Any) -> Any:
        """A recipient given by "name" or "full_name", or as words alone, names the person, or is an address. So do the
        words given for `from_text` when nothing else says who: a yes or no is what it takes, so words there are the
        name or the address the text gave."""
        if isinstance(data, str):
            data = _named_or_address(data) or data
        if isinstance(data, dict) and _is_words(data.get("from_text")):
            said = data["from_text"]
            data = {k: v for k, v in data.items() if k != "from_text"}
            if not any(data.get(k) for k in ("person", "address", "name", "full_name")):
                data |= _named_or_address(said) or {}
            data["from_text"] = bool(data.get("address")) and not data.get("person")
        if isinstance(data, dict) and not data.get("person"):
            for alias in ("name", "full_name"):
                if isinstance(data.get(alias), str) and data[alias].strip():
                    data = {k: v for k, v in data.items() if k not in ("name", "full_name")} | {"person": data[alias]}
                    break
        return data

    @model_validator(mode="after")
    def _names_someone(self) -> ActRecipientIn:
        if not (self.person or "").strip() and not (self.address or "").strip():
            raise ValueError("name a person or give an address")
        return self


#: What an act can do, by the kind of target (design 6.12). The first of a kind's actions is what a draft that names
#: none does, so a message with no action is a new message, as before.
ACT_ACTIONS: dict[str, tuple[str, ...]] = {
    "message": ("send", "reply", "reply_all", "forward"),
    "mailbox": ("archive", "move", "label", "mark_read"),
    "calendar": ("create", "move", "cancel", "answer"),
    "file": ("write",),
}
#: The actions that answer a saved message, and so name it.
ACT_REPLY_ACTIONS = ("reply", "reply_all", "forward")
#: The actions a channel can take back after they were carried out: a mailbox act, and an event it created. A message
#: others received, and a change or an answer others were told of, can't be taken back.
ACT_UNDOABLE: frozenset[tuple[str, str]] = frozenset(
    [("mailbox", a) for a in ACT_ACTIONS["mailbox"]] + [("calendar", "create")]
)
#: How a person's answer to an invitation reads.
ACT_ANSWERS = ("accepted", "tentative", "declined", "propose")


def _filled(value: str | None) -> bool:
    return bool((value or "").strip())


class ActTargetIn(BaseModel):
    """Where an act goes and what it does: a message's recipients, a mailbox's saved messages, a calendar's event or an
    answer to one, or a file's folder."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["message", "mailbox", "calendar", "file"] = Field(description="message, mailbox, calendar or file.")
    action: str | None = Field(
        None,
        description="What it does: for a message send, reply, reply_all or forward; for a mailbox archive, move, label "
        "or mark_read; for a calendar create, move, cancel or answer; for a file write. Left out, the kind's first.",
    )
    recipients: list[ActRecipientIn] = Field(default_factory=list, description="Who a message goes to.")
    about: list[str] = Field(
        default_factory=list,
        description="The records it is about: the saved messages a mailbox act changes, or the calendar entry an event "
        "act moves, cancels or answers.",
    )
    calendar: str | None = Field(None, description="The calendar an event goes on.")
    when: str | None = Field(None, description="The day or time of an event.")
    folder: str | None = Field(None, description="The folder a file is written to, or a mailbox act moves messages to.")
    label: str | None = Field(None, description="The label a mailbox act puts on the messages.")
    folder_name: str | None = Field(
        None, description="What the person saw the picked folder called, when the channel's own id for it differs."
    )
    label_name: str | None = Field(
        None, description="What the person saw the picked label called, when the channel's own id for it differs."
    )
    start: str | None = Field(None, description="When an event starts, as ISO 8601 text.")
    end: str | None = Field(None, description="When an event ends, as ISO 8601 text.")
    title: str | None = Field(None, description="What an event is called.")
    alarm_minutes: int | None = Field(None, ge=0, le=40320, description="Minutes before the start an alarm rings.")
    answer: Literal["accepted", "tentative", "declined", "propose"] | None = Field(
        None, description="How an invitation is answered: accepted, tentative, declined or propose a new time."
    )
    proposed_start: str | None = Field(None, description="The start a proposed new time suggests.")
    proposed_end: str | None = Field(None, description="The end a proposed new time suggests.")

    @property
    def what(self) -> str:
        """The action this target does, the kind's first when none is named."""
        return self.action or ACT_ACTIONS[self.kind][0]

    @model_validator(mode="after")
    def _complete(self) -> ActTargetIn:
        what = self.what
        if what not in ACT_ACTIONS[self.kind]:
            raise ValueError(f"a {self.kind} act can't {what}: it can {', '.join(ACT_ACTIONS[self.kind])}")
        if self.kind == "message" and not any(r.role == "to" for r in self.recipients):
            raise ValueError("a message goes to at least one person")
        if self.kind == "mailbox":
            if self.recipients:
                raise ValueError("a mailbox act has no recipients")
            if not self.about:
                raise ValueError("a mailbox act names the saved messages it is about")
            if what == "move" and not _filled(self.folder):
                raise ValueError("moving messages names the folder")
            if what == "label" and not _filled(self.label):
                raise ValueError("labeling messages names the label")
        if self.kind == "calendar":
            if self.recipients:
                raise ValueError("an event act has no recipients: an answer goes to the organizer")
            if what == "create":
                if not _filled(self.calendar):
                    raise ValueError("a calendar act names the calendar and the time")
                if not (_filled(self.when) or (_filled(self.start) and _filled(self.end) and _filled(self.title))):
                    raise ValueError("a calendar act names the calendar and the time")
            else:
                if len(self.about) != 1:
                    raise ValueError(f"{what} names one calendar entry")
                if what == "move" and not _filled(self.start):
                    raise ValueError("moving an event names its new start")
                if what == "answer":
                    if self.answer is None:
                        raise ValueError("an answer says accepted, tentative, declined or propose")
                    if self.answer == "propose" and not (_filled(self.proposed_start) and _filled(self.proposed_end)):
                        raise ValueError("proposing a new time names the proposed start and end")
        if self.kind == "file" and not _filled(self.folder):
            raise ValueError("a file act names the folder")
        return self


class ActReminderIn(BaseModel):
    """What makes a draft a reminder act: the to-do it reminds the person of and the reminder time it is for. Only the
    engine's own reminders draft one."""

    model_config = ConfigDict(extra="forbid")

    action: str = Field(min_length=1, description="The id of the to-do.")
    at: AwareDatetime = Field(description="The reminder time it is for.")


class ActNoticeTitleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, description="The item's title.")
    level: Literal["open", "internal"] = Field(description="The item's data level.")


class ActNoticeIn(BaseModel):
    """What makes a draft a notice act: how many items wait, the titles shown (none for a count only) and whether it is
    the person's test. Only the engine's own notices draft one."""

    model_config = ConfigDict(extra="forbid")

    count: int = Field(ge=0, description="How many items wait.")
    titles: list[ActNoticeTitleIn] = Field(default_factory=list, description="The titles the notice shows, if any.")
    test: bool = Field(False, description="True for the test the person asked for.")


class ActDraftOp(OpModel):
    """Draft something to go outside the workspace on the person's behalf: a message, a change to the mailbox, a
    calendar change or a file, on a channel and an account, with its content in named parts. It sends nothing: it
    waits for the person's yes on this exact content. It is an outbound op, so from the assistant or an add-on it
    waits for the person, and from outside content it is refused. Undo takes the draft away while it is still a
    draft."""

    op: Literal["act.draft"] = "act.draft"
    channel: str = Field(min_length=1, description="The channel that will carry it out.")
    target: ActTargetIn = Field(description="Where it goes and what it does.")
    parts: Annotated[dict[str, str], WRITTEN] = Field(
        default_factory=dict, description="The content in named parts, exactly as it will go; a mailbox act has none."
    )
    template: ActTemplate | None = Field(None, description="The template the content was rendered from, if any.")
    sources: list[str] = Field(default_factory=list, description="Ids of the saved inputs the content draws on.")
    facts: list[str] = Field(
        default_factory=list,
        description="Ids of the facts the content states to its readers. A fact you only inferred is never stated to "
        "anyone else, and a fact older than its freshness limit is held for the person to check.",
    )
    in_reply_to: str | None = Field(None, description="The id of the saved message it answers, if it does.")
    project: str | None = Field(None, description="The id of the project it is about, if any.")
    account: str | None = Field(
        None,
        description="The account that carries it, as the sign-in or mailbox it goes through. Left out, a reply, a "
        "mailbox act or an answer uses the account the message or invitation came in on, and a new message the account "
        "last picked.",
    )
    reminder: ActReminderIn | None = Field(
        None,
        description="Set only by the engine's own reminders, which draft a reminder to the person themselves; from "
        "anyone else it is refused.",
    )
    notice: ActNoticeIn | None = Field(
        None,
        description="Set only by the engine's own notices, which draft a notice to the person's own address; from "
        "anyone else it is refused.",
    )
    week: str | None = Field(
        None,
        description="Set only when the person drafts the week's message from the Monday briefing: the week's record it "
        "is for; from anyone else it is refused.",
    )

    @model_validator(mode="after")
    def _complete(self) -> ActDraftOp:
        # A mailbox act has no content and an event act's content is its fields (a note with it is optional).
        if self.target.kind in ("message", "file") and not any(str(v).strip() for v in self.parts.values()):
            raise ValueError("an act has some content")
        if self.target.what in ACT_REPLY_ACTIONS and not (self.in_reply_to or "").strip():
            raise ValueError(f"{self.target.what} names the saved message it answers")
        return self

    def describe(self, view: Any = None) -> str | None:
        return "Draft something to send"


class ActEditOp(OpModel):
    """The person's change to a draft's content or recipients. It clears their yes: the act is a draft again and
    needs a new one. Only the person uses it; Undo puts the old content back."""

    op: Literal["act.edit"] = "act.edit"
    id: str = Field(description="The id of the act.")
    read_version: int = Field(ge=1, description="The version of the act the person was looking at.")
    parts: Annotated[dict[str, str] | None, WRITTEN] = Field(
        None, description="The content, replacing the parts now there."
    )
    recipients: list[ActRecipientIn] | None = Field(None, description="Who it goes to, replacing the list now there.")
    account: str | None = Field(None, description="The account that carries it, replacing the one now named.")

    @model_validator(mode="after")
    def _changes_something(self) -> ActEditOp:
        if self.parts is None and self.recipients is None and self.account is None:
            raise ValueError("name what to change")
        return self

    def describe(self, view: Any = None) -> str | None:
        return f"Change {named(view, 'act', self.id)}"


class ActApproveOp(OpModel):
    """The person's yes on one exact act: the fingerprint their screen showed, and the recipients called out that they
    acknowledged. Refused when what the yes covers is different now, or when a recipient called out, or a password, a
    code or an account number it holds, isn't acknowledged. Only the person's own click makes it; nothing else may.
    Undo takes the yes back while nothing has been sent."""

    op: Literal["act.approve"] = "act.approve"
    id: str = Field(description="The id of the act.")
    fingerprint: str = Field(min_length=1, description="The fingerprint the person's screen showed.")
    acknowledged: list[str] = Field(
        default_factory=list,
        description="The recipients called out, and the passwords, codes and account numbers it holds, that the person "
        "ticked, by key.",
    )
    by_standing: str | None = Field(
        None,
        description="The id of the person's standing yes for reminders, when the engine approves a reminder act that "
        "matches it exactly. Only the engine's reminders write it; a person's click on an act never carries it.",
    )
    in_turn: bool = Field(
        False,
        description="The person said yes to several at once: the act is carried out in its turn, in the background.",
    )

    def describe(self, view: Any = None) -> str | None:
        return f"Approve {named(view, 'act', self.id)}"


class ActAllowSidesOp(OpModel):
    """The person's explicit allowance of the information an act uses from sides other than its own: exactly the added
    sides it names (and, when the act may use a side that could not be told, `unknown`), so that a yes can follow. With
    none named it takes an allowance back. It covers the act only as it is now: a change to its content, recipients or
    channel voids it. Only the person's own choice makes it; nothing else may. Undo takes it back."""

    op: Literal["act.allow_sides"] = "act.allow_sides"
    id: str = Field(description="The id of the act.")
    sides: list[str] = Field(
        default_factory=list, description="The added sides allowed, by side id: exactly the ones the act has."
    )
    unknown: bool = Field(False, description="Whether a side that could not be told is allowed as well.")
    fingerprint: str | None = Field(
        None,
        description="The fingerprint the person's screen showed when they ticked. When given, an act that is different "
        "now (its content, recipients, addresses or channel) is refused and nothing is recorded.",
    )

    def describe(self, view: Any = None) -> str | None:
        return f"Allow information from other sides in {named(view, 'act', self.id)}"


class ActWithdrawOp(OpModel):
    """The person takes an act back: it will not go. Only the person uses it; Undo brings it back as it was."""

    op: Literal["act.withdraw"] = "act.withdraw"
    id: str = Field(description="The id of the act.")

    def describe(self, view: Any = None) -> str | None:
        return f"Take back {named(view, 'act', self.id)}"


class ActConfirmSentOp(OpModel):
    """The person says an act went out: the message they copied, or the one the app could not confirm. Only the person
    uses it; Undo puts the act back as it was."""

    op: Literal["act.confirm_sent"] = "act.confirm_sent"
    id: str = Field(description="The id of the act.")

    def describe(self, view: Any = None) -> str | None:
        return f"Mark {named(view, 'act', self.id)} as sent"


class ActResendOp(OpModel):
    """The person says to send an act again that the app could not confirm went out. It becomes approved again, if what
    their yes covered is the same, and goes when the person sends it. Only the person uses it; Undo puts it back."""

    op: Literal["act.resend"] = "act.resend"
    id: str = Field(description="The id of the act.")

    def describe(self, view: Any = None) -> str | None:
        return f"Send {named(view, 'act', self.id)} again"


class ActUndoOp(OpModel):
    """The person takes back a sent act where its channel can: a mailbox act moved back, a label removed or a message
    marked unread, an event it created deleted. A sent message, or a change or answer others were told of, can't be
    taken back. The op records the person's request; the publisher then asks the channel, once, and records what
    happened. Only the person uses it."""

    op: Literal["act.undo"] = "act.undo"
    id: str = Field(description="The id of the act.")
    in_turn: bool = Field(
        False, description="The person took several back at once: the act is taken back in its turn, in the background."
    )

    def describe(self, view: Any = None) -> str | None:
        return f"Take back what {named(view, 'act', self.id)} did"


class ActSendingOp(OpModel):
    """The publisher is about to call the channel, with the attempt key it will use. Only the publisher writes it."""

    op: Literal["act.sending"] = "act.sending"
    id: str = Field(description="The id of the act.")
    attempt_key: str = Field(min_length=1, description="The key the channel is called with.")
    fingerprint: str = Field(min_length=1, description="What the publisher found the yes covers now.")
    at: AwareDatetime = Field(description="When the attempt started.")


class ActSentOp(OpModel):
    """The channel said it went out. Only the publisher writes it."""

    op: Literal["act.sent"] = "act.sent"
    id: str = Field(description="The id of the act.")
    attempt_key: str = Field(min_length=1, description="The key of the attempt.")
    service_id: str = Field(description="The id the service gave it.")
    at: AwareDatetime = Field(description="When it went out.")
    did: dict[str, Any] | None = Field(
        None,
        description="What the channel says the act changed, in its own plain values, kept for taking it back.",
    )


class ActFailedOp(OpModel):
    """The channel said it did not go out, and why. Only the publisher writes it."""

    op: Literal["act.failed"] = "act.failed"
    id: str = Field(description="The id of the act.")
    attempt_key: str = Field(min_length=1, description="The key of the attempt.")
    kind: Literal["auth", "refused", "outage", "offline", "no_folder"] = Field(
        description="How the channel classified it."
    )
    reason: str = Field(description="Why, in plain words for the person.")
    at: AwareDatetime = Field(description="When it failed.")


class ActUncertainOp(OpModel):
    """The service's answer was lost and the channel can't say what happened, or the channel began the act and could not
    finish it. Only the publisher writes it."""

    op: Literal["act.uncertain"] = "act.uncertain"
    id: str = Field(description="The id of the act.")
    why: str = Field(
        description="A code for why it is uncertain: lost_answer, no_status, no_channel, or part_done for an act the "
        "channel began and could not finish."
    )
    at: AwareDatetime = Field(description="When the publisher gave up asking.")
    reason: str | None = Field(None, description="For part_done: how far it got, in plain words for the person.")
    did: dict[str, Any] | None = Field(
        None, description="What the channel says the act changed so far, handed back when it is carried out again."
    )


class ActStaleOp(OpModel):
    """What the person's yes covered changed, so it needs a new one. Only the publisher writes it."""

    op: Literal["act.stale"] = "act.stale"
    id: str = Field(description="The id of the act.")
    why: list[str] = Field(
        description="What changed: content, recipients, template or channel, or code (it holds a password or a code "
        "that the yes didn't tick)."
    )


class ActReopenOp(OpModel):
    """The channel says an attempt never reached the service, so the act is approved again; it is never sent again by
    itself. Only the publisher writes it."""

    op: Literal["act.reopen"] = "act.reopen"
    id: str = Field(description="The id of the act.")
    attempt_key: str = Field(min_length=1, description="The key of the attempt.")
    at: AwareDatetime = Field(description="When the channel said so.")


class ActUndoneOp(OpModel):
    """The channel took a sent act back. Only the publisher writes it."""

    op: Literal["act.undone"] = "act.undone"
    id: str = Field(description="The id of the act.")
    at: AwareDatetime = Field(description="When the channel took it back.")


class ActUndoFailedOp(OpModel):
    """The channel could not take a sent act back, and why. The act stays sent. Only the publisher writes it."""

    op: Literal["act.undo_failed"] = "act.undo_failed"
    id: str = Field(description="The id of the act.")
    kind: Literal["auth", "refused", "outage", "offline", "no_folder"] = Field(
        description="How the channel classified it."
    )
    reason: str = Field(description="Why, in plain words for the person.")
    unclear: bool = Field(
        False, description="Its service gave no clear answer to taking it back, so it may have come back all the same."
    )
    at: AwareDatetime = Field(description="When it failed.")


class ActReminderWithdrawnOp(OpModel):
    """A reminder act that had not gone out is withdrawn because its to-do was snoozed, cleared, reworded, finished or
    dropped. Only the publisher writes it."""

    op: Literal["act.reminder_withdrawn"] = "act.reminder_withdrawn"
    id: str = Field(description="The id of the act.")
    why: Literal["moved", "reworded", "ended"] = Field(
        description="moved: the reminder time changed or was cleared. reworded: the to-do's words changed. ended: the "
        "to-do is finished, dropped or on hold."
    )
    at: AwareDatetime = Field(description="When it was withdrawn.")


class ActPassedOverOp(OpModel):
    """An act waiting for its turn among several couldn't be carried out, or its service gave no clear answer,
    and why. It leaves the line, so it is never tried again by itself; one still `sending` is asked about as any other.
    Only the publisher writes it."""

    op: Literal["act.passed_over"] = "act.passed_over"
    id: str = Field(description="The id of the act.")
    reason: str = Field(description="Why, in plain words for the person.")
    unclear: bool = Field(
        False, description="For one asked back: nobody knows how far taking it back got, so it may have come back."
    )
    at: AwareDatetime = Field(description="When it was passed over.")


class ActReminderUndoOp(OpModel):
    """A reminder's event is asked back from the calendar it went to, because its to-do was snoozed, cleared, finished,
    dropped or put on hold before the alarm. Only for an event the engine's own reminder made, whose time is still
    ahead; the service's answer is recorded as for any act taken back. Only the publisher writes it."""

    op: Literal["act.reminder_undo"] = "act.reminder_undo"
    id: str = Field(description="The id of the act.")
    why: Literal["moved", "ended"] = Field(
        description="moved: the reminder time changed or was cleared. ended: the to-do is finished, dropped or on hold."
    )
    at: AwareDatetime = Field(description="When it was asked back.")


class ReminderEntryOp(OpModel):
    """The engine keeps a to-do's reminder on the app's own calendar: with a time it makes the entry (an alarm at that
    time), or moves and rewords the one it made; with no time it removes it. Local data: nothing leaves the workspace,
    so it is no act and needs no yes. Only the engine's own reminders use it; Undo takes the change back."""

    op: Literal["reminder.entry"] = "reminder.entry"
    action: str = Field(min_length=1, description="The id of the to-do.")
    at: AwareDatetime | None = Field(
        None, description="The reminder time; left out, the entry made for this to-do is removed."
    )

    def describe(self, view: Any = None) -> str | None:
        return "Put a reminder on the calendar" if self.at is not None else "Take a reminder off the calendar"


class StandingYesGiveOp(OpModel):
    """The person's standing yes for reminders: reminders that go only to them (a message to their own address, or an
    event with an alarm on the account's own calendar), on the one account, rendered from the core's reminder template
    at the version they saw, are approved without a click on each. Refused when the template is different now or the
    account can't act. Only the person's own choice makes it; Undo ends it."""

    op: Literal["standing_yes.give"] = "standing_yes.give"
    account: str = Field(min_length=1, description="The account the reminders go through.")
    form: Literal["mail", "calendar", "notice"] = Field(
        description="calendar: an event with an alarm on the account's own calendar. mail: a message. notice: a "
        "notice by mail to one of the person's own addresses (`address`), for what waits on them."
    )
    template_version: str = Field(
        min_length=1, description="The version of the reminder or notice template the person saw."
    )
    address: str | None = Field(
        None,
        description="For a notice: one of the person's own addresses, from their record; never typed in. Not given for "
        "a reminder.",
    )

    def describe(self, view: Any = None) -> str | None:
        return "Let reminders go without asking"


class StandingYesEndOp(OpModel):
    """The person ends their standing yes for reminders. It stops approving at once; Undo brings it back. Only the
    person's own choice makes it."""

    op: Literal["standing_yes.end"] = "standing_yes.end"
    id: str = Field(description="The id of the standing yes.")

    def describe(self, view: Any = None) -> str | None:
        return "Stop letting reminders go without asking"


Op = Annotated[
    NoteOp
    | FactOp
    | EventAddOp
    | EventSetOp
    | EventGuestsOp
    | EventCancelOp
    | SeriesAddOp
    | SeriesLinkOp
    | AgendaAddOp
    | RecordSetOp
    | RecordLogOp
    | ActionAddOp
    | ActionReplyOp
    | ActionCloseOp
    | ActionHoldOp
    | ActionUnholdOp
    | ActionOwnersOp
    | ActionDropOp
    | ActionMoveOp
    | ActionTieOp
    | ActionRepeatOp
    | ActionPartOp
    | ActionNewsOp
    | QuestionAddOp
    | QuestionDoneOp
    | QuestionUpdateOp
    | QuestionKeepOpenOp
    | QuestionMoveOp
    | QuestionDropOp
    | QuestionAskAgainOp
    | QuestionMarkSentOp
    | PersonAddOp
    | PersonContactOp
    | PersonAwayOp
    | AwayReadOp
    | WeekReadOp
    | WeekGoalsOp
    | AreaOfferOp
    | RequestNeedsSideOp
    | RequestPickSideOp
    | ActionCreateDraftOp
    | ActionDeclineDraftOp
    | QuestionAllowSidesOp
    | PersonOfferOp
    | PersonKeepOfferOp
    | PersonStanceOp
    | PersonJoinOp
    | PersonMembershipOp
    | PersonLeaveOp
    | StageMoveOp
    | RecordDeleteOp
    | FileForgetOp
    | PersonForgetOp
    | PersonSameOp
    | OrganizationSameOp
    | FactJoinOp
    | AreaReaderOp
    | FileAddOp
    | ProjectAddOp
    | ProjectRoleOp
    | RecordEditOp
    | TextEditOp
    | TextProposeOp
    | TextCopyOp
    | TextAcceptOp
    | TextDiscardOp
    | TextDraftOp
    | AnswerOp
    | SettingProposeOp
    | ListAddOp
    | ListRenameOp
    | ListMergeOp
    | ListRetireOp
    | MailRestoreOp
    | WorkDraftOp
    | SourceLimitOp
    | SourceWidenOp
    | WatchAcceptCopyOp
    | SecretKeepOp
    | SecretNotOneOp
    | ViewAddOp
    | ViewSetOp
    | ViewRemoveOp
    | ReportDraftOp
    | LessonAddOp
    | LessonUpdateOp
    | GlossaryAddOp
    | GlossaryUpdateOp
    | RoutingAddOp
    | StyleAddOp
    | KnowledgeRetireOp
    | RuleAddOp
    | RuleRetireOp
    | ActDraftOp
    | ActEditOp
    | ActApproveOp
    | ActAllowSidesOp
    | ActWithdrawOp
    | ActConfirmSentOp
    | ActResendOp
    | ActSendingOp
    | ActSentOp
    | ActFailedOp
    | ActUncertainOp
    | ActStaleOp
    | ActReopenOp
    | ActUndoOp
    | ActUndoneOp
    | ActUndoFailedOp
    | ActReminderWithdrawnOp
    | ActReminderUndoOp
    | ActPassedOverOp
    | ReminderEntryOp
    | StandingYesGiveOp
    | StandingYesEndOp,
    Field(discriminator="op"),
]

OP_MODELS: dict[str, type[OpModel]] = {
    "note": NoteOp,
    "fact": FactOp,
    "event.add": EventAddOp,
    "event.set": EventSetOp,
    "event.guests": EventGuestsOp,
    "event.cancel": EventCancelOp,
    "series.add": SeriesAddOp,
    "series.link": SeriesLinkOp,
    "agenda.add": AgendaAddOp,
    "record.set": RecordSetOp,
    "record.log": RecordLogOp,
    "action.add": ActionAddOp,
    "action.reply": ActionReplyOp,
    "action.close": ActionCloseOp,
    "action.hold": ActionHoldOp,
    "action.unhold": ActionUnholdOp,
    "action.owners": ActionOwnersOp,
    "action.drop": ActionDropOp,
    "action.move": ActionMoveOp,
    "action.tie": ActionTieOp,
    "action.repeat": ActionRepeatOp,
    "action.part": ActionPartOp,
    "action.news": ActionNewsOp,
    "question.add": QuestionAddOp,
    "question.done": QuestionDoneOp,
    "question.update": QuestionUpdateOp,
    "question.keep_open": QuestionKeepOpenOp,
    "question.move": QuestionMoveOp,
    "question.drop": QuestionDropOp,
    "question.ask_again": QuestionAskAgainOp,
    "question.mark_sent": QuestionMarkSentOp,
    "person.add": PersonAddOp,
    "person.contact": PersonContactOp,
    "person.away": PersonAwayOp,
    "away.read": AwayReadOp,
    "week.read": WeekReadOp,
    "week.goals": WeekGoalsOp,
    "area.offer": AreaOfferOp,
    "request.needs_side": RequestNeedsSideOp,
    "request.pick_side": RequestPickSideOp,
    "action.create_draft": ActionCreateDraftOp,
    "action.decline_draft": ActionDeclineDraftOp,
    "question.allow_sides": QuestionAllowSidesOp,
    "person.offer": PersonOfferOp,
    "person.keep_offer": PersonKeepOfferOp,
    "person.stance": PersonStanceOp,
    "person.facts_side": PersonFactsSideOp,
    "person.join": PersonJoinOp,
    "person.membership": PersonMembershipOp,
    "person.leave": PersonLeaveOp,
    "stage.move": StageMoveOp,
    "record.delete": RecordDeleteOp,
    "file.forget": FileForgetOp,
    "person.forget": PersonForgetOp,
    "person.same": PersonSameOp,
    "organization.same": OrganizationSameOp,
    "fact.join": FactJoinOp,
    "area.reader": AreaReaderOp,
    "file.add": FileAddOp,
    "project.add": ProjectAddOp,
    "project.role": ProjectRoleOp,
    "record.edit": RecordEditOp,
    "text.edit": TextEditOp,
    "text.propose": TextProposeOp,
    "text.copy": TextCopyOp,
    "text.accept": TextAcceptOp,
    "text.discard": TextDiscardOp,
    "text.draft": TextDraftOp,
    "answer": AnswerOp,
    "setting.propose": SettingProposeOp,
    "list.add": ListAddOp,
    "list.rename": ListRenameOp,
    "list.merge": ListMergeOp,
    "list.retire": ListRetireOp,
    "mail.restore": MailRestoreOp,
    "work.draft": WorkDraftOp,
    "source.limit": SourceLimitOp,
    "source.widen": SourceWidenOp,
    "watch.accept_copy": WatchAcceptCopyOp,
    "secret.keep": SecretKeepOp,
    "secret.not_one": SecretNotOneOp,
    "view.add": ViewAddOp,
    "view.set": ViewSetOp,
    "view.remove": ViewRemoveOp,
    "rule.add": RuleAddOp,
    "rule.retire": RuleRetireOp,
    "report.draft": ReportDraftOp,
    "lesson.add": LessonAddOp,
    "lesson.update": LessonUpdateOp,
    "glossary.add": GlossaryAddOp,
    "glossary.update": GlossaryUpdateOp,
    "routing.add": RoutingAddOp,
    "style.add": StyleAddOp,
    "knowledge.retire": KnowledgeRetireOp,
    "act.draft": ActDraftOp,
    "act.edit": ActEditOp,
    "act.approve": ActApproveOp,
    "act.allow_sides": ActAllowSidesOp,
    "act.withdraw": ActWithdrawOp,
    "act.confirm_sent": ActConfirmSentOp,
    "act.resend": ActResendOp,
    "act.sending": ActSendingOp,
    "act.sent": ActSentOp,
    "act.failed": ActFailedOp,
    "act.uncertain": ActUncertainOp,
    "act.stale": ActStaleOp,
    "act.reopen": ActReopenOp,
    "act.undo": ActUndoOp,
    "act.undone": ActUndoneOp,
    "act.undo_failed": ActUndoFailedOp,
    "act.reminder_withdrawn": ActReminderWithdrawnOp,
    "act.reminder_undo": ActReminderUndoOp,
    "act.passed_over": ActPassedOverOp,
    "reminder.entry": ReminderEntryOp,
    "standing_yes.give": StandingYesGiveOp,
    "standing_yes.end": StandingYesEndOp,
}

#: Whether an op's handler overwrites fields of a record that already exists (design 6.7, "A run's changes never
#: overwrite an edit made while it ran"). A run's overwrite of a record the person changed after the run read it is held
#: for the person. Merge, append, create and status-guarded ops are not here: they keep what the person added or refuse
#: on their own preconditions. `series.add` overwrites only when it carries `events`; see `overwritten_by`. Every op in
#: `OP_MODELS` is in exactly one of the two sets (the self-check fails otherwise).
OVERWRITING_OPS: frozenset[str] = frozenset(
    {
        "record.set",
        "event.set",
        "event.cancel",
        "action.move",
        "action.hold",
        "action.unhold",
        "action.owners",
        "action.part",
        "action.tie",
        "action.repeat",
        "person.stance",
        "person.facts_side",
        "person.membership",
        "series.add",
    }
)
NON_OVERWRITING_OPS: frozenset[str] = frozenset(
    {
        "person.join",
        "person.leave",
        "note",
        "fact",
        "event.add",
        "event.guests",
        "series.link",
        "agenda.add",
        "record.log",
        "action.add",
        "action.reply",
        "action.close",
        "action.drop",
        "action.news",
        "question.add",
        "question.done",
        "question.update",
        "question.keep_open",
        "question.move",
        "question.drop",
        "question.ask_again",
        "question.mark_sent",
        "person.add",
        "person.contact",
        "person.away",
        "away.read",
        "week.read",
        "week.goals",
        "area.offer",
        "request.needs_side",
        "request.pick_side",
        "action.create_draft",
        "action.decline_draft",
        "question.allow_sides",
        "person.offer",
        "person.keep_offer",
        "stage.move",
        "record.delete",
        "file.forget",
        "person.forget",
        "person.same",
        "organization.same",
        "fact.join",
        "area.reader",
        "file.add",
        "project.add",
        "project.role",
        "record.edit",
        "text.edit",
        "text.propose",
        "text.copy",
        "text.accept",
        "text.discard",
        "text.draft",
        "answer",
        "setting.propose",
        "list.add",
        "list.rename",
        "list.merge",
        "list.retire",
        "mail.restore",
        "work.draft",
        "source.limit",
        "source.widen",
        "watch.accept_copy",
        "secret.keep",
        "secret.not_one",
        "view.add",
        "view.set",
        "view.remove",
        "rule.add",
        "rule.retire",
        "report.draft",
        "lesson.add",
        "lesson.update",
        "glossary.add",
        "glossary.update",
        "routing.add",
        "style.add",
        "knowledge.retire",
        "act.draft",
        "act.edit",
        "act.approve",
        "act.allow_sides",
        "act.withdraw",
        "act.confirm_sent",
        "act.resend",
        "act.sending",
        "act.sent",
        "act.failed",
        "act.uncertain",
        "act.stale",
        "act.reopen",
        "act.undo",
        "act.undone",
        "act.undo_failed",
        "act.reminder_withdrawn",
        "act.reminder_undo",
        "act.passed_over",
        "reminder.entry",
        "standing_yes.give",
        "standing_yes.end",
    }
)


def overwritten_by(op: Any) -> list[tuple[str, str]]:
    """The existing records (kind, id) that an op's handler overwrites fields of; empty for an op that doesn't."""
    name = getattr(op, "op", None)
    if name not in OVERWRITING_OPS:
        return []
    if name == "record.set":
        return [(op.kind, op.id)]
    if name in ("event.set", "event.cancel"):
        return [("event", op.id)]
    if name == "person.stance":
        return [("person", op.id)]
    if name == "series.add":
        return [("event", entry) for entry in op.events]
    return [("action", op.id)]  # the action.* ops


#: The outward act's ops that only the publisher writes: the states from sending onward (design 6.12).
ACT_PUBLISHER_OPS = frozenset(
    {
        "act.sending",
        "act.sent",
        "act.failed",
        "act.uncertain",
        "act.stale",
        "act.reopen",
        "act.undone",
        "act.undo_failed",
        "act.reminder_withdrawn",
        "act.reminder_undo",
        "act.passed_over",
    }
)
#: The outward act's ops only the person makes: their yes, a change, a take-back and their answers about what went out.
#: Approving has its own invariant (`act-approval`); the rest are in `PERSON_ONLY_OPS`.
ACT_PERSON_OPS = frozenset(
    {
        "act.edit",
        "act.allow_sides",
        "act.withdraw",
        "act.confirm_sent",
        "act.resend",
        "act.undo",
        "standing_yes.give",
        "standing_yes.end",
    }
)
#: The person's standing yes for reminders: given and ended only by the person's own choice (design 6.12).
STANDING_YES_OPS = frozenset({"standing_yes.give", "standing_yes.end"})
#: Every op of the outward act. All are outbound tier: none is applied on its own, by a rule or from an input.
ACT_OPS = frozenset({"act.draft", "act.approve"}) | ACT_PERSON_OPS | ACT_PUBLISHER_OPS

#: The ops that keep what the assistant learned (design 6.22).
KNOWLEDGE_OPS = {
    "lesson.add",
    "lesson.update",
    "glossary.add",
    "glossary.update",
    "routing.add",
    "style.add",
    "knowledge.retire",
}
#: The ops that add an entry, a standing rule included. Whatever tier they have, one that doesn't come from the
#: person's own words still applies, as a proposal: an entry changes nothing until the person keeps it.
KNOWLEDGE_ADD_OPS = {"lesson.add", "glossary.add", "routing.add", "style.add", "rule.add"}
#: The ops that change an entry. From learning about a correction, one that only describes applies at once, as an added
#: entry does; one that grants power waits for the person.
KNOWLEDGE_UPDATE_OPS = {"lesson.update", "glossary.update"}

#: Ops only the person makes: from anyone else they are refused, never held.
PERSON_ONLY_OPS = {
    "person.keep_offer",
    "person.facts_side",
    "person.join",
    "person.membership",
    "person.leave",
    "request.pick_side",
    "action.create_draft",
    "action.decline_draft",
    "question.allow_sides",
    "file.forget",
    "person.forget",
    "person.same",
    "organization.same",
    "area.reader",
    "text.edit",
    "text.copy",
    "text.accept",
    "text.discard",
    "record.edit",
    "action.reply",
    "question.update",
    "question.keep_open",
    "question.move",
    "question.ask_again",
    "question.mark_sent",
    "source.widen",
    "watch.accept_copy",
    "secret.keep",
    "secret.not_one",
    "view.add",
    "view.set",
    "view.remove",
    *ACT_PERSON_OPS,
}

TIERS: dict[str, Tier] = (
    {name: "data" for name in OP_MODELS}
    | {
        "record.delete": "system",
        "project.add": "system",
        "project.role": "system",
        "list.add": "system",
        "list.rename": "system",
        "list.merge": "system",
        "list.retire": "system",
        "mail.restore": "system",
        "rule.add": "system",
        "rule.retire": "system",
        "person.stance": "system",
        "person.same": "system",
        "organization.same": "system",
        "area.reader": "system",
        "agenda.add": "system",
    }
    | {name: "system" for name in KNOWLEDGE_OPS}
    | {name: "outbound" for name in ACT_OPS}
)

#: Ops whose evidence is required (record.set requires it for the fields in EVIDENCE_FIELDS).
NEEDS_EVIDENCE = {
    "fact",
    "event.add",
    "event.set",
    "event.guests",
    "event.cancel",
    "series.add",
    "series.link",
    "agenda.add",
    "action.add",
    "action.close",
    "action.hold",
    "action.unhold",
    "action.owners",
    "action.drop",
    "action.move",
    "action.tie",
    "action.repeat",
    "action.part",
    "action.news",
    "question.drop",
    "question.done",
    "person.contact",
    "person.away",
    "person.stance",
    "project.role",
    "source.limit",
}
#: Ops that need evidence from the assistant but not when the person makes them: their own act is not a claim from an
#: input, so a person's action or screen may use them without a quote.
EVIDENCE_UNLESS_PERSON = {
    "agenda.add",
    "action.close",
    "action.hold",
    "action.unhold",
    "action.owners",
    "action.drop",
    "action.move",
    "action.repeat",
    "action.part",
    "question.drop",
}
EVIDENCE_FIELDS = {
    "due",
    "status",
    "owners",
    "target",
    "owner",
    "event",
    "series",
    "effort_minutes",
    "remind_at",
    "relation",
    "needed_by",
}

#: Fields record.set may change, per kind.
SETTABLE: dict[str, set[str]] = {
    "project": {"status", "phase", "target", "priority", "summary", "parent", "language", "owner"},
    "action": {"text", "due", "notes", "event", "series", "effort_minutes", "remind_at"},
    "question": {"title", "text", "event", "series", "needed_by"},
    "fact": {"event", "series", "remind_at"},
    "person": {"role", "org", "why_they_matter", "side", "relation"},
}


TOPIC_MAX = 60
#: The longest one entry of `applied` or `missing` is kept, and the most entries of either that one answer keeps.
CLAIM_MAX = 200
CLAIMS_MAX = 20


class ByKindStep(BaseModel):
    """A step decided by what was learned only because its item is of the entry's kind of work."""

    model_config = ConfigDict(extra="ignore")

    op: int = Field(ge=0)
    entry: str = Field(min_length=1)


class OmittedOp(BaseModel):
    """An op a correcting answer left out on purpose: its name as `dropped_ops` reports it, and why."""

    model_config = ConfigDict(extra="forbid")

    op: str
    reason: str


class ChangesetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = ""
    topic: str = ""
    ops: list[Any] = Field(default_factory=list)
    #: Reading notes only: the person's own note is a question to the assistant, not material to record.
    ask: bool = False
    #: The ids of the knowledge entries the run says it applied. The dispatcher keeps only those the run was given.
    applied: list[str] = Field(default_factory=list)
    #: Steps where the run applied a lesson or routing entry only because the item is of the entry's kind of work,
    #: not the entry's own item: {"op": <the step's index>, "entry": <the entry's id>}. Such a step is marked for the
    #: person.
    by_kind: list[ByKindStep] = Field(default_factory=list)
    #: What the run needed and no op could do, each in a few words, instead of improvising with another op.
    missing: list[str] = Field(default_factory=list)
    #: Ops a correcting answer left out that had no problem, each named as `dropped_ops` reports it, with the reason.
    omitted: list[OmittedOp] = Field(default_factory=list)

    @field_validator("by_kind", mode="before")
    @classmethod
    def _by_kind(cls, value: Any) -> list[dict[str, Any]]:
        """Each step a model names with an index and an entry id; anything else it sends is dropped."""
        found: list[dict[str, Any]] = []
        for item in value if isinstance(value, list) else []:
            if isinstance(item, dict) and isinstance(item.get("op"), int) and isinstance(item.get("entry"), str):
                entry = item["entry"].strip()
                if item["op"] >= 0 and entry and {"op": item["op"], "entry": entry} not in found:
                    found.append({"op": item["op"], "entry": entry})
        return found[:CLAIMS_MAX]

    @field_validator("omitted", mode="before")
    @classmethod
    def whole_omissions(cls, value: Any) -> list[dict[str, str]]:
        """Only entries that name an op and give a reason count; anything else a model sends is dropped."""
        found: list[dict[str, str]] = []
        for item in value if isinstance(value, list) else []:
            if not isinstance(item, dict):
                continue
            name = " ".join(str(item.get("op") or "").split())
            reason = " ".join(str(item.get("reason") or "").split())[:CLAIM_MAX]
            if name and reason:
                found.append({"op": name, "reason": reason})
        return found[:CLAIMS_MAX]

    @field_validator("applied", "missing", mode="before")
    @classmethod
    def short_list(cls, value: Any) -> list[str]:
        """A list of short words: anything else a model sends is dropped, blanks and repeats go, and each entry is
        kept to one line."""
        if not isinstance(value, list):
            return []
        found: list[str] = []
        for item in value:
            words = " ".join(item.split()) if isinstance(item, str) else ""
            words = words[:CLAIM_MAX]
            if words and words not in found:
                found.append(words)
        return found[:CLAIMS_MAX]

    @field_validator("topic", mode="before")
    @classmethod
    def short_topic(cls, value: Any) -> str:
        """A few words naming what the input is about, for its title: kept to one line and cut at a word."""
        words = " ".join(str(value or "").split())
        if len(words) <= TOPIC_MAX:
            return words
        return words[:TOPIC_MAX].rsplit(" ", 1)[0].rstrip(" ,;:-")

    @field_validator("ops", mode="before")
    @classmethod
    def parse_ops(cls, values: Any, info: ValidationInfo) -> list[OpModel]:
        models = (info.context or {}).get("op_models", OP_MODELS)
        if not isinstance(values, list):
            raise ValueError("ops must be a list")
        parsed = []
        for index, value in enumerate(values):
            data = value.model_dump() if isinstance(value, OpModel) else value
            name = data.get("op") if isinstance(data, dict) else None
            if name is None:
                raise ValueError(f'op {index} has no "op" field naming one of the ops in the op reference')
            if name not in models:
                raise ValueError(f"op {index} names {name!r}, which isn't in the op reference")
            parsed.append(models[name].model_validate(data))
        return parsed


CHANGESET = TypeAdapter(ChangesetIn)


def schema_for(op_names: list[str], registry: dict | None = None) -> dict[str, Any]:
    """The JSON schema of a changeset limited to these ops, so a task is asked for exactly what it may return."""
    models = [(registry or OP_MODELS)[n] for n in op_names]
    return {
        "type": "object",
        "required": ["summary", "ops"],
        "properties": {
            "summary": {"type": "string"},
            "topic": {"type": "string"},
            "ops": {"type": "array", "items": {"anyOf": [m.model_json_schema() for m in models]}},
            "applied": {"type": "array", "items": {"type": "string"}},
            "by_kind": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["op", "entry"],
                    "properties": {"op": {"type": "integer"}, "entry": {"type": "string"}},
                },
            },
            "missing": {"type": "array", "items": {"type": "string"}},
            "omitted": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["op", "reason"],
                    "properties": {"op": {"type": "string"}, "reason": {"type": "string"}},
                },
            },
        },
    }


def _field_line(name: str, info: Any, depth: int = 0) -> str:
    """A field as the reference lists it: its key, `?` when it may be left out, and its shape when its name alone
    doesn't give it (the keys of a nested object, the values a choice allows, the kind of id a reference holds)."""
    ref = next((m for m in info.metadata if isinstance(m, RefTo)), None)
    shape = f"{ref.kind} id" if ref is not None else _shape(info.annotation, depth)
    return f"{name}{'' if info.is_required() else '?'}" + (f": {shape}" if shape else "")


#: What an item of a list of plain values is called in the reference.
_PLAIN: dict[Any, str] = {str: "text", int: "number", float: "number", bool: "true or false", date: "date"}


def _shape(annotation: Any, depth: int = 0) -> str | None:
    """The shape of a value for the reference, or None when the field's name says enough (text, numbers, dates)."""
    origin = get_origin(annotation)
    if origin is Annotated:
        base, *marks = get_args(annotation)
        ref = next((m for m in marks if isinstance(m, RefTo)), None)
        return f"{ref.kind} id" if ref is not None else _shape(base, depth)
    if origin in (Union, types.UnionType):
        options = [a for a in get_args(annotation) if a is not type(None)]
        return _shape(options[0], depth) if len(options) == 1 else None
    if origin is Literal:
        return " | ".join(json.dumps(value) for value in get_args(annotation))
    if origin in (list, tuple, set, frozenset):
        inner = get_args(annotation)[0] if get_args(annotation) else Any
        return f"[{_shape(inner, depth) or _PLAIN.get(inner, 'value')}]"
    if origin is dict or annotation is dict:
        return "{field: value}"
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        if depth >= 2:
            return "{...}"
        keys = [_field_line(info.alias or key, info, depth + 1) for key, info in annotation.model_fields.items()]
        return "{" + ", ".join(keys) + "}"
    return None


def reach_choices(plugins: Any = None) -> dict[str, list[str]]:
    """The values a reach (`applies_to`) may name: the kinds of work and the record types there are, the plugins' own
    included when `plugins` (the workspace's plugin host) is given. What the person said is a password or a code is not
    one: no lesson or rule is about it, and the assistant is never told of the kind."""
    from engine.records import REGISTRY
    from engine.secret_marks import KIND
    from engine.tasks import TASKS

    tasks = plugins.tasks if plugins is not None else TASKS
    records = plugins.records if plugins is not None else REGISTRY
    return {"task_kinds": sorted(tasks), "records": sorted(set(records) - {KIND})}


def reach_problem(scope: Any, choices: dict[str, list[str]], records: dict[str, Any] | None = None) -> str | None:
    """Why a reach names something that doesn't exist, or None: each task kind must be a kind of work there is, and
    each record target a record type there is, or `type.field` with a field of that type. A reach that named something
    else would apply nowhere, silently."""
    if scope is None:
        return None
    unknown = [t for t in scope.task_kinds if t not in choices["task_kinds"]]
    if unknown:
        return f"{', '.join(unknown)} isn't a kind of work; applies_to.task_kinds takes only these: " + ", ".join(
            choices["task_kinds"]
        )
    for target in scope.records:
        kind, _, field = target.partition(".")
        model = (records or {}).get(kind)
        if kind not in choices["records"]:
            return f"{kind} isn't a record type; applies_to.records takes only these: " + ", ".join(choices["records"])
        if field and model is not None and field not in getattr(model, "model_fields", {}):
            return f"{kind} has no field {field}"
    return None


def reference_for(
    op_names: list[str],
    registry: dict | None = None,
    invariants: dict | None = None,
    reach: dict[str, list[str]] | None = None,
) -> str:
    """A readable op reference for the prompt: each op, what it's for and its fields, with the one-line constraint of
    each invariant that applies to it under it. Constraints that apply to every op follow the list once. It opens with
    the shape every op takes, since the reference is all a model sees of it and no prompt may be relied on to say so.
    When an op has a reach (`applies_to`), the values it may name follow the list: `reach` (from `reach_choices`), else
    the core's own."""
    from engine import invariants as shipped

    known = invariants if invariants is not None else shipped.load()
    lines = []
    if op_names:
        lines.append(
            'Each op is one JSON object: an "op" field naming it, beside its fields, for example '
            f'{{"op": "{op_names[0]}", ...}}.'
        )
    for name in op_names:
        model = (registry or OP_MODELS)[name]
        fields = []
        for key, info in model.model_fields.items():
            if key in ("op", "group") or info.json_schema_extra == _APP_WRITES:
                continue
            fields.append(_field_line(info.alias or key, info))
        doc = (model.__doc__ or "").strip()
        lines.append(f'- "{name}": {doc} Fields: {", ".join(fields)}.')
        lines += [f"  Always checked: {line}" for line in shipped.lines_for(name, known)]
    models = [(registry or OP_MODELS)[name] for name in op_names]
    if any("applies_to" in m.model_fields for m in models):
        values = reach or reach_choices()
        lines.append(
            "In applies_to, task_kinds are only: "
            + ", ".join(values["task_kinds"])
            + "; records are only: "
            + ", ".join(values["records"])
            + "."
        )
    if op_names:
        lines += [f"Every op is checked: {line}" for line in shipped.lines_for_every_op(known)]
    return "\n".join(lines)
