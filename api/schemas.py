"""Response and request models for the API. The web client's types are generated from these through OpenAPI, so a
changed field here fails the web build instead of breaking the UI at run time.

Models carry data, not wording: the UI words everything through its wording sheet.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from api.screen_text import ScreenText
from engine.config.schema import CalendarColor
from engine.conversation_scope import INSTRUCTION_CHARS
from engine.ops import ActRecipientIn
from engine.records import KnowledgeEvidence, Scope

# ---- requests --------------------------------------------------------------------------------------------------------


class HandIn(BaseModel):
    note: str = ""
    pasted: str = ""
    data_level: Literal["open", "internal", "restricted"] | None = Field(
        None, description="How sensitive it is, when the person says it is more than the usual."
    )
    project: str | None = Field(None, description="The project it is about, when the person says.")


class HandInFile(BaseModel):
    """A file of the Hand in sheet: its bytes follow the sheet's line in the request body."""

    name: str
    media_type: str = ""
    size: int = Field(ge=0, description="How many bytes it is.")


class HandInSheet(BaseModel):
    """All that one press of Hand in sends: the first line of the request body, before the files' bytes."""

    note: str = Field("", description="The person's own words: only what they typed.")
    pasted: str = Field("", description="What they brought in: outside content.")
    files: list[HandInFile] = Field(default_factory=list)
    mine: bool = Field(False, description="The person said they wrote what they handed in.")
    brought: bool = Field(
        False, description="The note, or part of it, was pasted: it goes in as theirs, and a far-reaching step asks."
    )
    data_level: Literal["open", "internal", "restricted"] | None = None
    project: str | None = None
    key: str | None = Field(
        None, max_length=100, description="The sheet's own mark, so a second press is no second one."
    )


class SendBack(BaseModel):
    note: str
    undo_first: bool = Field(True, description="Undo what the assistant did before it tries again (the default).")
    ops: list[int] | None = Field(
        None,
        description="Indices of the items the note is about; only they are undone. All of the change when left out.",
    )
    brought: bool | None = Field(
        None,
        description="Some of the note's words were pasted, not typed: a step from it that reaches further than the "
        "work waits for a yes.",
    )


class UndoChoice(BaseModel):
    ops: list[int] | None = Field(None, description="Indices of the items to undo; all of them when left out.")


class PersonChoice(BaseModel):
    person: str | None = None
    organization: str | None = Field(
        None, description='For a step held on "is this the same organization?": the id of the one it is.'
    )
    side: str | None = Field(
        None, description="For a suggested project that could be on more than one side: the id of the side it goes on."
    )
    text: str | None = Field(
        None,
        min_length=1,
        max_length=500,
        description="For a rule the person is asked about beside what they typed (`typed_rule`): the rule as they want "
        "it saved. Left out, it is saved as shown.",
    )


class EndingAnswer(BaseModel):
    """The answer to "Done by <owner>, or no longer needed?": `done` closes the action and credits its owners,
    `called_off` drops it and credits nobody, with the words it quoted as the reason."""

    ending: Literal["done", "called_off"]


class EndingsAnswer(BaseModel):
    """The one answer to the endings a message asks for (the `endings` line): the steps of the change that `close`, and
    those the person leaves open (`keep`). Every step named is one the line lists; one named in neither still waits."""

    close: list[int] = Field(default_factory=list)
    keep: list[int] = Field(default_factory=list)


class EndingLeft(BaseModel):
    """A to-do the answer didn't reach: its step, its words and why it was left as it was."""

    index: int
    item: str
    reason: str


class EndingsDone(BaseModel):
    """What the answer did: the steps `closed`, those `kept` open (each can be taken back by itself), and those
    `left` as they were."""

    closed: list[int]
    kept: list[int]
    left: list[EndingLeft]


class ProjectEndingItem(BaseModel):
    """One item a waiting project ending would drop: the held op's `index` and the item's own words. `other` is a
    change an add-on made for the ending (its own record dropped, say), listed beside the core's items and kept the
    same way."""

    index: int
    kind: Literal["action", "question", "other"]
    id: str
    text: str


class LeftOpenItem(BaseModel):
    """A record of an add-on's own kind that refers to the project. The app can't tell whether the add-on counts it
    open, so it is listed as left open for the add-on to close; it is never called resolved."""

    kind: str
    kind_label: str = Field(description="What one record of the kind is called, in words.")
    id: str
    title: str


class DropNotesView(BaseModel):
    """The people told about work that is dropped, as shown. `to` gets a note, drafted to wait for the person's yes;
    `no_address` has no address on file, so no note can be drafted and the person tells them themselves. The same rule
    fills it before the drop and after it."""

    to: list[str]
    no_address: list[str]

    @classmethod
    def of(cls, found: Any) -> DropNotesView | None:
        return cls(to=found.to, no_address=found.no_address) if found is not None else None


class ProjectEndingView(BaseModel):
    """A project ending that waits for the person (design 6.7): the open `items` it would drop, each of which the person
    can keep, and what add-ons' records `left_open` on the project whichever way it goes."""

    project: str
    project_name: str
    index: int = Field(description="The held op that ends the project.")
    items: list[ProjectEndingItem]
    left_open: list[LeftOpenItem]
    comes_with: list[HeldAsk] = Field(
        default_factory=list,
        description="What else the same input says of where the project stands, which comes in when it ends.",
    )
    drop_notes: DropNotesView | None = Field(
        None,
        description="Who gets one note, waiting for the person's yes, about the items they were told about that are "
        "dropped, and who has no address on file. None when nobody was told about any of them.",
    )


class ProjectEndingDone(BaseModel):
    """POST /api/changesets/{id}/ops/{index}/project-ending, and POST /api/sides/{project}/remove: `changeset` is the
    ending (or the removal that ended the side's projects). When it was confirmed and
    dropped items that reached people, `drafts` are the changes that drafted one note to each person it could (`notes`),
    `acts` the notes, each waiting in Waiting to go out for the person's yes; Undo takes the drafts and the ending back
    together. All are empty when the project was kept or nobody had been told."""

    changeset: str
    drafts: list[str]
    acts: list[str]
    notes: DropNotesView | None = Field(
        None, description="Who a note was drafted to and who has no address on file; none when nobody had been told."
    )
    companions: list[str] = Field(
        default_factory=list,
        description="Further changes the removal made (the side's organization going with it): Undo takes these back "
        "first, then `changeset`.",
    )


class ProjectEndingChoice(BaseModel):
    """What the person does with a waiting project ending: `end` true ends the project and drops every item except the
    ones in `keep` (held op indexes, which stay open); false keeps the project and every item as they are."""

    end: bool = True
    keep: list[int] = Field(default_factory=list)


class HeldItem(BaseModel):
    """One question or action a copied message held, with the version it had then."""

    id: str
    version: int


class HeldItems(BaseModel):
    """What a follow-up message held when the person copied it, so Mark sent marks that and nothing that came after."""

    questions: list[HeldItem] = []
    actions: list[HeldItem] = []
    message: str | None = Field(
        None,
        description="The message as it was drafted when it was copied, to tell the person's edits from later ones.",
    )
    as_copied: bool = Field(
        False,
        description="The person's answer for items that changed after the copy: they went out as copied, so mark them.",
    )
    copied_text: str | None = Field(
        None,
        description="The exact words the person copied. Marking sent is refused when the words said to have gone out "
        "differ materially from these (line endings, trailing spaces and runs of spaces aside).",
    )
    copy_basis: str | None = Field(
        None,
        description="The `copy_basis` the section showed when it was copied (the recipient, how to reach them, the "
        "sides and the channel). Marking sent is refused when what the server computes now is different.",
    )


class SectionScope(BaseModel):
    """Which of a person's sections a request is for: the one for a side (none: the one for rows on no side)."""

    side: str | None = Field(None, description="The section's `side`.")


class SentText(BaseModel):
    text: str | None = Field(None, description="The message as the PM sent it, to notice edits.")
    held: HeldItems | None = Field(
        None,
        description="What the message held when it was copied. Only these are marked sent; left out, everything to "
        "send to the person now is.",
    )
    reconciled: bool = Field(
        False,
        description="The person says `text` is what they actually sent elsewhere, with no matching Copy: exactly that "
        "text is recorded, never the draft. Without it a request needs a matching Copy (`held.copied_text` and "
        "`held.copy_basis`).",
    )
    scope: SectionScope | None = Field(
        None,
        description="The section the message is for, when Follow-ups shows one per side: only that side's items are "
        "marked. Left out, the person's items across sides.",
    )


class Answer(BaseModel):
    text: str | None = Field(
        None,
        description="A written answer; with a person chosen, a note that goes with the choice (it is read).",
    )
    pasted: str = Field(
        "",
        description="What they brought into the box from somewhere else (pasted or dropped): read as outside content "
        "beside their own words.",
    )
    brought: bool = Field(
        False,
        description="Some of the words sent as their own were pasted, however few: a far-reaching step asks first.",
    )
    person: str | None = Field(None, description="The person chosen, for questions that ask who.")
    business: bool | None = Field(
        None, description="For a question asking who a name is: true when the name is a business, not a person."
    )
    leave: bool | None = Field(
        None,
        description="For a question asking who a name is: true to leave the name as it is written. Nobody is added, "
        "the work that waited goes on without them where it can, and the name isn't asked about again for the same "
        "item.",
    )


class Reply(BaseModel):
    text: str = Field(description="The reply as received, pasted by the PM.")


class ActionState(BaseModel):
    status: Literal["open", "done"]
    note: str = Field(
        "", description="Anything the person wrote with the change, in their own words; the assistant reads it."
    )
    pasted: str = Field(
        "",
        description="What they brought into the box from somewhere else (pasted or dropped): read as outside content "
        "beside their own words.",
    )
    brought: bool = Field(
        False,
        description="Some of the words sent as their own were pasted, however few: a far-reaching step asks first.",
    )


class NoteIn(BaseModel):
    note: str = Field(
        "",
        description="Anything the person wrote with the change; the assistant reads it. On a button that relays "
        "another person it is what they report about that person.",
    )
    pasted: str = Field(
        "",
        description="What they brought into the box from somewhere else (pasted or dropped): read as outside content "
        "beside their own words.",
    )
    brought: bool = Field(
        False,
        description="Some of the words sent as their own were pasted, however few: a far-reaching step asks first.",
    )


class OwnerPick(BaseModel):
    person: str | None = None
    note: str = Field(
        "", description="Anything the person wrote with the choice, in their own words; the assistant reads it."
    )
    pasted: str = Field(
        "",
        description="What they brought into the box from somewhere else (pasted or dropped): read as outside content "
        "beside their own words.",
    )
    brought: bool = Field(
        False,
        description="Some of the words sent as their own were pasted, however few: a far-reaching step asks first.",
    )


class NudgeSent(BaseModel):
    """A follow-up message the PM sent: what it listed (from `FollowupSection.nudge`) and its text as sent, to notice
    edits."""

    text: str | None = Field(None, description="The message as the PM sent it, to notice edits.")
    question_ids: list[str] = []
    action_ids: list[str] = []
    held: HeldItems | None = Field(
        None,
        description="What the follow-up listed when it was copied, each item with its version, with `copied_text` and "
        "`copy_basis` as for a first message. An item that changed since is not what went out.",
    )
    reconciled: bool = Field(
        False,
        description="The person says `text` is what they actually sent elsewhere, with no matching Copy: exactly that "
        "text is recorded. Without it a request needs a matching Copy (`held`).",
    )
    scope: SectionScope | None = Field(
        None, description="The section the follow-up is for, when Follow-ups shows one per side."
    )


class NudgeUnsent(BaseModel):
    """What undoes a follow-up marked as sent: the response that recorded it, sent back."""

    question_ids: list[str] = []
    action_ids: list[str] = []
    on: str = Field(description="The day the chases were recorded.")
    previous_told: dict[str, str | None] = Field(
        default_factory=dict, description="The day each action's person was told before the chase, by action id."
    )
    signal_at: str | None = Field(None, description="When the edit of the message was recorded, if it was edited.")


class Unfollow(BaseModel):
    on: str = Field(description="The day the chase was recorded, from the response that recorded it.")
    previous_told: str | None = Field(None, description="The day they were told before the chase, if any.")


class HoldIn(BaseModel):
    waiting_for: str = Field(
        "",
        description="What the action waits for, in plain words. Left out when `on` names the blocker: the words are "
        "then its name.",
    )
    on: str | None = Field(
        None,
        description="The id of a person, an action or a question the action is blocked on. A hold with only words is "
        "on hold; one that names a blocker is blocked.",
    )
    until: date | None = Field(
        None, description="The day it comes back on its own, after today; left out for a hold with no day."
    )


class HoldState(BaseModel):
    waiting_for: str = Field(description="What the action waits for.")
    since: str = Field(description="The day it was put on hold (a date).")
    on: str | None = Field(None, description="What it is blocked on, when the hold names its blocker.")
    until: str | None = Field(
        None, description="When it ends on its own: the start of its day in the person's time zone, as a moment."
    )
    entry: str | None = Field(
        None, description="The called-off calendar entry that made it: it ends when the entry has a new date."
    )
    source: str | None = Field(
        None, description="The input its words were read from, when they came from outside and not from the person."
    )


class HeldForIn(BaseModel):
    """What a question is held for: exactly one of a calendar entry, a series or a day."""

    model_config = ConfigDict(extra="forbid")

    event: str | None = Field(None, description="The id of the calendar entry to wait for.")
    series: str | None = Field(None, description="The id of the series to wait for: its next instance.")
    on: date | None = Field(None, description="The day to send it.")
    since: date | None = Field(None, description="The day it was held, when putting a hold back as it was.")
    words: str | None = Field(None, description="The person's words that held it, when putting a hold back as it was.")


class HeldForState(BaseModel):
    event: str | None = None
    series: str | None = None
    on: date | None = None
    since: date | None = None
    words: str | None = Field(None, description="What the person typed to put it off, when their own words did.")


class HeldIn(BaseModel):
    held_for: HeldForIn | None = Field(
        None, description="What to hold the question for; none sends it now (it leaves Later)."
    )


class QuestionHold(BaseModel):
    id: str = Field(description="The id of the question.")
    held_for: HeldForState | None = Field(None, description="What it is held for; none: it is not held.")


class HeldMessageIn(BaseModel):
    held_for: HeldForIn = Field(
        description="What to hold the person's whole message for: a meeting, a series or a day."
    )
    scope: SectionScope | None = Field(
        None,
        description="The section the message is for, when Follow-ups shows one per side: only that side's questions "
        "are held. Left out, the person's questions across sides.",
    )


class HeldMessageRestore(BaseModel):
    holds: list[QuestionHold] = Field(description="What each question was held for before the hold being undone.")


class HoldRestore(BaseModel):
    hold: HoldState | None = Field(
        None, description="What the action's hold was before the change that is being undone; none for off hold."
    )


class QuestionRewordIn(BaseModel):
    read_version: int = Field(ge=1, description="The version of the question that was read; the change waits on it.")
    title: str | None = Field(None, min_length=1, description="The new title; left out, it stays as it is.")
    text: str | None = Field(None, description="The new text, in the person's own words; left out, it stays as it is.")


class QuestionRerouteIn(BaseModel):
    to: str = Field(min_length=1, description="The person to ask instead, by id or name.")


class QuestionDropIn(BaseModel):
    reason: str = Field(min_length=1, max_length=500, description="Why the question isn't needed, in plain words.")


class ActionDropIn(BaseModel):
    reason: str = Field(min_length=1, max_length=500, description="Why the action isn't needed, in plain words.")


class NotMineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(
        None,
        max_length=500,
        description="The person's own words for why it isn't theirs to track; left out, the words 'Not mine to track'.",
    )


class NotMineDone(BaseModel):
    """POST /api/not-mine/{kind}/{id}: the item and the source's other open items dropped in one change, the source
    set to understand. `read_back` says it in words ('Dropped this and 3 more from <source>'); one Undo is
    POST /api/not-mine/undo with `changeset`, `source` and `stance`."""

    changeset: str
    source: str = Field(description="The source's id.")
    source_label: str = Field(description="What the source is called on screen.")
    others: int = Field(description="How many other open items were dropped with the one asked about.")
    stance: Literal["follow", "understand"] = Field(description="The source's stance before; send it back to Undo.")
    read_back: str


class NotMineUndoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    changeset: str
    source: str
    stance: Literal["follow", "understand"]


class NotMineUndone(BaseModel):
    restored: int = Field(description="How many drops were taken back.")


class AnsweredAnotherWayIn(BaseModel):
    note: str | None = Field(
        None,
        min_length=3,
        max_length=500,
        description="A few words on how it was answered (a call, a chat); kept as the evidence of the close. Left out, "
        "the reply owed closes with none.",
    )


class Copied(BaseModel):
    id: str = Field(description="The id of the copy kept: the drafted reply as the person copied it.")


class CopyAnswer(BaseModel):
    how: Literal["sent_another_way", "not_sent", "still_to_send"] = Field(
        description="The person's answer to whether a message they copied went out: sent_another_way settles it, "
        "not_sent puts its questions back as unsent and settles it, still_to_send asks again after the configured "
        "number of days."
    )


class CopySettled(BaseModel):
    """What an answer changed, and what `POST /api/copies/{id}/unsettle` takes to put it back (Undo)."""

    settled: Literal["sent_another_way", "not_sent"] | None = Field(
        None, description="What the copy said before the answer."
    )
    ask_again_at: datetime | None = Field(None, description="When it was to be asked about again, before the answer.")
    sent_at: dict[str, str | None] = Field(
        default_factory=dict, description="The questions a Not sent put back, each with when it had been sent."
    )
    told: dict[str, str] = Field(
        default_factory=dict, description="The actions a Not sent took the person's told day off, each with that day."
    )


class ActionReplyIn(BaseModel):
    text: str | None = Field(
        None,
        min_length=1,
        description="The person's own wording of the reply; left out, the drafted reply is approved as it is.",
    )


class ActionMergeIn(BaseModel):
    """Merge a near-duplicate into the action this is posted to: it stays open and the other is closed."""

    other: str = Field(min_length=1, description="The id of the open action it nearly repeats, which is closed.")
    read_version: int = Field(description="The version of the action kept, as the person saw it.")
    other_version: int = Field(description="The version of the action closed, as the person saw it.")


class FoldIn(BaseModel):
    into: str = Field(min_length=1, description="The id of the open action to add the one waiting for an owner to.")
    read_version: int = Field(description="The version of that action as the person saw it.")


class NewPersonIn(BaseModel):
    """The form that answers a "Who is this?" question with a new person."""

    full_name: str = Field(min_length=1, description="The person's full name.")
    first_name: str | None = Field(None, description="The name a greeting to them uses, when it isn't the first word.")
    org: str | None = Field(
        None, description="The organization's name or id; a name no record has makes a new organization."
    )
    role: str | None = Field(None, description="Their job or part in the work.")
    contact_kind: str | None = Field(
        None, description="What kind of contact detail the value is, from the offered kinds."
    )
    contact_value: str | None = Field(None, description="A way to reach them, of that kind.")
    distinct: bool | None = Field(None, description="Someone else than whoever on file has the same name.")
    sides: list[str] | None = Field(
        None, description="The ids of the sides the person knows them from; left out, it is asked later."
    )


class NewPersonPrefillView(BaseModel):
    """What the "Add a new person" form starts with, from the question and the input it came from."""

    full_name: str = Field(description="The name as the input wrote it.")
    first_name: str
    org: str = Field(description="The organization the input gives, by name; empty when it gives none.")
    role: str = Field(description="The role the input gives; empty when it gives none.")
    contact_kind: str = Field(description="The kind of the detail the input gives for them; empty when none.")
    contact_value: str = Field(description="The contact detail the input gives for them; empty when none.")
    contact_kinds: list[str] = Field(description="The kinds of contact detail to pick from.")


class NewPersonDone(BaseModel):
    """A new person was added and the work waiting on the name went ahead."""

    person: str = Field(description="The new person's id.")
    name: str = Field(description="Their full name.")
    undo: list[str] = Field(description="The changes that add them, newest first, to undo after the answer.")
    changeset: str | None = Field(None, description="The change whose held items went ahead.")
    released: list[int] = Field(description="The positions of the held items that went ahead.")
    filled: list[int] = Field(description="The positions of the to-dos already made that they were put on.")
    placed: str | None = Field(
        None, description="The change that put them on their sides and filed what waited, to undo before the answer."
    )
    filed: int = Field(0, description="How many items that waited to know their side were filed by it.")


class PartOfIn(BaseModel):
    project: str = Field(min_length=1, description="The id of the project the held project is part of.")


class QuestionSentIn(BaseModel):
    on: date | None = Field(None, description="The day the person sent it themselves; today when left out.")


class ChangeIn(BaseModel):
    note: str = Field(
        "",
        description="What to change about it, in the person's own words; the assistant reads it. A change with no "
        "words here and nothing pasted is refused.",
    )
    pasted: str = Field(
        "",
        description="What they brought into the box from somewhere else (pasted or dropped): read as outside content "
        "beside their own words.",
    )
    brought: bool = Field(
        False,
        description="Some of the words sent as their own were pasted, however few: a far-reaching step asks first.",
    )

    @model_validator(mode="after")
    def _says_something(self) -> ChangeIn:
        if not self.note and not self.pasted:
            raise ValueError("A change needs words: what to change about it.")
        return self


class MissedIn(BaseModel):
    text: str = Field(
        "", description="What the assistant missed, in a plain sentence in the person's own words; it needs no source."
    )
    pasted: str = Field(
        "",
        description="What they brought into the box from somewhere else (pasted or dropped): read as outside content "
        "beside their own words.",
    )
    brought: bool = Field(
        False,
        description="Some of the words sent as their own were pasted, however few: a far-reaching step asks first.",
    )


class MissedSent(BaseModel):
    request: str = Field(description="The work queued for the assistant to add what was missed.")
    signal: str = Field(description="The id of the correction recorded for it.")


class ChangeRequested(BaseModel):
    ok: str = Field(description="The id of the item the change was asked for.")
    request: str | None = Field(None, description="The work queued for the assistant from the note.")
    signal: str | None = Field(
        None,
        description="The id of the correction recorded for it; none when the words only put the question off to a "
        "later day (it is held, nothing is corrected).",
    )
    held_until: date | None = Field(
        None,
        description="The day a question comes back on, when the words only put it off (it stays open and nothing is "
        "handed in).",
    )
    held_before: HeldForState | None = Field(
        None, description="What it was held for before that, for undoing it (none: it was not held)."
    )


# ---- responses -------------------------------------------------------------------------------------------------------


class Ok(BaseModel):
    ok: str


class UpdateLook(BaseModel):
    """The version running, and how the last look for a newer one ended; no `at` when none was made yet."""

    running: str
    at: str | None = Field(None, description="When the look was made, an ISO time.")
    state: Literal["found", "newest", "no_installer", "unsigned", "no_feed", "failed"] | None = Field(
        None,
        description="found (`version` is on offer), newest (nothing newer), no_installer (`version` is out with no "
        "installer for this computer), unsigned (`version` is listed, but no trusted key signed its files), no_feed "
        "(this copy names nowhere to look) or failed, with `reason`.",
    )
    version: str | None = None
    reason: Literal["offline", "certificate", "other"] | None = None


class WhatsNewPicture(BaseModel):
    """A picture of a highlight: its address beside the app's own pages, and what it shows, in words."""

    file: str
    shows: str


class WhatsNewHighlight(BaseModel):
    """One thing a version brought, in plain words."""

    title: str
    words: str
    picture: WhatsNewPicture | None = None


class WhatsNewRelease(BaseModel):
    """A version's highlights, as its release notes give them."""

    version: str
    date: str | None = Field(None, description="The day it came out; none while it isn't out.")
    highlights: list[WhatsNewHighlight]


class WhatsNewView(BaseModel):
    """What's new: the versions the person hasn't seen the highlights of (`show`, newest first; empty once seen), and
    every version that has some, for Help."""

    show: list[WhatsNewRelease]
    all: list[WhatsNewRelease]
    page: str | None = Field(None, description="The web page of the running version's release, when it is known.")


class PersonRemoval(BaseModel):
    """Whether a person was removed (and can be brought back) or isn't a record at all, and when and under what name."""

    state: Literal["removed", "none"]
    name: str | None = None
    removed_at: str | None = None


class FeedbackProblem(BaseModel):
    """One recent failure as Send feedback offers it, already masked (design 7, Help). Never the packet, the request,
    any record's text, a file's name or a name of a person or project."""

    at: datetime = Field(description="When it happened, on the person's own clock.")
    doing: Literal["task", "account_check", "source_read", "app"] = Field(
        description="What was being done: an AI task, checking an account, reading a source, or the app itself."
    )
    what: str | None = Field(
        None,
        description="The task kind, the part of the account check, the kind of source, or where in the app.",
    )
    service: str | None = Field(None, description="The account's kind of service, else its adapter.")
    adapter: str | None = Field(None, description="The adapter that talks to the account.")
    program_version: str | None = Field(None, description="For a command-line agent: the program's own version line.")
    params: dict[str, str] = Field(
        default_factory=dict,
        description="The request's settings (tier, model, temperature, output limit, effort) and the account's "
        "request settings, by name.",
    )
    status: int | None = Field(None, description="The status code the service answered with, if it did.")
    error_kind: str | None = Field(None, description="How it failed: the error kind, or the app error's type.")
    text: str = Field(
        "",
        description="Words the app writes itself (the checks that sent a stopped request back), masked and cut short; "
        "never the service's own words.",
    )
    count: int = Field(1, description="How many times this same failure happened in the window.")
    first: datetime | None = Field(
        None, description="When the first of them happened, when it happened more than once."
    )


class CheckCount(BaseModel):
    """One check and how many answers it sent back."""

    name: str = Field(description="The check's own name, or `other` for one that has none.")
    count: int


class AnswersSentBack(BaseModel):
    """How one kind of work's requests went over the report's days: counts and the names of checks only."""

    what: str = Field(description="The task kind.")
    read: int = Field(description="How many requests were read.")
    sent_back_once: int = Field(description="How many of them had one answer sent back.")
    sent_back_more: int = Field(description="How many of them had more than one answer sent back.")
    stronger: int = Field(description="How many of them went on to the stronger model.")
    checks: list[CheckCount] = Field(
        default_factory=list, description="The checks that sent answers back, the most frequent first."
    )


class FeedbackProblems(BaseModel):
    """GET /api/feedback/problems: the last failures Send feedback may add, newest first, and how often answers were
    sent back in the same days."""

    problems: list[FeedbackProblem]
    days: int = Field(0, description="How many days back both look (`ui.feedback_problem_days`).")
    answers: list[AnswersSentBack] = Field(
        default_factory=list, description="For each kind of work with a request in those days, the busiest first."
    )


class ReportFacts(BaseModel):
    """GET /api/report/facts: what goes to the makers besides the person's words and the problem lines. `kind` says what
    is being written; the details, the answer and the slow screens are read for a problem only, and empty otherwise."""

    enabled: bool = Field(description="A report address is set, so the makers' form is offered.")
    version: str = Field(
        description="The app's version with its build number and commit (or that it has none), as the report states it."
    )
    system: str = Field(
        description="The operating system with its real version and the processor type, as the report states it."
    )
    words_max: int = Field(
        5000, description="The most characters the person's words may have: the makers' form refuses more."
    )
    reply_to: str = Field("", description="The person's own address when their record holds one, else empty.")
    details: str = Field(
        "",
        description="The technical details exactly as a report would carry them: the app's recent log lines, scrubbed "
        "and trimmed to the form's limit; empty when there are none.",
    )
    answer: str = Field(
        "",
        description="The assistant's last answer of the newest request that stopped for the person within the report's "
        "window, as a report would carry it if the person chooses to include it (a heading line, then the answer as "
        "kept); empty when no stopped request holds one, in which case the choice is not offered. It holds the "
        "person's own material and is never sent unless the person turns the choice on.",
    )
    removed_lines: int = Field(
        0,
        ge=0,
        description="How many lines of the details are shown as removed because they may hold the person's material "
        "(the assistant's or a service's words); they stay on this computer and the rest is sent as shown.",
    )
    slow_screens: list[SlowIncident] = Field(
        default_factory=list,
        description="The slow main screens not yet sent with a report, one copy of each: the person may include them. "
        "An incident sent is remembered and never listed again.",
    )


class AlphaNumbers(BaseModel):
    """GET /api/alpha-measures: the five numbers of the workspace's first week, worked out from the records on this
    computer. Nothing here names a person or holds record text, and nothing is sent."""

    since: date | None = Field(None, description="The first day counted, on the person's clock; none with nothing yet.")
    until: date | None = Field(None, description="The last day counted: today, or the seventh day.")
    days_so_far: int = Field(description="How many days are counted, at most seven.")
    complete: bool = Field(description="A whole week has passed, so the numbers are the first week's.")
    days_used: int = Field(description="Days in the period on which the person did something of their own.")
    cost_per_day: float = Field(description="What the assistant's work cost per day, in US dollars; 0 with no AI use.")
    corrections_per_day: float = Field(description="The person's corrections of the assistant's work per day.")
    sent_as_written: int = Field(description="Drafts the assistant made that the person said yes to unchanged.")
    sent_edited: int = Field(description="Drafts the assistant made that the person changed before saying yes.")
    first_result_minutes: int | None = Field(
        None, description="Minutes from the first record to the first AI result the person could see; none until then."
    )


class ReportSend(BaseModel):
    """POST /api/report/send: a problem report, an idea or a comment, or the alpha's numbers, exactly as the person was
    shown it."""

    kind: Literal["problem", "comment", "numbers"] = Field(
        "problem",
        description="What it is, as the makers' form names it. Only a problem carries anything besides the words, the "
        "address, the version and the system: for the others the problem lines, details, answer and slow screens are "
        "left out, whatever was posted.",
    )
    words: str = Field(min_length=1, max_length=5000, description="What the person wrote, or the numbers as shown.")
    reply_to: str = Field("", max_length=200, description="Where the makers may answer; empty for nowhere.")
    problems: str = Field("", max_length=20000, description="The masked problem lines shown, or empty.")
    details: str = Field("", max_length=40000, description="The technical details as shown, or empty.")
    include_details: bool = Field(
        True, description="Whether the person left the technical details in; when false none are sent."
    )
    include_answer: bool = Field(
        False,
        description="Whether the person turned on including the assistant's last answer; off unless they did, and "
        "when false none of it is sent.",
    )
    slow: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="The fingerprints of the slow-screen incidents the person left in (`ReportFacts.slow_screens`); "
        "the app words each itself, once, and remembers it as sent when the report goes.",
    )
    answer_block: str = Field(
        "",
        max_length=20000,
        description="The answer block as previewed (`ReportFacts.answer`); sent exactly as given, and only when "
        "`include_answer` is true.",
    )


class ReportCopyIn(ReportSend):
    """POST /api/report/copy: the same report, for the person to send by hand; it may be longer than the makers' form
    takes."""

    words: str = Field(min_length=1, max_length=40000, description="What the person wrote, or the numbers as shown.")


class ReportParts(BaseModel):
    """What leaves of a report, part by part, whether it is sent or copied: with a gap for each password or code the app
    knows, and each line that may hold the person's material said as removed."""

    words: str
    reply_to: str = Field(description="Where the makers may answer; empty for nowhere, and for one that held a value.")
    version: str
    system: str
    problems: str = Field("", description="The problem lines, then the slow screens the person left in.")
    details: str = Field("", description="The technical details, then the assistant's last answer when it goes along.")
    removed_lines: int = Field(0, ge=0, description="As in `ReportSent`.")
    left_out: bool = Field(False, description="As in `ReportSent`.")


class ReportSent(BaseModel):
    """The answer to a send: whether the report arrived, and if not, why, as a kind the screen puts in words."""

    ok: bool
    why: Literal["offline", "busy", "refused", "unavailable", "certificate"] | None = None
    removed_lines: int = Field(
        0,
        ge=0,
        description="How many lines of the problem lines and details were left out before sending because they may "
        "hold the person's material; the rest was sent.",
    )
    left_out: bool = Field(
        False,
        description="Whether a password or a code the app knows stood in what the person was shown and was left out "
        "before sending.",
    )


class SlowIncident(BaseModel):
    """A main screen that has been slow to open three times in a row, as Report a problem offers it (design 6.13).
    Counts and times only; nothing in it names a person, project or file."""

    fingerprint: str = Field(
        description="The incident's identity: the screen and the day it began. Sent back to name it."
    )
    screen: Literal["today", "todos", "people", "changes"] = Field(description="Which main screen was slow.")
    name: str = Field(description="The screen's name, as the person reads it.")
    seconds: float = Field(description="How many seconds the screen's latest load took.")
    title: str
    text: str = Field(description="The words the report carries for it, exactly as sent.")


class ScreenPlace(BaseModel):
    """One place in the app's own built screens: a file, a line and a column."""

    model_config = ConfigDict(extra="forbid")

    file: str = Field(description="The built file's name.", pattern=r"^[A-Za-z0-9_.-]{1,80}\.js$")
    line: int = Field(ge=1, le=10_000_000)
    column: int = Field(ge=1, le=100_000_000)


class ScreenErrorIn(BaseModel):
    """An error in the screens, for the app's log: its kind and where in the code it happened. Never its message, which
    can quote what is on the screen; anything else sent is refused."""

    model_config = ConfigDict(extra="forbid")

    way: Literal["part", "screen", "page", "promise"] = Field(
        description="How it reached the page: a part or a whole screen that couldn't be drawn, or an error or a failed "
        "promise nothing caught."
    )
    kind: Literal[
        "Error", "TypeError", "RangeError", "ReferenceError", "SyntaxError", "URIError", "DOMException", "other"
    ] = Field(description="The kind of error, one of the language's own; anything else is `other`.")
    code: int | None = Field(None, ge=0, le=9999, description="The number the drawing library gives its own errors.")
    places: list[ScreenPlace] = Field(description="Where it happened, innermost first.", max_length=6)


class Noted(BaseModel):
    ok: str
    request: str | None = Field(
        None, description="The work queued for the assistant from the note that came with the change, if there was one."
    )
    reads_again: bool = Field(
        False,
        description="For an answer: the message it is about is read again with it. Its Undo is "
        "`/questions/{id}/answer/undo`.",
    )
    questions_closed: int = Field(
        0, description="How many open or sent questions about a to-do closed with it, when the change ended one."
    )
    held_until: date | None = Field(
        None,
        description="The day a question comes back on, when the words only put it off (it stays open and nothing is "
        "handed in).",
    )
    held_before: HeldForState | None = Field(
        None, description="What it was held for before that, for undoing it (none: it was not held)."
    )


class FollowedUp(BaseModel):
    on: str = Field(description="The day the chase was recorded (a date).")
    previous_told: str | None = Field(None, description="The day they were told before it, for undoing the chase.")
    request: str | None = Field(
        None, description="The work queued for the assistant from the note that came with the chase, if there was one."
    )


class NudgeRecorded(BaseModel):
    questions: int
    actions: int
    question_ids: list[str]
    action_ids: list[str]
    on: str = Field(description="The day the chases were recorded (a date).")
    previous_told: dict[str, str | None] = Field(
        description="The day each action's person was told before, by action id."
    )
    signal_at: str | None = Field(None, description="When an edit of the message was recorded, if it was edited.")


class HeldChanged(BaseModel):
    ok: str
    previous: HeldForState | None = Field(
        None, description="What the question was held for before the change, for undoing it (none: it was not held)."
    )


class HeldMessageChanged(BaseModel):
    ok: str
    previous: list[QuestionHold] = Field(
        description="What each held question was held for before, for undoing it (none: it was not held)."
    )


class HoldChanged(BaseModel):
    ok: str
    previous: HoldState | None = Field(
        None, description="What the action's hold was before the change, for undoing it (none: it was not on hold)."
    )


class RequestChanged(BaseModel):
    ok: str
    version: int = Field(description="The request's version after the change, for undoing it.")


class PointedChoice(BaseModel):
    """One of several permitted files with the same name, to pick from: its id, and who it came from and when."""

    file: str
    source: str | None = None
    name: str
    sender: str | None = None
    received: str | None = None


class PointedRead(BaseModel):
    """A saved input read for the part the person pointed at (a link, or a file by name): opens in the reader."""

    source: str
    title: ScreenText
    name: ScreenText | None = None


class PointedUnread(BaseModel):
    """A reference the person made that wasn't read, as they wrote it. `reason`: unreadable (couldn't be read here: one
    reason for everything not saved or outside what the request may read), ambiguous (more than one file has the name;
    `choices` are the files to pick from) or limit (past the limit of `limit` parts)."""

    words: ScreenText
    reason: Literal["unreadable", "ambiguous", "limit"]
    limit: int | None = None
    choices: list[PointedChoice]


class PointedView(BaseModel):
    """The parts a hand-in's or an ask's own words pointed at: what was read, what wasn't, and where Paste it goes (the
    `side` of an ask, the `project` of a hand-in)."""

    read: list[PointedRead]
    unread: list[PointedUnread]
    side: str | None = None
    project: str | None = None


class Handed(BaseModel):
    request: str
    source: str | None
    pointed: PointedView | None = None


class HandedPart(BaseModel):
    """What became of one file of a submission: read, waiting to be turned into text (a picture, a voice note), or
    kept because nothing here can read it, with why."""

    kind: Literal["document", "picture", "voice"]
    name: ScreenText
    state: Literal["read", "waiting", "unread"]
    file: str | None
    reason: ScreenText | None


class HandedSheet(BaseModel):
    """What one press of Hand in became: one request about everything in it. No request when it held only files that
    nothing can read, which are kept."""

    request: str | None
    source: str | None
    files: list[HandedPart]
    pointed: PointedView | None = None


class HandInWaitingView(BaseModel):
    """Something the person handed in that waits its turn (with no AI account nothing reads it): its first words, when
    it was handed in, and the version Remove (POST /api/requests/{request}/dismiss) states."""

    request: str
    version: int
    words: str = Field(description="Its first words: the note, else what was pasted.")
    at: str = Field(description="When it was handed in (ISO 8601).")


class HandedFile(BaseModel):
    """What happened to a file handed in: read as an outside input, or kept in the person's files."""

    name: str
    status: Literal["read", "kept"]
    request: str | None
    source: str | None
    file: str | None
    reason: str | None
    pointed: PointedView | None = None


class HandedImage(BaseModel):
    """What happened to a picture handed in: queued for reading or kept when no listed account can read it."""

    status: Literal["queued", "kept"]
    request: str | None
    file: str
    reason: str | None


class Requeued(BaseModel):
    request: str


class BackupStatus(BaseModel):
    configured: bool
    last_success: str | None
    age_hours: float | None
    needs_attention: bool
    last_error: ScreenText | None
    encrypted: bool = Field(False, description="Whether every backup copy is encrypted (a key is set for it).")
    folder: str = Field(
        "",
        description="The folder off this computer the copies go to (its label, else its own name, never the whole "
        "path); empty "
        "while the only copies are kept on this computer. `configured` is true exactly when this is set.",
    )
    newest_hours: float | None = Field(
        None, description="How old the newest copy is, of either kind (kept here or in the folder); null when none yet."
    )
    newest_at: str | None = Field(
        None, description="When the newest copy of either kind was made, an ISO time; null when none yet."
    )
    problem: str | None = Field(
        None,
        description="What is wrong with the backup, one state for every screen: failed, overdue, never, smaller, "
        "settings (the newest copy holds settings that can't be used as they are) or folder_missing (the folder off "
        "this computer isn't there); null when all is well.",
    )
    key_pending: bool = Field(
        False,
        description="The key made for the backups at setup has not been said to be saved, so no copy is made off this "
        "computer yet. It outlasts a restart; the Backups step shows the key again or makes a new one.",
    )
    place_asked: bool = Field(
        False,
        description="The workspace was opened at a place other than the one it last ran at, so nothing is copied until "
        "the person says whether it was moved or copied.",
    )


class BackupTargetView(BaseModel):
    path: str
    label: str
    reachable: bool = Field(description="The folder is there now (a drive that isn't connected is not).")
    last_success: str | None
    last_error: ScreenText | None
    held_copies: int | None = Field(
        None, description="How many of this workspace's copies the place held at its last copy."
    )
    held_bytes: int | None = Field(None, description="How much space those copies take together, in bytes.")


class BackupCopyView(BaseModel):
    target: str = Field(description="What the place is called (its label, else its folder).")
    path: str = Field(description="The dated folder, which `thimbleby restore --backup` takes.")
    name: str
    made_at: str | None = Field(description="When it was made, from its name.")
    encrypted: bool
    local: bool = Field(False, description="Kept on this computer itself, not in a folder the person chose.")
    owner_unchecked: bool = Field(
        False,
        description="Made before copies named the workspace that made them, so it is only taken for this workspace's "
        "by its folder's name: it is listed, and never removed by a clean-up.",
    )


class PendingRestoreView(BaseModel):
    """A restore staged for the next start: the workspace goes back to how it was at `made_at` once the app restarts."""

    made_at: str | None = Field(description="The moment the workspace goes back to (a copy's date), when known.")
    kind: Literal["backup", "put_back"] = Field(
        description="backup: one of the copies; put_back: the files an earlier restore set aside."
    )
    records: int = Field(description="How many records the restored workspace holds.")
    note: str = Field(
        "",
        description="Said when the copy can't be checked for completeness (made before copies listed their files).",
    )


class RestoreCopyIn(BaseModel):
    """POST /api/backups/restore: stage one of the copies the Backups page lists. `key` is the key of an encrypted copy;
    it is used once, to open the copy, and never stored."""

    path: str = Field(description="The copy's dated folder, as GET /api/backups lists it.")
    key: str | None = Field(None, description="What an encrypted copy was sealed with.")


class RestoreStaged(BaseModel):
    """A restore is ready; it is swapped in at the next start, which the person chooses (POST /api/restart)."""

    pending: PendingRestoreView
    can_restart: bool = Field(description="The app can start itself again when the person asks.")


class BackupsView(BaseModel):
    """Where backups go and how they stand, for Settings > Backups: the places, the last one made, the newest copies
    found, whether backups run on their own, and a restore waiting for the next start. Restoring a copy is
    POST /api/backups/restore: it stages the copy and the app restarts when the person chooses (nothing is replaced
    until then, and what the workspace held is set aside, never deleted). `thimbleby restore --backup <dated folder>
    <new folder>` makes a new workspace instead; restoring to a moment in time (`--as-of`) isn't built."""

    state: BackupStatus
    message: ScreenText
    targets: list[BackupTargetView]
    copies: list[BackupCopyView]
    other_copies: list[BackupCopyView] = Field(
        default_factory=list,
        description="Dated copies in the chosen folders that another workspace made (this workspace on an earlier "
        "computer, say), newest first. They can be restored from; they are never counted or removed from here.",
    )
    schedule: bool = Field(
        description="Backups are made on their own now: the setting is on and there is a place to put them."
    )
    switch: bool = Field(description="The setting itself, which stays on while there is no folder.")
    local_path: str = Field(
        "", description="Where the copies kept on this computer are, in full, for the page's Details only."
    )
    local_last_success: str | None = Field(None, description="When the last copy kept on this computer was made.")
    local_last_error: ScreenText | None = Field(None, description="Why the last try at that copy didn't work.")
    local_held_copies: int | None = Field(None, description="How many copies this computer holds of its own.")
    local_held_bytes: int | None = Field(None, description="How much space those copies take together, in bytes.")
    pending: PendingRestoreView | None = Field(
        None, description="A restore waiting for the next start, if there is one."
    )
    restore_blocked: ScreenText | None = Field(
        None, description="Why a copy can't be restored from this screen right now, when something stops it."
    )


class RequestCounts(BaseModel):
    queued: int
    running: int
    review: int
    needs_you: int


class NetworkWait(BaseModel):
    """Work waiting for the network connection to come back."""

    count: int = Field(description="How many requests wait for the network.")
    since: str = Field(description="When the oldest of them first found no network, an ISO time.")


class AiState(BaseModel):
    """Whether the assistant can do its work: set up, tested, and answering."""

    state: Literal["ok", "untested", "failing", "not_set_up", "stand_in"]
    detail: ScreenText | None = Field(None, description="The provider's own reason when there is one, shortened.")


class SpendStatus(BaseModel):
    """What the assistant's work has cost in the person's today and this month, against the configured limits."""

    today_usd: float
    month_usd: float
    per_day_usd: float
    per_month_usd: float
    warn: bool = Field(description="Either total has reached the configured share of its limit.")
    warn_today: bool = Field(description="Today's total has reached that share of the daily limit.")
    warn_month: bool = Field(description="This month's total has reached that share of the monthly limit.")
    maybe_today_usd: float = Field(
        0.0,
        description="Of today's total, the estimates of calls that got no answer and may have been charged; 0 with "
        "none.",
    )
    maybe_month_usd: float = Field(
        0.0, description="Of this month's total, the estimates of calls that got no answer and may have been charged."
    )
    equivalent_today_usd: float = Field(
        0.0,
        description="What today's calls on flat-plan accounts would have cost on a pay-per-use key: an estimate, not "
        "part of `today_usd` and never counted toward a limit; 0 with none.",
    )
    equivalent_month_usd: float = Field(
        0.0, description="The same for this month: an estimate, not part of `month_usd`, never counted."
    )
    day_state: Literal["normal", "approaching", "reached", "exceeded"] = Field(
        "normal", description="Where today's total stands against the daily limit."
    )
    month_state: Literal["normal", "approaching", "reached", "exceeded"] = Field(
        "normal", description="Where this month's total stands against the monthly limit."
    )
    day_resets_at: str = Field("", description="When the daily budget starts over, on the person's clock.")
    month_resets_at: str = Field("", description="When the monthly budget starts over, on the person's clock.")


class ReadingHoldView(BaseModel):
    """A source whose reading is held: why (a hold's reason, or the kind of stop of a service) and until when."""

    source: str
    label: str
    why: str = Field(
        description="limit, pause, retry, restart, blocked, go, gave_up, or for a wait on the service throttled, "
        "outage or offline."
    )
    until: datetime | None = Field(None, description="When it carries on by itself; none when it waits for the person.")
    item: str | None = Field(
        None,
        description="What the person has to open: with `blocked` the id of the request, with `pause` the paused AI"
        " account, with `go` 'first_go' when the read waits for the workspace's first go (not the source's own go);"
        " none otherwise.",
    )


class SourceReadingView(BaseModel):
    """One source's reading phase, from the one acquisition snapshot (design 6.32)."""

    phase: Literal["saved", "queued", "discovering", "reading", "held", "partial", "complete", "off"]
    why: str | None = Field(None, description="While held: why (see ReadingHoldView).")
    until: datetime | None = Field(None, description="While held: until when.")
    item: str | None = Field(
        None,
        description="While held on `blocked`, `pause` or `go`: the request's id, the paused AI account, or 'first_go'"
        " when the read waits for the workspace's first go.",
    )
    taken: int = Field(0, description="Items a stopped read of older mail kept.")
    about: int | None = Field(None, description="About how many items the read will take in, when known.")
    last_read_at: datetime | None = Field(
        None, description="When the source was last read successfully; a failed check leaves it as it was."
    )
    check: Literal["ok", "never", "stale", "failed", "offline", "throttled", "older_copy", "quiet"] = Field(
        "ok", description="How the current check stands (read_state of the snapshot)."
    )
    window: Literal["none", "partial", "complete"] = Field(
        "none",
        description="The older mail's window: partial until its work finishes, whatever the current check says.",
    )
    window_finished_at: datetime | None = Field(None, description="When the older mail's read ended, once complete.")


class ReadingStandingView(BaseModel):
    """Every source's reading phase in one (design 6.32): the header, Today, setup and the account card all tell this
    from the one acquisition snapshot."""

    phase: Literal["none", "saved", "reading", "held", "partial", "complete"] = Field(
        description="held while any source is held (a queued sibling never hides it), else reading while any moves "
        "or waits its turn, partial when some coverage is not all in, saved when authorized and not read yet, "
        "complete."
    )
    held: list[ReadingHoldView] = Field(default_factory=list, description="The sources that are held.")
    queued: list[str] = Field(default_factory=list, description="Labels of sources waiting their turn.")
    partial: list[str] = Field(default_factory=list, description="Labels of sources whose coverage is partial.")
    behind: list[str] = Field(
        default_factory=list,
        description="Labels of sources that are not up to date for the day and not only being worked on, by the "
        "judgment the Morning brief names its gaps with.",
    )
    last_read_at: datetime | None = Field(None, description="The latest successful read across the sources.")


class AssistantAccountRuns(BaseModel):
    account: str = Field(description="The account's name in the settings.")
    count: int = Field(description="Calls made to it today that reached it.")
    failed: int = Field(description="Of those, the ones that didn't end in an answer that was used.")


class AssistantChain(BaseModel):
    tier: str
    accounts: list[str] = Field(description="The accounts the tier tries, in order, by their names in the settings.")


class AccountReadinessView(BaseModel):
    """Whether an AI account can be counted on now, from what is recorded and with no call (design 6.16): the one value
    the Settings row, the header and Today read."""

    account: str = Field(description="The account's name in the settings.")
    state: Literal["paused", "failing", "checked_since_failure", "needs_check", "ready", "unconfirmed", "untested"] = (
        Field(
            description="paused: a limit or no credit holds it; failing: its work failed after that kind of work last "
            "succeeded; checked_since_failure: a check passed since, and the failure stays until work succeeds; "
            "needs_check: its settings changed since its check; ready: work succeeded within a day, or a check of the "
            "settings as they are passed; unconfirmed: it last worked more than a day ago and has no valid check; "
            "untested: nothing recorded."
        )
    )
    checked: bool = Field(description="A connection check of the settings as they are now passed.")
    check_outdated: bool = Field(description="A saved check was made before the settings last changed.")
    last_success_at: datetime | None = Field(
        None, description="Its last successful work (a check is not work), on the person's own clock."
    )
    recent: bool = Field(description="That success was within a day.")
    failing_for: list[str] = Field(
        default_factory=list, description="The kinds of work (tiers) whose work failed after their own last success."
    )
    failure_kind: str | None = Field(None, description="How the newest of those failures failed.")
    failure_at: datetime | None = Field(None, description="When it failed, on the person's own clock.")
    network: bool = Field(description="The newest problem was the network, which is never laid on the account.")


class AssistantPaused(BaseModel):
    account: str
    until: datetime = Field(description="When its usage limit resets, on the person's own clock (their time zone).")
    subscription: bool | None = Field(
        None,
        description="A subscription account (a command-line agent, or one marked flat-rate): with no reset given, its "
        "plan's allowance is used up rather than its credit. Left out for a pay-per-use account.",
    )
    hold_cause: Literal["auth", "signed_out", "no_key", "unsupported", "too_long", "unsafe"] | None = Field(
        None,
        description="Why the account is held when it isn't a usage limit: it refused its key (auth), its sign-in ended "
        "(signed_out), its key wasn't found (no_key), the service no longer lets the program run with this kind of "
        "account (unsupported), its model holds less than one read takes (too_long), or its check hasn't shown its "
        "tools are off (unsafe). The work waiting on it goes on once a check of the account passes or the accounts "
        "change. Left out for a usage limit.",
    )


class TierAvailabilityView(BaseModel):
    """Whether one kind of work can be done now, apart from any account's own health (design 6.16)."""

    tier: str
    state: Literal["available", "through_backup", "unavailable"] = Field(
        description="available: the main account takes it; through_backup: a backup does, the main one being paused or "
        "failing; unavailable: no account in its chain can now."
    )
    account: str | None = Field(None, description="The account that would take the work now.")
    blocked: list[str] = Field(default_factory=list, description="The accounts in its chain that can't now, in order.")


class BackgroundLoopView(BaseModel):
    """One loop of the app's background work, its parts kept apart (design 6.13): alive, moving, how long its pass has
    run, and whether it is stalled. Deadlines on single operations (an AI step, a fetch) end those operations and are
    not shown here."""

    loop: Literal["requests", "jobs", "backups", "sync", "folders", "clock"] = Field(description="Which loop.")
    alive: bool = Field(description="Its thread is running; a stopped loop is started again by the watchdog.")
    doing: str | None = Field(None, description="What its current pass is doing, in words; none between passes.")
    step_seconds: float = Field(
        description="How long since the loop last moved on to a step: its progress. A step running past "
        "steward.background_stuck_after_minutes is a stall."
    )
    pass_seconds: float | None = Field(
        None,
        description="How long its current pass has run; none between passes. A long pass that keeps moving is fine.",
    )
    over_deadline: bool = Field(description="Its pass has run past steward.job_deadline_minutes. Noted, never a stall.")
    stalled: bool = Field(description="Alive, with its current step past the check-in limit: the one stuck state.")


class AssistantStatus(BaseModel):
    """Whether the assistant is alive, for the header's status line. Times are on the person's own clock."""

    last_run_at: datetime | None = Field(
        None, description="When the assistant last called an account; none before the first."
    )
    last_run_failed: bool = Field(description="That last call ended in an error and its account isn't paused.")
    runs_today: list[AssistantAccountRuns] = Field(description="Today's calls by account, in the person's day.")
    queued: int = Field(
        description="Requests waiting for the assistant now, not counting ones that wait for the person."
    )
    oldest_queued_since: datetime | None = Field(None, description="When the oldest of them was made.")
    chains: list[AssistantChain] = Field(description="For each tier with an account, the order its accounts are tried.")
    paused: list[AssistantPaused] = Field(description="Accounts waiting for a usage limit to reset.")
    readiness: list[AccountReadinessView] | None = Field(
        None, description="Each account's readiness, the same value the Settings row shows."
    )
    loop_restarted_at: datetime | None = Field(
        None,
        description="When background work that had stopped was started again, if that was within the last hour.",
    )
    loop_stuck_since: datetime | None = Field(
        None,
        description="When background work that stalled last moved on to a step; none while every loop is moving, "
        "however long its pass or the queue. The person chooses Restart now (POST /api/restart); the app never "
        "restarts itself.",
    )
    availability: list[TierAvailabilityView] | None = Field(
        None, description="For each kind of work, whether it can be done now and through which account."
    )
    background: list[BackgroundLoopView] | None = Field(
        None, description="Each background loop's state: alive, moving, its pass's duration, stalled."
    )
    working_on: (
        Literal["reading", "older", "sorting", "drafting", "answering", "learning", "updating", "working"] | None
    ) = Field(
        None,
        description="What the assistant is working on now, as one plain word for the oldest running work; none "
        "while nothing runs. The header says it in words and shows a moving mark; it comes with the status, which "
        "the live stream refreshes as work starts and ends.",
    )
    working_count: int = Field(0, description="How many pieces of that same work are running now.")
    older_waiting: int = Field(
        0, description="Messages of older mail waiting for the assistant's turn (from the acquisition snapshot)."
    )
    older_held: int = Field(0, description="Messages of older mail held, with their reason on the learning notice.")
    new_waiting: int = Field(
        0,
        description="Mail that arrived from now on, waiting for the assistant's turn, apart from older mail.",
    )
    reading: ReadingStandingView | None = Field(
        None,
        description="Where the reading of the person's sources stands, the same state Today, setup and the account "
        "card tell (a temporary hold with its time, partial coverage). A hold is not a request, so it is not in "
        "the counts above.",
    )


class HeldSide(BaseModel):
    """The lines held for one side's hours."""

    side: str | None = Field(None, description="The side's id; none for lines on no side.")
    name: str | None = Field(None, description="The side's name, rendered; none for lines on no side.")
    count: int
    until: datetime = Field(description="When the first of them arrives, on the person's own clock.")


class HeldWork(BaseModel):
    """What the assistant added on its own that waits for the person's working hours."""

    count: int = Field(description="How many lines are held; 0 when holding is off or nothing waits.")
    until: datetime | None = Field(
        None, description="When the first of them arrives, on the person's own clock; none when nothing is held."
    )
    sides: list[HeldSide] = Field(
        default_factory=list,
        description="The same lines by side, in the order of the sides, so each says what waits for its own hours.",
    )


class Status(BaseModel):
    backup: BackupStatus
    ai: AiState
    assistant: AssistantStatus
    spend: SpendStatus
    requests: RequestCounts
    network_wait: NetworkWait | None = Field(
        None,
        description="Set while any request waits for the network connection, which it does with no tries used up.",
    )
    version: int
    has_stages: bool = Field(
        False,
        description="Some kind of record moves through stages (an add-on's or the workspace's): the menu lists Stages.",
    )
    restart_needed: ScreenText | None = Field(
        None, description="Why new work waits until the cockpit restarts, if it does."
    )
    can_restart: bool = Field(
        False, description="The app can start itself again when the person asks (POST /api/restart)."
    )
    restart_for: list[str] = Field(
        default_factory=list,
        description='What waits for the restart: settings keys (their labels are in GET /api/settings), and "code" '
        "when the app itself was updated while running.",
    )


class Option(BaseModel):
    id: str
    name: str


class AskedWho(BaseModel):
    """A name in a to-do that the app is asking the person about: `name` as the note or message writes it, the open
    question (answered with POST /api/questions/{id}/answer), the people it could be, and whether it is who does the
    to-do (`owner`) or whom it is for (`to`)."""

    question: str
    name: str
    part: Literal["owner", "to"]
    options: list[Option]


class OwnerSuggestionView(BaseModel):
    """What the workspace's own records suggest for an action that has no owner. The person still picks."""

    person: str | None = Field(None, description="The id of the person a routing entry says does this kind of work.")
    person_name: str | None = Field(None, description="That person's full name.")
    entry: str | None = Field(None, description="The id of the routing entry that says so.")
    why: str | None = Field(None, description='The routing entry\'s own words, for "because you told me ...".')
    fold_into: str | None = Field(
        None, description="The id of the open action this one most nearly repeats, to fold it into."
    )
    fold_into_text: str | None = Field(None, description="That action's text.")
    fold_version: int | None = Field(
        None, description="That action's version as read, to send back when adding this action to it."
    )


class Ask(BaseModel):
    """A question to the PM that an item waits on: who a name is, or who owns an action."""

    id: str
    status: str
    about: Literal["held-op", "owner", "other"]
    name: str | None = Field(None, description="The name the assistant couldn't place, for who-is questions.")
    options: list[Option]
    suggestion: OwnerSuggestionView | None = Field(
        None, description="For owner questions: who the routing entries suggest and the nearest open action."
    )
    also_person: list[str] | None = Field(
        None,
        description="For an open who-is question: the title of each other message that saying who it is settles too.",
    )
    also_business: list[str] | None = Field(
        None,
        description="For an open who-is question: the title of each other message that saying it is a business settles "
        "too.",
    )


class RecordRef(BaseModel):
    kind: str
    id: str


class Evidence(BaseModel):
    quote: str


class OpMeta(BaseModel):
    owners: list[str] = []
    due: str | None = None
    project: str | None = None
    side_name: str | None = Field(
        None,
        description="The side it is filed on directly, when it is in a side and in no project of it; its project "
        "name is then empty.",
    )
    action_status: str | None = None
    to_send: bool | None = Field(
        None,
        description="For an action: its owner, other than the person, hasn't been told about it yet (design 6.10).",
    )
    to: str | None = None
    unsent: Literal["waits", "never"] | None = Field(
        None,
        description="For a question to someone other than the person that hasn't gone out: waits (written, in "
        "Follow-ups for the person to send) or never (dropped or taken back unsent). None once it was sent, and for "
        "any other op.",
    )
    field: str | None = None
    fields: list[str] | None = Field(None, description="For a step that edits a record: the fields it changed.")
    value: Any = None
    name: str | None = Field(None, description="The name of what the op proposes to add, such as a project.")
    role: str | None = Field(None, description="The part in a project that the op sets: run, design or watch.")
    stance: Literal["manage", "alongside", "report_to", "watch"] | None = Field(
        None, description="Who a person is to the user that the op sets (design 6.34)."
    )
    note: str | None = Field(
        None,
        description="A line the person should read beside the op: for a project added from a link nothing set up can "
        "open, that it was not read.",
    )
    said_by: str | None = Field(
        None,
        description="For a fact that is one person's word: their name, so the row reads 'Pat says …', not as settled.",
    )
    said_by_you: bool | None = Field(
        None, description="For a fact that is the person's own word: the row reads 'You said'."
    )
    as_of: str | None = Field(None, description="For a fact that names who said it: the day it was true as of.")
    before: Any = Field(
        None,
        description="What the field the op changed held before it, read from the ledger entry the op wrote (ids shown "
        "as names); none when the op wrote no field or the field held nothing.",
    )
    before_field: str | None = Field(
        None, description="The field `before` is the previous value of, when it is not the op's own `field`."
    )
    edited: list[str] = Field(
        default_factory=list,
        description="For the person's own edit of a record: the names of the fields it changed, which the screen "
        "says by their labels.",
    )
    after: Any = Field(
        None, description="What that field holds after the op, written beside `before` (ids shown as names)."
    )


class ReadBackTarget(BaseModel):
    kind: str
    kind_label: str = Field(description="What one record of the kind is called, in words.")
    field: str | None = None


class ReadBackNamed(BaseModel):
    id: str
    name: str


class ReadBackFilter(BaseModel):
    field: str
    value: str


class ReadBackApplies(BaseModel):
    """Line 1 of the read-back: what the rule's target names. `everywhere` when it names nothing in particular."""

    everywhere: bool
    targets: list[ReadBackTarget] = Field(default_factory=list)
    filter: list[ReadBackFilter] = Field(default_factory=list)
    projects: list[ReadBackNamed] = Field(default_factory=list)
    except_: list[ReadBackNamed] = Field(default_factory=list, alias="except")
    people: list[ReadBackNamed] = Field(default_factory=list)
    task_kinds: list[str] = Field(default_factory=list)

    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)


class ReadBackUnchanged(BaseModel):
    """One neighbor the rule leaves out (line 2): the same field on another record type (`field`), a project outside its
    projects (`project`), or a task kind outside its task kinds (`task_kind`)."""

    why: Literal["field", "project", "task_kind"]
    kind: str | None = None
    kind_label: str | None = None
    field: str | None = None
    id: str | None = None
    name: str | None = None


class ReadBackOverlap(BaseModel):
    id: str = Field(description="The overlapping rule's record id, to link it.")
    name: str
    text: str


class ReadBackItem(BaseModel):
    kind: str
    id: str
    title: str


class ReadBackPause(BaseModel):
    """The record a rule holds off questions about, and until when, in the person's words."""

    kind: str
    id: str
    title: str
    until: str


class ReadBackView(BaseModel):
    """The four lines shown next to Undo for a rule the person states (design 6.7). `count` is None when the rule names
    no record type, so there is nothing to count; `items` lists the first of the records counted."""

    applies: ReadBackApplies
    unchanged: list[ReadBackUnchanged] = Field(default_factory=list)
    overlaps: list[ReadBackOverlap] = Field(default_factory=list)
    replaces: list[ReadBackOverlap] = Field(
        default_factory=list, description="The rules it took the place of: no longer followed, and back with Undo."
    )
    count: int | None = None
    items: list[ReadBackItem] = Field(default_factory=list)
    matches_nothing: bool = False
    pauses: ReadBackPause | None = Field(None, description="What the rule holds off questions about, when it does.")
    check: str | None = Field(
        None, description="The check the rule runs on the assistant's work, which can hold a change for the person."
    )


class NotAddedView(BaseModel):
    """Why something the assistant found couldn't be added, for the person."""

    why: str = Field(
        description="The reason the screen has words for (`queue.not_added.<why>` in the wording sheet), or `said` "
        "when the app's own sentence is in `said`."
    )
    said: ScreenText | None = None


class OpView(BaseModel):
    index: int
    op: str
    status: Literal["applied", "held", "refused", "undone"]
    reason: ScreenText | None
    lapsed: Literal["no_answer", "said_no", "not_added", "asked", "settled", "earlier"] | None = Field(
        None,
        description="For a question that is over with no answer to it: `said_no`, the person said no to the same words "
        "before; `asked`, the same words already ask it in another message; `settled`, something newer settled it; "
        "`earlier`, an older message said it and a newer one already said otherwise; "
        "`not_added`, someone the person never wrote to, a business, or someone they took out; "
        "`no_answer`, an earlier version closed "
        "it because nobody answered. Nothing changed, and Undo asks it.",
    )
    not_added: NotAddedView | None = Field(
        None, description="For a refused step: why, in the person's words. `reason` was written for the assistant."
    )
    group: str
    answer_group: str | None = Field(
        None,
        description="The label its task kind gave it when it grouped the answer for review; ops with the same label "
        "are one row, with Keep and Drop for all of them (see `ChangesetView.groups`).",
    )
    title: str
    meta: OpMeta
    evidence: Evidence | None = None
    record: RecordRef | None = None
    ask: Ask | None = None
    held: HeldAsk | None = Field(
        None,
        description="For a held item: the question the person is asked, shaped as Today's line asks it, so the "
        "change's card offers the same answers in the same words.",
    )
    read_back: ReadBackView | None = Field(
        None,
        description="For a rule the person stated: what it applies to, what it leaves alone, what it overlaps with and "
        "what it would change now, worked out when it was stated.",
    )


class RuleAnswer(BaseModel):
    """Which rule wins when a rule the person stated contradicts one in force."""

    choice: Literal["new", "existing", "both"]
    applies_to: Scope | None = Field(
        None,
        description="With `both`: where the new rule now applies. Its scope, projects and exceptions replace the new "
        "rule's own; the rest of the rule's target stays as it was.",
    )


class RuleAnswered(BaseModel):
    ok: str
    retired: str | None = Field(
        None, description="The change that stopped following the old rule, to undo with the new."
    )


class AppliedEntryView(BaseModel):
    """A piece of what the assistant knew that a run said it applied (design 6.20, 7.18): a lesson, glossary entry,
    routing entry, style note, standing rule or fact, with what is needed to narrow or retire it from the work's
    card."""

    id: str
    kind: Literal["lesson", "glossary_entry", "routing_entry", "style_note", "rule", "fact"]
    version: int = Field(description="The entry's version, to send back with Narrow or Retire.")
    text: str = Field(description="The entry in plain words.")
    status: str = Field(description="active, retired and so on; a fact is always active.")
    applies_to: Scope | None = Field(None, description="What it applies to; a fact applies to its project only.")


class MadeView(BaseModel):
    """A draft, file, drafted reply or drafted message a change made, for the way to it on the change's card: `label`
    says what it is for (the record a draft is for, the file's name, the words of the to-do that carries the reply, or
    the message's subject) and `record` is where the person opens it (an `act` opens where it waits to go out)."""

    kind: Literal["draft", "file", "reply", "message"]
    id: str = Field(description="The draft's version, the file, the to-do that carries the reply, or the message.")
    label: str
    record: RecordRef


class AnswerGroupView(BaseModel):
    """One group of an answer the task kind grouped for review: a row with `label`, Keep (while some op `held` waits)
    and Drop (while some op is `applied` or `held`) for all of its `ops` (their indexes)."""

    id: int = Field(description="The group's place among the answer's groups, for Keep and Drop.")
    label: str
    ops: list[int]
    applied: int
    held: int
    refused: int
    undone: int


class AnswerGroupDone(BaseModel):
    """What Keep, Drop or Release all did to an answer's ops, by index."""

    released: list[int] = Field(description="Held ops that were applied (released).")
    restored: list[int] = Field(description="Applied ops that were undone.")
    declined: list[int] = Field(description="Held ops that were kept as they were.")
    skipped: list[Any] = Field(
        description="Ops left as they were, each {ops, reason}: one that waits on a choice only the person makes, or "
        "an Undo that would overwrite a later change."
    )


WhoseWords = Annotated[
    Literal["own", "own_quoting", "pasted", "outside"],
    Field(
        description="own: the person's own, typed or in mail proven to be theirs. own_quoting: their mail, with "
        "somebody else's message quoted below, which alone is from outside. pasted: words the person pasted in."
    ),
]


class OmittedOpView(BaseModel):
    """An op the assistant left out of a corrected answer on purpose, for the change's card."""

    op: str = Field(description="The op's name.")
    reason: str = Field(description="Why the assistant left it out, in its own words.")


class SaidRecordView(BaseModel):
    """A record a sentence of the assistant's names, for its link: `words` stand in the sentence as they are."""

    words: str = Field(description="The record's title as it stands in the sentence, in its quotes.")
    kind: str
    id: str
    side: str | None = Field(None, description="The side the record is on; empty when it is on none.")
    instead: str = Field(description="What to say in place of `words` while the screen doesn't show that side.")


class ChangesetView(BaseModel):
    id: str
    summary: str
    named: list[SaidRecordView] = Field(
        default_factory=list, description="The records the summary names, for their links."
    )
    status: str
    reviewed: bool
    trust: Literal["trusted", "untrusted"]
    words: WhoseWords | None = Field(
        None,
        description="Whose words the change was read from, for the mark beside its account. Never how they are "
        "treated: that is `trust`.",
    )
    partial: bool = Field(
        default_factory=bool,
        description="The change as a list row has it: its items carry what the row says (what each is, its state, its "
        "title and the question it waits on) and no more, and the groups, what the run was told and what was left "
        "out are empty. `GET /api/changes/{id}` gives the whole change, with this false.",
    )
    ops: list[OpView]
    groups: list[AnswerGroupView] = Field(
        default_factory=list,
        description="When the task kind grouped its answer for review: one row for each group, with Keep and Drop for "
        "all of its ops. The ops in a group are not listed again on their own; ops with no group stay in `ops` alone.",
    )
    made: list[MadeView] = Field(
        default_factory=list,
        description="The drafts and files this change made that still exist, in the order made, so its card links "
        "each without opening the details.",
    )
    applied: list[AppliedEntryView] = Field(
        default_factory=list,
        description="What the run was given from what was learned and showed it applied, for the line 'Because you "
        "told me'.",
    )
    omitted: list[OmittedOpView] = Field(
        default_factory=list,
        description="What the assistant left out of a corrected answer on purpose, each with its reason, so the card "
        "says what is not in the change and why.",
    )
    first_on_account: str | None = Field(
        None,
        description="The name of the AI account when this was the first run on an account that stands in a fallback "
        "chain, so the card can say so.",
    )
    second_opinion: Literal["other_account", "same_account"] | None = Field(
        None,
        description="For an independent check: run on an account other than the one that wrote the work, or on the "
        "same account as a fresh run the person accepted.",
    )


class ItemTitle(BaseModel):
    """An item's title in parts (design 7.14); the screen puts them into words: "{kind} from {person} · {topic}"."""

    kind: Literal[
        "email",
        "email_sent",
        "calendar",
        "change",
        "note",
        "question",
        "screen",
        "answer",
        "pasted",
        "task",
        "own",
    ] = Field(
        description="email, calendar or change (another watched item); email_sent: mail the person sent, named by who "
        "it went to; note: the person's own words; question: what "
        "the person put to the assistant; screen: a change "
        "the person made on a screen (setting something up, an edit), worded by what it did; answer: the "
        "words typed to answer a question; pasted: someone else's words handed in; task: work the app started; own: a "
        "change the app made by itself, named by what it did (the topic)."
    )
    person: str | None = Field(
        None, description="The id of who it came from, when known; for mail the person sent, of who it went to."
    )
    person_name: str | None = Field(None, description="That person's full name.")
    sender: str | None = Field(None, description="Who that is as written, when not a known person.")
    sender_address: str | None = Field(
        None, description="The address it came from, when nobody known has it: a name alone never says who wrote."
    )
    others: int | None = Field(
        None, description="For mail the person sent: how many more it went to than the one named."
    )
    topic: str = Field(
        "",
        description="A few words on what it is about; empty when the assistant gave none and the input has no line "
        "short enough to use.",
    )
    task: str | None = Field(
        None, description="For task: the kind of work (an AI task kind id), when the request names one."
    )
    subject: str | None = Field(None, description="For task: the words of the record the work is about, when known.")


class StopCauseView(BaseModel):
    """Why a stopped request waits, when the screen has one action that clears it."""

    kind: Literal["data_level", "no_person"] = Field(
        description="data_level: no AI account may see the material, so `account` can be allowed to "
        "(POST /api/requests/{id}/allow-data). no_person: no one is set as the person the app is for; the setup "
        "step 'workspace' names them, and the request runs again by itself once they are."
    )
    level: Literal["open", "internal", "restricted"] | None = Field(
        None, description="For data_level: the data level of the material."
    )
    account: str | None = Field(
        None,
        description="For data_level: the short name of the account the tier would use first, which the action lets "
        "see that level.",
    )
    because: Literal["side", "chosen", "record"] | None = Field(
        None,
        description="For data_level: why the material counts as that level: it is on a side that carries it, the "
        "person gave it that level, or the record it is about does. None when none of those is the reason.",
    )
    side_name: str | None = Field(None, description="For because side: the side's name.")


class StoppedRoundView(BaseModel):
    """One round of a stopped request that was sent back or refused, and why, in plain words."""

    attempt: int = Field(description="Which try of the request the round belongs to, from 1.")
    round: int = Field(description="The round's number within its try, from 1.")
    reasons: list[str] = Field(description="Why the round's answer was sent back or refused.")


class AnyChange(BaseModel):
    """Whether What changed lists anything: the one yes or no the header and the bottom bar ask."""

    any: bool = Field(description="True when `GET /api/changes` would list at least one change.")


class UnreadPart(BaseModel):
    """A file of a hand-in that couldn't be read: its name, and the line that says so and why."""

    name: ScreenText
    line: ScreenText


class ChangeItem(BaseModel):
    id: str
    version: int
    dismissed: bool
    state: Literal["queued", "running", "review", "done", "needs_you", "failed"]
    waiting: ScreenText | None
    created_at: str
    note: str | None
    source: str | None
    source_title: str | None
    approval: Literal["required", "granted"] | None = Field(
        None, description="Whether the request waits for the person's go or has had it."
    )
    stage_task: bool = Field(False, description="The request was started by a stage, so the stage views show its go.")
    first_go: bool = Field(
        False, description="The request waits for the person's first go in the workspace, which starts every such run."
    )
    estimate_usd: float | None = Field(None, description="What the run was estimated to cost when it asked for a go.")
    range_usd: list[float] | None = Field(
        None, description="What the whole request was estimated to cost, low and high; none when it couldn't be priced."
    )
    range_account: str | None = Field(
        None,
        description="The account the estimate is priced on (its name): the first that may see the material and whose "
        "model can hold the packet and its answer; none when none was found.",
    )
    spent_usd: float | None = Field(
        None,
        description="What its AI work has cost so far, leaving out runs an outage cut off; none when nothing priced "
        "ran.",
    )
    maybe_charged_usd: float | None = Field(
        None,
        description="Of `spent_usd`, the estimates of calls that got no answer and may have been charged; none when "
        "there is none.",
    )
    refused: bool = Field(
        False, description="The account declined it under its own policy; it can be sent to another account."
    )
    cause: StopCauseView | None = Field(None, description="For a stopped request: the cause an action can clear.")
    unread_parts: list[UnreadPart] = Field(
        default_factory=list,
        description="The files handed in with it that couldn't be read: each is kept, and the rest was read.",
    )
    stopped_rounds: list[StoppedRoundView] = Field(
        default_factory=list,
        description="Each round that was sent back or refused, with its try and reasons: for a stopped request, and "
        "for one that ended well after return rounds (shown behind Details).",
    )
    stopped_answer: str | None = Field(
        None, description="For a stopped request: the assistant's last answer as it gave it, shown as plain text."
    )
    follows: str | None = Field(None, description="The change (changeset id) this work followed from, if any.")
    follows_summary: str | None = Field(None, description="That change's one-line summary, for the row.")
    redoes: str | None = Field(
        None,
        description="The change (changeset id) this work redoes after the person sent it back, so what was learned "
        "from the send-back shows on this row too.",
    )
    changeset: ChangesetView | None
    views: list[Literal["decision", "new"]] = Field(
        default_factory=list,
        description="The views of What changed the row belongs to (`engine/change_rows.py::views_of`): decision (it "
        "holds something only the person can answer) or new (no list the person opened has shown it). A row in neither "
        "shows under All only.",
    )
    review: Literal["filed", "new", "seen", "not_done"] | None = Field(
        None,
        description="How the assistant's finished work reads in What changed: filed (nothing in it was worth a look: "
        "facts, sources and notes are filed quietly), new (no list the person opened has shown it), seen, or not_done "
        "(every item was refused); none while it is running, stopped or undone.",
    )
    title: ItemTitle | None = Field(None, description="The item's title, by the title rule.")
    mail_item: str | None = Field(
        None, description="For work on a mail message the app is holding: its id, for 'Set aside' on the row."
    )
    link: str | None = Field(
        None, description="For work on a mail message the app is holding: the address that opens the message itself."
    )
    intake: str | None = Field(
        None,
        description="The id of the newly added source whose first read (or look further back) took this in, so its "
        "results can be listed together.",
    )
    project: str | None = Field(
        None,
        description="The one project the request's work is about (the project named for it, else that of what it is "
        "about, else its source's only one, else the one its changes name); none when it is about none or several, so "
        "the side filter shows it under every choice.",
    )
    also_on: list[str] = Field(
        default_factory=list,
        description="The other sides that show the row too: those of the mailboxes that hold the message, when its "
        "work is filed on another side.",
    )
    edits: list[ChangeItem] = Field(
        default_factory=list,
        description="When the person's own edits of one item on one day are folded into this row: every one of them, "
        "newest first, this row's own included, each as it would be listed alone. Empty for any other row, and for "
        "a day with one edit.",
    )
    edited: str | None = Field(
        None, description="With `edits`: the name of the item that was edited, for the row's title."
    )
    own: bool | None = Field(
        None, description="True when the person made this change themselves on a screen: the assistant did none of it."
    )
    fold: Literal["people_added"] | None = Field(
        None,
        description="With `edits`, when the row folds the people the person took from those the assistant offered, "
        "not edits of one item: the row's title then counts the people added.",
    )


class BatchDismissIn(BaseModel):
    changesets: list[str] = Field(min_length=1, description="The changesets of the batch the person let go.")
    only_read: bool | None = Field(
        None,
        description="Whether they only opened the line and closed it again: it leaves Today, and no signal is kept.",
    )


class BatchDismissed(BaseModel):
    changesets: list[str] = Field(description="The changesets marked reviewed, to send back to undo it.")
    signals: list[str] = Field(
        default_factory=list, description="The `dismissed` signals recorded, one for each request, to send back."
    )


class BatchBroughtBack(BaseModel):
    reopened: int


class KeptAct(BaseModel):
    """An act a change made that its undo left in place, and where it stands."""

    act: str = Field(description="The act's id (GET /api/acts/{id}).")
    state: Literal["sent", "unsure", "can_go"] = Field(
        description="sent: it went out. unsure: it may have gone out. can_go: it hasn't gone and still can "
        "(approved, or waiting for a new yes or a retry), so the person may want to withdraw it."
    )


class UndoLeft(BaseModel):
    """What an Undo left as it is now, because it was changed or used since: a field, or a company by its name."""

    kind: str
    id: str
    field: str


class UndoReport(BaseModel):
    restored: list[Any]
    skipped: list[Any]
    kept: list[KeptAct] = Field(
        default_factory=list,
        description="The acts the change made, or drafted because of it, that the undo left, and where each stands.",
    )
    left: list[UndoLeft] = Field(
        default_factory=list,
        description="What stays: for a join of two entries taken back, what was changed since; for a to-do a company "
        "came with, the company when something else uses it by now.",
    )
    rules_left: bool = Field(
        False, description="The sorting rules a join changed could not be put back; they name the entry that stayed."
    )


class Link(BaseModel):
    label: str
    url: str


class Origin(BaseModel):
    """Where an action, a question or a decision came from, for its "Where it came from" link. `link`: the original
    page (`url`, shown with its real domain). `source`: the saved text of the input (`source`, read from
    GET /api/sources/{id}). `change`: the change that made the item (`changeset`) and the request behind it
    (`request`), shown in What changed. An item with none of these has no origin (null)."""

    kind: Literal["link", "source", "change"]
    url: str | None = Field(None, description="The page's address, for a link.")
    source: str | None = Field(None, description="The input's id, for a link or a source.")
    changeset: str | None = Field(None, description="The change that made the item, for a change.")
    request: str | None = Field(None, description="The request behind that change, for a change.")
    watch: str | None = Field(
        None,
        description="The id of the watched source that handed the input in, when one did. A to-do or question with "
        'it can be set aside with "Not mine to track" (POST /api/not-mine/{kind}/{id}).',
    )


class SourceLimitPerson(BaseModel):
    id: str | None = Field(None, description="The person's id; none for an address no known person holds.")
    name: str = Field(description="The person's name, or the address as kept.")


class SourceLimit(BaseModel):
    """Who a source's sender limited it to (design 6.35), with the sentence that says so."""

    people: list[SourceLimitPerson]
    marking: str | None = Field(None, description="The phrase in the message that limits it.")
    why: str | None = Field(None, description="The sentence of the message that holds the marking.")
    group: str | None = Field(None, description="The group the message names, when the limit was narrowed to it.")
    widened_by: str | None = Field(None, description="The name of the person who widened the limit, when they did.")


class SourceWiden(BaseModel):
    """The person widening a source's limit: the people to add, or the whole limit removed."""

    model_config = ConfigDict(extra="forbid")

    people: list[str] = Field(default_factory=list, description="The ids of the people to add.")
    open: bool = Field(False, description="True removes the limit.")

    @model_validator(mode="after")
    def _one_way(self) -> SourceWiden:
        if self.open == bool(self.people):
            raise ValueError("name the people to add, or remove the limit")
        return self


class SourceView(BaseModel):
    id: str
    title: str
    kind: str
    trust: Literal["trusted", "untrusted"]
    words: WhoseWords | None = Field(None, description="Whose words it holds, for the mark beside its title.")
    sent: ItemTitle | None = Field(None, description="For mail the person sent: its title, naming who it went to.")
    received_at: str
    url: str | None
    text: str
    limit: SourceLimit | None = Field(None, description="Who its sender limited it to; none when it has no limit.")
    side: str | None = Field(
        None,
        description="The one side the input is on (the id of that side's project), so a screen whose side filter hides "
        "it can offer that side. None when it is on no side or on more than one, which show under every choice.",
    )
    side_name: str | None = Field(None, description="The name of `side`, when there is one.")


class BlockerView(BaseModel):
    """What a hold is blocked on, for a row to say: a person, an action or a question."""

    kind: Literal["person", "action", "question"]
    id: str
    name: str = Field(description="A person's name, an action's text or a question's title.")
    state: Literal["waiting", "answered", "done"] = Field(
        "waiting",
        description="waiting: still waited on. answered: the question was answered. done: the action is finished or "
        "dropped, or the question was dropped.",
    )
    who: str | None = Field(None, description="For a question, the person who was asked.")
    sent: date | None = Field(None, description="For a question, the day it was sent.")
    answered: date | None = Field(None, description="For a question that was answered, the day it was.")


class HoldsUpView(BaseModel):
    """One of the person's own to-dos that waits on a follow-up row."""

    id: str
    text: str


class StillWaitingView(BaseModel):
    """A reply that did not settle a question or to-do: it stays open and says so, with the words and where they came
    from."""

    on: str = Field(description="The day it was heard (a date).")
    text: str | None = Field(None, description="What was heard, in plain words, when the record says.")
    quote: str | None = Field(None, description="The exact words of the reply.")
    source: str | None = Field(None, description="The id of the source the reply came from, for its link.")
    source_title: str | None = Field(None, description="The source's name.")


class FollowupOutgoing(BaseModel):
    """An item's words as they go to its person, with no password or code in them: what the copied table holds."""

    text: str
    project_name: str
    side_name: str | None = Field(None, description="The name of the side it is filed on directly, when it is.")
    links: list[Link]


class FollowupQuestion(BaseModel):
    id: str
    outgoing: FollowupOutgoing | None = Field(
        None, description="Its words as the message to its person holds them; none when the message doesn't hold it."
    )
    version: int | None = Field(None, description="Its version as read; sent back with a copied message's items.")
    title: str
    text: str
    links: list[Link]
    kind: str
    status: Literal["open", "sent"]
    project_name: str | None = Field(None, description="The projects it is about, by name, joined with commas.")
    side_name: str | None = Field(
        None,
        description="The side it is filed on directly, when it is in a side and in no project of it; its project "
        "name is then empty.",
    )
    sent: str | None = Field(description="The day it was first sent; chases never change it.")
    followed_up: str | None = Field(None, description="The day the person was last chased about it (a date).")
    chases: int = Field(0, description="How many times the person was chased about it after it was sent.")
    waiting_days: int | None = Field(
        description="Days since the last word to the person: the message, or the latest chase."
    )
    chase_due: bool = Field(
        False, description="Whether it has gone unanswered as long as the follow-up rule says, so chasing is next."
    )
    held_until: str | None = Field(
        None, description="For a question in Later: the day it comes back to To send (a date)."
    )
    held_for_name: str | None = Field(
        None, description="For a question held for a meeting: the meeting's name; none for a question held for a day."
    )
    ready_since: str | None = Field(
        None,
        description="For an open question: the day it became ready to send (a date), or the day its hold ended when "
        "that is later.",
    )
    about: str | None
    options: list[Option]
    may_change: list[Literal["reword", "reroute", "drop"]] | None = Field(
        None, description="What the person may do to it besides answering it; none when nothing limits it."
    )
    origin: Origin | None = Field(None, description="Where the question came from, for its link.")
    from_outside: bool | None = Field(
        None,
        description="Whether it was made from an input that was not the person's own words, so a link it holds says "
        "where it came from before it is opened.",
    )
    side: str | None = Field(
        None,
        description="Which side the question is on, from its project: the id of that side's top project (the "
        "personal project's or another side's), or none for neither (the screen's side filter shows such rows under "
        "every choice).",
    )
    views: list[str] = Field(
        default_factory=list,
        description="The ids of the views its project is in (design 6.32); empty when its project is in none. A view "
        "only changes what a screen shows.",
    )
    person: str | None = Field(None, description="The id of the person this row is waited on from.")
    person_name: str | None = Field(None, description="Their name.")
    person_where: str | None = Field(
        None,
        description="The side this row is on, by its name, else the person's organization: where the person sits for "
        "this row. None when neither is known.",
    )
    waiting_since: str | None = Field(
        None,
        description="The day it first went out (a date), the start of the wait: a chase never moves it. None when "
        "it has not gone out.",
    )
    waiting_since_days: int | None = Field(
        None, description="Days from `waiting_since` to today: how long it has waited in all."
    )
    last_contact: str | None = Field(
        None,
        description="The day of the last word to the person that was recorded under the exact-content check: the "
        "message or the latest chase (a date). None when none is on record.",
    )
    last_contact_days: int | None = Field(None, description="Days from `last_contact` to today.")
    next_step: str | None = Field(
        None,
        description="What the person does next about it, in words, from the same dates and settings as `chase_due`: "
        "send it, wait for what it is on hold for, wait until the person is back, follow up now or on a day.",
    )
    holds_up: list[HoldsUpView] = Field(
        default_factory=list,
        description="The person's own to-dos that wait on this one (what it holds up), each by id and words.",
    )
    next_touch: str | None = Field(
        None,
        description="The day the follow-up rule says to follow up next (a date), or today when it already does; none "
        "when nothing was sent, or it waits on something else. Never a judgment beyond the rule's own dates.",
    )
    next_touch_why: str | None = Field(
        None, description="What `next_touch` rests on, in words: the dates and the number of days the rule used."
    )
    still_waiting: StillWaitingView | None = Field(
        None,
        description="Set when a reply came after the last word to the person and left this open: the day, what was "
        "heard, the exact words and the source. Absent when nothing was heard, or the reply settled it.",
    )
    deferral_signal: str | None = Field(
        None,
        description="For a row the person put off (in Later): the signal that holds it, which POST "
        "/api/suggestions/not-now/{signal}/undo takes back so it is chased again at once.",
    )
    sent_message: Origin | None = Field(
        None,
        description="A link to the sent message the row's copy was matched to, when one was found (kind `source`).",
    )
    pointed: PointedView | None = Field(
        None,
        description="For a question that came back open because the person's answer points at something that wasn't "
        "read: the parts read and the references that couldn't be, each as the person wrote it.",
    )


class FollowupAction(BaseModel):
    id: str
    outgoing: FollowupOutgoing | None = Field(
        None, description="Its words as the message to its person holds them; none when the message doesn't hold it."
    )
    version: int | None = Field(None, description="Its version as read; sent back when its owners change.")
    owners: list[OwnerNameView] | None = Field(None, description="Its owners, for Reassign.")
    text: str
    due: str | None
    due_check: bool | None = Field(
        None,
        description="Its date is one the rules couldn't read for certain: shown to be checked, never a deadline, so "
        "never overdue or chased by it.",
    )
    project_name: str
    side_name: str | None = Field(
        None,
        description="The side it is filed on directly, when it is in a side and in no project of it; its project "
        "name is then empty.",
    )
    parent_name: str | None = Field(None, description="The name of the project its project is part of, if any.")
    notes: str | None = Field(None, description="Its notes, which the screen shows on hover and on a phone.")
    links: list[Link] = Field(
        default_factory=list, description="Pages that belong to the action's project, for the copied table."
    )
    told: str | None
    to_send: bool = Field(
        True,
        description="Whether it is ready to send to this owner: never told (or changed since), not on hold, and not a "
        "promise they made themselves, which they already know and which is only waited on.",
    )
    out: bool | None = Field(
        None,
        description="Whether they know about it: they were told, or they made the promise themselves. A to-do that is "
        "neither out nor to send is paused before it ever went, so there is nothing to follow up or put off yet.",
    )
    told_days: int | None
    drop_notes: DropNotesView | None = Field(
        None,
        description="The people it reached (told or chased): who gets a note when it is dropped and who has no "
        "address on file. None when nobody.",
    )
    ready_since: str | None = Field(
        None,
        description="For an action not yet told to this owner: the day it became ready to send them (a date): when "
        "it was made, when they became an owner, or when it changed after they were told.",
    )
    followed_up: str | None = Field(None, description="The day the person was last chased about it (a date).")
    chases: int = Field(0, description="How many times the person was chased about it.")
    on_hold: str | None = Field(
        None, description="What the action waits for while it is on hold; an action on hold is never chased."
    )
    blocker: BlockerView | None = Field(
        None, description="What its hold is blocked on, when the hold names a blocker (a person, action or question)."
    )
    held_until: str | None = Field(
        None, description="For a to-do the person put off, in Later: the day it comes back to Waiting (a date)."
    )
    chase_due: bool = Field(
        False,
        description="Whether a follow-up is the next step: its due date is near or past, or it has waited long "
        "enough, with no word since, and it is not on hold, put off, or waiting for the person's yes to its ending.",
    )
    due_soon: bool | None = Field(
        None,
        description="Whether its date is a deadline that is past, today or within `ui.followups.soon_days`, and it "
        "is not on hold: the screen lists it in the due soon band of its person's group, whichever tab is open. "
        "Always false when that setting is zero.",
    )
    origin: Origin | None = Field(None, description="Where the action came from, for its link.")
    side: str | None = Field(
        None,
        description="Which side the action is on, from its project: the id of that side's top project (the "
        "personal project's or another side's), or none for neither (the screen's side filter shows such rows under "
        "every choice).",
    )
    views: list[str] = Field(
        default_factory=list,
        description="The ids of the views its project is in (design 6.32); empty when its project is in none. A view "
        "only changes what a screen shows.",
    )
    person: str | None = Field(None, description="The id of the person this row is waited on from.")
    person_name: str | None = Field(None, description="Their name.")
    person_where: str | None = Field(
        None,
        description="The side this row is on, by its name, else the person's organization: where the person sits for "
        "this row. None when neither is known.",
    )
    waiting_since: str | None = Field(
        None,
        description="The day it first went out (a date), the start of the wait: a chase never moves it. None when "
        "it has not gone out.",
    )
    waiting_since_days: int | None = Field(
        None, description="Days from `waiting_since` to today: how long it has waited in all."
    )
    last_contact: str | None = Field(
        None,
        description="The day of the last word to the person that was recorded under the exact-content check: the "
        "message or the latest chase (a date). None when none is on record.",
    )
    last_contact_days: int | None = Field(None, description="Days from `last_contact` to today.")
    next_step: str | None = Field(
        None,
        description="What the person does next about it, in words, from the same dates and settings as `chase_due`: "
        "send it, wait for what it is on hold for, wait until the person is back, follow up now or on a day.",
    )
    holds_up: list[HoldsUpView] = Field(
        default_factory=list,
        description="The person's own to-dos that wait on this one (what it holds up), each by id and words.",
    )
    next_touch: str | None = Field(
        None,
        description="The day the follow-up rule says to follow up next (a date), or today when it already does; none "
        "when nothing was sent, or it waits on something else. Never a judgment beyond the rule's own dates.",
    )
    next_touch_why: str | None = Field(
        None, description="What `next_touch` rests on, in words: the dates and the number of days the rule used."
    )
    still_waiting: StillWaitingView | None = Field(
        None,
        description="Set when a reply came after the last word to the person and left this open: the day, what was "
        "heard, the exact words and the source. Absent when nothing was heard, or the reply settled it.",
    )
    deferral_signal: str | None = Field(
        None,
        description="For a row the person put off (in Later): the signal that holds it, which POST "
        "/api/suggestions/not-now/{signal}/undo takes back so it is chased again at once.",
    )
    sent_message: Origin | None = Field(
        None,
        description="A link to the sent message the row's copy was matched to, when one was found (kind `source`).",
    )
    said_on: str | None = Field(
        None, description="For a promise made to the person: the day it was said or received (a date), when known."
    )


class LeftOutView(BaseModel):
    """Something that went in the same first message as what a nudge lists and was answered or done since: the nudge
    leaves it out, and the screen says so above the box ("answered Oct 12, left out")."""

    kind: Literal["action", "question"]
    id: str
    text: str
    on: str = Field(description="The day it was answered (a question) or done (an action), as an ISO date.")


class LimitedOutView(BaseModel):
    """Something a message to this person leaves out because the message it rests on limits who may see it, and the
    person is outside that group; the screen says so beside the message (design 6.35)."""

    kind: Literal["action", "question"]
    id: str
    text: str
    limited_to: str = Field(description="The names of the people it is limited to.")


class NudgeView(BaseModel):
    """A drafted follow-up message for one person (built from a template, no AI run): what has gone unanswered as long
    as the follow-up rule says. `round` is which follow-up it is: 1, or 2 and up once the person was chased before, when
    it lists less and asks who else to ask. The ids are what it lists, and what Mark sent records a chase on."""

    text: str
    round: int
    question_ids: list[str]
    action_ids: list[str]
    left_out: list[LeftOutView] = Field(
        default_factory=list, description="What the message leaves out because it was settled since it went out."
    )
    withheld: str | None = Field(
        None,
        description="Why the message is not offered to copy: it still names the assistant. `text` is empty then.",
    )
    mention: str | None = Field(
        None,
        description="A warning shown with the message when it mentions a name the assistant goes by without "
        "attributing anything to it; the message can still be copied and sent.",
    )
    secret_left_out: bool | None = Field(
        None,
        description="Whether a password, a code or an account number was left out of the draft, said beside it.",
    )
    uses_sides: list[ActSideView] = Field(
        default_factory=list,
        description="The sides other than their own that the questions it lists use information from and the person "
        "has not allowed as they stand now (a question whose words, recipient or sides changed since needs the tick "
        "again). The message is not offered to copy, and the chase is not recorded, until they are allowed.",
    )
    uses_unknown_side: bool | None = Field(
        None, description="Whether a side that could not be told is among the sides not allowed yet."
    )
    copy_basis: str | None = Field(
        None,
        description="What a Copy of this follow-up is bound to besides its words: the recipient, how to reach "
        "them, the sides it carries information from and the channel, as an opaque fingerprint. Kept with the copy "
        "and handed back with Mark sent; a different one now voids the copy.",
    )


class FollowupSection(BaseModel):
    person: str
    name: str
    is_pm: bool
    side: str | None = Field(
        None,
        description="The side this section is for (the id of its top project): a person with something on two sides "
        "has two sections, each with its own message, follow-up, counts and ages. None for a row on no side and for "
        "the person's own section.",
    )
    side_name: str | None = Field(None, description="The side's name.")
    org_name: str | None = Field(None, description="The person's organization, by name.")
    reach: list[str] = Field(
        default_factory=list,
        description="The addresses the message is for (how to reach the person), for the review before Copy and Mark "
        "sent.",
    )
    person_sides: list[str] = Field(
        default_factory=list, description="The names of the sides the person's own record puts them on."
    )
    attachments: list[str] = Field(
        default_factory=list,
        description="The names of the files the message carries. A copied message carries none, so the review says "
        "so plainly.",
    )
    questions: list[FollowupQuestion]
    later: list[FollowupQuestion] = Field(
        default_factory=list,
        description="Unsent questions held for a meeting or a day, out of To send until it comes.",
    )
    actions: list[FollowupAction]
    later_actions: list[FollowupAction] = Field(
        default_factory=list,
        description="To-dos already told that the person put off until a day (`held_until`): out of Waiting, with "
        "their first wait kept, until it comes. Sent questions put off are in `later`.",
    )
    defer_days: list[SnoozeDayView] = Field(
        default_factory=list,
        description="The days a sent row can be put off for, each with the day it comes back (`steward.people."
        "snooze_days`); the person may also choose any later day.",
    )
    message: str
    withheld: str | None = Field(
        None,
        description="Why the message is not offered to copy: it still names the assistant, which what goes to "
        "someone else never does. `message` is empty then.",
    )
    uses_sides: list[ActSideView] = Field(
        default_factory=list,
        description="The sides other than their own that the open questions in the message use information from, "
        "which the person has not allowed yet, by their own names. The message is withheld (`withheld`) and can't be "
        "marked sent until they allow them (POST /api/followups/{person}/allow-sides).",
    )
    uses_unknown_side: bool | None = Field(
        None, description="Whether a question may use information from a side that could not be told, not yet allowed."
    )
    mention: str | None = Field(
        None,
        description="A warning shown with the message when it mentions a name the assistant goes by without "
        "attributing anything to it (it may be someone else's name); the message can still be copied and sent.",
    )
    secret_left_out: bool | None = Field(
        None,
        description="Whether a password, a code or an account number was left out of the draft, said beside it.",
    )
    limited_out: list[LimitedOutView] = Field(
        default_factory=list,
        description="What no message to this person carries, because its source is limited to a group that leaves "
        "them out.",
    )
    to_send: int
    ready_since: str | None = Field(
        None,
        description="The day the oldest of what is to send became ready to send (a date), so a stale batch shows; "
        "none when nothing is to send.",
    )
    out_until: str | None = Field(
        None,
        description="The day (a date) the person is next at work when they are away or on a holiday today, so nothing "
        "is chased until then; none when they work today, and none while their absence has no return date.",
    )
    out_since: str | None = Field(
        None,
        description="The first day (a date) of an absence with no return date that covers today, so the row says they "
        "are out since then with no return date given; none otherwise.",
    )
    nudge: NudgeView | None = Field(None, description="The follow-up message to draft, when anything is due one.")
    copy_basis: str | None = Field(
        None,
        description="What a Copy of the message is bound to besides its words: the recipient, how to reach them, the "
        "sides it carries information from and the channel, as an opaque fingerprint. Kept with the copy and handed "
        "back with Mark sent; a different one now voids the copy.",
    )
    send_from: list[str] = Field(
        default_factory=list,
        description="The mailboxes (addresses) the message could go out from: those of the mail sources the assistant "
        "reads, each once. The message is copied and sent from the person's mail program, so this only says which "
        "mailbox to use.",
    )
    send_from_default: str | None = Field(
        None,
        description="The one of `send_from` to start on: the mailbox the person's own conversation with them came "
        "through (the latest mail from them was read there), else the first. None when no mail source is read.",
    )


class SentChanged(BaseModel):
    """A question or action that changed after the message was copied, so it was not marked sent."""

    kind: Literal["action", "question"]
    id: str
    text: str


class SentCounts(BaseModel):
    questions: int
    actions: int
    question_ids: list[str]
    action_ids: list[str]
    changed: list[SentChanged] = Field(
        default_factory=list,
        description="What the copied message held that changed since: not marked sent, for the person to say whether "
        "it went as copied.",
    )
    arrived: int = Field(0, description="How many items to send arrived after the copy; they stay to send.")


class Unmark(BaseModel):
    question_ids: list[str] = []
    action_ids: list[str] = []


class PersonView(BaseModel):
    id: str
    version: int = Field(description="The version of the person's record as read; sent back with a change.")
    name: str
    first_name: str | None = Field(None, description="The name a greeting to them uses; empty means the first word.")
    role: str | None
    org: str | None = Field(None, description="The id of the organization they work for.")
    org_name: str | None = Field(None, description="That organization's name, for showing.")
    aliases: list[str] = []
    status: Literal["active", "left"] = "active"
    is_pm: bool = False
    track_only: bool = False
    stands_for: str | None = Field(
        None, description="The id of the organization this entry is, for a company known from mail: open that instead."
    )
    unlisted: bool | None = Field(
        None,
        description="Kept only so that what they owe has someone to be on (an address with no name, a business): lists "
        "of people leave them out until the person names them.",
    )
    added_after: int | None = Field(
        None,
        description="For someone the assistant added by itself: how many messages the person had sent them by then.",
    )
    is_new: bool | None = Field(
        None, description="The assistant added them and the person has not seen them in the list or opened them yet."
    )
    says_added: bool | None = Field(
        None,
        description="The list still says that the assistant added them, with Undo: until a week after they were seen.",
    )
    open_items: int = Field(0, description="Open actions and questions with them.")
    last_contact: str | None = Field(None, description="When something was last sent or told to them (a date).")
    waiting_on_them: int = Field(
        0,
        description="How many things wait on them: questions sent to them with no answer and to-dos they were told "
        "about (the follow-ups screen's Waiting on them).",
    )
    waiting_days: int | None = Field(
        None, description="How many days the longest of those has waited; none when nothing waits on them."
    )
    how_to_reach: dict[str, list[str]] = Field(
        default_factory=dict,
        description="How to reach them: a kind of contact detail mapped to every address, number or handle they have "
        "of it, the first being the one used when a single one is needed.",
    )
    not_same_as: list[str] = Field(
        default_factory=list,
        description="The people the person said this is not, though something is alike.",
    )
    relation: str | None = Field(None, description="How they relate to the person, in plain words ('my sister').")
    side: Literal["personal", "business", "both"] | None = Field(
        None,
        description="Which side of the person's life they belong to, worked out from `sides` (only Personal: "
        "personal; some other side and not Personal: business; both kinds: both); empty when not known.",
    )
    sides: list[str] = Field(
        default_factory=list,
        description="The ids of the top-level projects that hold the sides they belong to; empty when not known.",
    )
    forgotten_on: str | None = Field(
        None, description="The day the person was forgotten (a date); their name is then a marker and nothing is held."
    )


class PersonIn(BaseModel):
    full_name: str = Field(min_length=1)
    first_name: str | None = Field(
        None, description="The name a greeting uses; empty means the first word of the name."
    )
    role: str | None = None
    org: str | None = Field(None, description="An organization's id, from GET /api/organizations.")
    aliases: list[str] | None = Field(
        None, description="Other names they go by; none for a new person, and left out of an edit keeps the ones held."
    )
    relation: str | None = Field(None, description="How they relate to the person, in plain words ('my sister').")
    how_to_reach: dict[str, list[str]] | None = Field(
        None,
        description="How to reach them: a kind of contact detail the workspace offers (email, phone) mapped to its "
        "addresses or numbers (one text is a list of one). A blank value is left out.",
    )

    @field_validator("how_to_reach", mode="before")
    @classmethod
    def _each_kind_a_list(cls, value: Any) -> Any:
        from engine.contacts import reach_lists

        return reach_lists(value) if isinstance(value, dict) else value

    side: Literal["personal", "business", "both"] | None = Field(
        None,
        description="Which side of life they belong to. Refused for business or both when there is more than one "
        "side besides the personal one: name the side in `sides`.",
    )
    sides: list[str] | None = Field(
        None, description="The ids of the top-level projects that hold the sides they belong to."
    )
    distinct: bool | None = Field(
        None,
        description="Someone else than whoever on file has the same name. Without it an add whose name or address is "
        "on file is refused, with `X-Cockpit-Needs: on-file`; one address is one person's either way.",
    )
    part_side: str | None = Field(
        None,
        description="The side the role and the organization are for, when `sides` holds more than one side of work.",
    )


class PersonSuggestion(BaseModel):
    """Someone the assistant offers to add, read from the person's mail: `name` as the mail gives it, `address`, in how
    many messages they appear (`count`) and the sentence saying why it offers them (`why`)."""

    name: str
    address: str
    count: int
    why: str


class PersonDetailsAdded(BaseModel):
    changeset: str | None = Field(description="What Undo takes back; none when the entry had it all.")


class SetupPersonIn(PersonIn):
    """A person added from the people step: as PersonIn, with the `address` their mail showed, kept as the way to reach
    them (their email), so a later message from that address is known to be theirs."""

    address: str | None = Field(None, max_length=300, description="Their email address, from the mail it was seen in.")


class PeopleSuggestionsView(BaseModel):
    """The people the assistant offers in the people step, most mail first. With none, `state` says where its look at
    who the person deals with stands: no_account (no assistant is set up for it), not_yet (the mail it counts has not
    been read), working (it is reading), waiting (it waits for the person's go), reading_more (what was read so far
    gave no one and the rest of the year's mail is still coming in), looked (it read all there is and offered no one)
    or too_little (all is read and it holds too little to look at). With `not_yet`, `until` says when the mail service
    lets a waiting read go on."""

    people: list[PersonSuggestion]
    added: int = Field(0, description="How many people the assistant added from the mail who are still in People.")
    state: Literal["no_account", "not_yet", "working", "waiting", "reading_more", "looked", "too_little"]
    request: str | None = Field(
        None, description="With state `waiting`: the look that waits for the person's go, to start from the step."
    )
    read_version: int | None = Field(None, description="With `request`: the version of that request, sent with the go.")
    estimate_usd: float | None = Field(
        None, description="With `request`: about what the look costs; none when no price is known."
    )
    until: str | None = Field(
        None,
        description="With state `not_yet`: when a first read the mail service asked to wait on can go on; none when "
        "no read waits for the service.",
    )


class PeopleLeaveOutIn(BaseModel):
    """Offered people the person leaves out, by address: they are not offered again."""

    model_config = ConfigDict(extra="forbid")

    addresses: list[str] = Field(min_length=1, max_length=200)


class PeoplePasteIn(BaseModel):
    """A list of people typed or pasted, one per line: a name, or `Name <address>`, each optionally followed by how
    they relate (`Name, my sister`). They go on the side `side` or `sides` names, as PersonIn's do."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(max_length=2_000_000)
    side: Literal["personal", "business", "both"] | None = None
    sides: list[str] | None = None
    answers: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "The person's answer to each line the preview asked about, keyed by the line's position in the preview "
            "(from 0): `same` puts what the line says on the entry of the one person it might be, a match's `key` on "
            "that match's, and `someone_else` adds a new person. With several matches `same` doesn't say which, so "
            "the line still waits."
        ),
    )


class PeoplePasteKept(BaseModel):
    """A line that says something else than the entry of someone on file, which keeps what it said."""

    name: str
    stays: str = Field(description="How they relate, or their part, as the entry has it.")


class PeoplePasteDone(BaseModel):
    added: list[str] = Field(description="The names added, in the order given.")
    updated: list[str] = Field(
        default_factory=list,
        description="The names of people on file already whose entry gained something the line said: the side, how "
        "they relate or their part, or the address.",
    )
    skipped: list[str] = Field(description="The names of people on file already whose entry gained nothing.")
    kept: list[PeoplePasteKept] = Field(
        default_factory=list,
        description="The lines whose way of relating, or part, differs from the one on the entry. The entry's stays; "
        "`updated` says whether it gained anything else.",
    )
    asked: list[str] = Field(
        description="The names of lines that wait for an answer (the same person, or someone else) and were not saved.",
    )
    waiting: str = Field("", description="The lines that wait for an answer, as a list that can be pasted again.")
    left_out: list[str] = Field(
        default_factory=list,
        description="The lines left out because they don't read as a person (numbers, marks, a web address).",
    )


class PeoplePasteMatch(BaseModel):
    key: str = Field(description="What an answer names this match by.")
    id: str | None = Field(None, description="The person on file; none for a contact in the same paste.")
    name: str
    address: str | None = None
    sides: list[str] = Field(description="The names of the sides they are on.")


class PeoplePasteEntry(BaseModel):
    name: str
    relation: str | None = Field(None, description="How they relate (or their part), when the line said.")
    address: str | None = None
    kind: Literal["on_file", "new", "ask"] = Field(
        description=(
            "`on_file`: the address is a person's on file, so nobody is added, and what else the line says goes on "
            "their entry. `new`: added. `ask`: a name someone on file has already, so the person is asked and nothing "
            "is saved until they answer."
        )
    )
    matches: list[PeoplePasteMatch] = Field(description="For `ask`, who the line might be; empty otherwise.")
    gains: Literal["side", "details"] | None = Field(
        None,
        description="For `on_file`, what adding the list does to their entry: `side` puts them on the side the list is "
        "for (with what else is new), `details` only adds what is new, and none changes nothing.",
    )
    stays: str | None = Field(
        None, description="For `on_file`, how they relate (or their part) as the entry keeps it, when the line differs."
    )


class PeoplePastePreview(BaseModel):
    """What a pasted list would add, shown before it is added; nothing is changed."""

    people: list[PeoplePasteEntry]
    left_out: list[str] = Field(description="The lines that don't read as a person, which would be left out.")


class ImportantDateIO(BaseModel):
    """A named date in someone's life: a yearly date needs only its month and day."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80, description="What the date is, such as Birthday.")
    month: int = Field(ge=1, le=12, description="The month, 1 to 12.")
    day: int = Field(ge=1, le=31, description="The day of the month.")
    year: int | None = Field(None, ge=1, le=9999, description="The year, when known.")


class PeopleSeen(BaseModel):
    """The people a list the person is looking at shows."""

    people: list[str] = Field(description="Their ids.", max_length=2000)


class PersonPatch(BaseModel):
    full_name: str | None = Field(None, min_length=1)
    distinct: bool | None = Field(
        None, description="The new name, address or number is somebody else's too, and they are not the same person."
    )
    first_name: str | None = Field(None, description="The name a greeting uses; null clears it.")
    role: str | None = None
    org: str | None = Field(None, description="An organization's id; null for none.")
    aliases: list[str] | None = None
    status: Literal["active", "left"] | None = None
    relation: str | None = Field(None, description="How they relate to the person; null clears it.")
    how_to_reach: dict[str, list[str]] | None = Field(
        None,
        description="How to reach them, replacing what is kept: a kind of contact detail the workspace offers (email, "
        "phone) mapped to its addresses or numbers (one text is a list of one). A blank value is left out; an empty "
        "map clears them all.",
    )

    reach_add: dict[str, list[str]] | None = Field(
        None,
        description="Contact details to add to the ones kept when the change lands, by kind; what is kept already "
        "stays, so a page that has not caught up with an earlier change never writes over it.",
    )
    reach_remove: dict[str, list[str]] | None = Field(
        None,
        description="Contact details to take away from the ones kept when the change lands, by kind; the rest stay.",
    )

    @field_validator("how_to_reach", "reach_add", "reach_remove", mode="before")
    @classmethod
    def _each_kind_a_list(cls, value: Any) -> Any:
        from engine.contacts import reach_lists

        return reach_lists(value) if isinstance(value, dict) else value

    side: Literal["personal", "business", "both"] | None = Field(
        None,
        description="Which side they belong to. Refused for business or both when there is more than one side "
        "besides the personal one: name the side in `sides`.",
    )
    sides: list[str] | None = Field(
        None, description="The ids of the top-level projects that hold the sides they belong to."
    )
    part_side: str | None = Field(
        None,
        description="The side the role and the organization sent here are for, when the person is on more than one "
        "side of work once this is saved. With one they go there; with more and none named, nothing is saved.",
    )
    dates: list[ImportantDateIO] | None = Field(
        None, description="Named dates in their life, kept on the person's own personal side, replacing the ones kept."
    )
    read_version: int | None = Field(
        None,
        ge=1,
        description="The version of the person that was read: a detail sent that changed since is refused, and nothing "
        "of the change is saved; one changed elsewhere on them is kept, each kind of contact detail on its own. Left "
        "out, nothing is refused.",
    )


class PersonSaved(Ok):
    """A person's details were saved."""

    changeset: str | None = Field(None, description="The change, for Undo; none when nothing was different.")


class DetailsSaved(Ok):
    """A project's, a side's or an organization's details were saved."""

    changeset: str | None = Field(None, description="The change, for Undo; none when nothing was different.")


class OrganizationView(BaseModel):
    id: str
    version: int = Field(description="The version of the organization's record as read; sent back with a change.")
    name: str
    aliases: list[str] = []
    notes: str | None = None
    people: int = Field(0, description="How many people on file work for it.")
    addresses: list[str] = Field([], description="The addresses it is written to at, for a company known from mail.")
    open_items: int = Field(0, description="How many to-dos and questions are open with it, as its page counts them.")
    last_contact: str | None = Field(
        None, description="The day of the latest mail or meeting with it or somebody there (YYYY-MM-DD)."
    )
    can_go: bool = Field(
        True, description="Whether it can be taken off the list: false while somebody the person put there works there."
    )
    can_join: bool = Field(False, description="Whether there is another one that could be the same company.")
    apart: str | None = Field(None, description="What tells it from another one of the same name: its side, mostly.")
    side: str | None = Field(None, description="The id of the business or job it is, when it is one of the sides.")
    side_kind: Literal["job", "business"] | None = Field(None, description="Whether that side is a job or a business.")


class SameOrganizationChoice(BaseModel):
    """An organization that another one may be joined with."""

    id: str
    name: str
    addresses: list[str] = []


class SameOrganizationPreview(BaseModel):
    """What joining two organizations would do, before anything changes. `problem` says why it can't be done."""

    stays: str
    stays_name: str
    stays_version: int
    goes: str
    goes_name: str
    goes_version: int
    problem: str | None = None
    people: int = Field(0, description="How many people move to the one that stays.")
    todos: int = Field(0, description="How many open to-dos move to it.")
    questions: int = Field(0, description="How many open questions move to it.")
    names: list[str] = Field(default_factory=list, description="The other names the one that stays gets.")
    lost_notes: str | None = Field(None, description="The notes that go, when both have some.")
    approved: int = Field(0, description="Messages the person said yes to that need a new yes.")


class SameOrganizationJoin(BaseModel):
    """The person's own word that `goes` is a second entry for `stays`, at the versions the preview gave."""

    model_config = ConfigDict(extra="forbid")

    stays: str
    goes: str
    stays_version: int
    goes_version: int


class SameOrganizationJoined(BaseModel):
    changeset: str = Field(description="What Undo takes back.")
    organization: str = Field(description="The one that stands.")
    name: str


class TeamView(BaseModel):
    """A team and the people in it: those it lists and those whose own record names it."""

    id: str
    name: str
    people: list[str] = Field(description="The ids of the people in the team, by name.")


class TeamMemberIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    person: str = Field(min_length=1, description="The id of the person to put on the team or take off it.")


class RoleIO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120, description="What the part is, in plain words.")
    note: str | None = Field(None, max_length=400, description="Something true of this part only.")


class ImportantDateView(ImportantDateIO):
    next_on: str | None = Field(None, description="The next day it falls on, as YYYY-MM-DD.")


class MembershipFields(BaseModel):
    """What a person is on one side: the fields a membership holds."""

    model_config = ConfigDict(extra="forbid")
    roles: list[RoleIO] | None = Field(None, description="The parts they play on this side.")
    org: str | None = Field(None, description="The id of the organization they are with on this side.")
    team: str | None = Field(None, description="The id of the team they belong to on this side.")
    stance: Literal["manage", "alongside", "report_to", "watch"] | None = Field(
        None, description="Who they are to the person on this side."
    )
    why_they_matter: str | None = Field(None, description="Why they matter to the work on this side.")
    track_only: bool | None = Field(None, description="True when on this side they are only observed.")
    dates: list[ImportantDateIO] | None = Field(
        None, description="Named dates in their life, such as a birthday: on the personal side only."
    )


class MembershipEdit(MembershipFields):
    """A change to what a person is on one side. `relation` is how they relate to the person, kept on the person and
    changed only from the personal side."""

    relation: str | None = Field(
        None, description="How they relate to the person, in plain words ('my daughter'): personal side only."
    )
    read_version: int | None = Field(
        None,
        ge=1,
        description="The version of the person that was read: a field changed since is refused, and one changed "
        "elsewhere on them is kept. Left out, nothing is refused.",
    )


class MembershipJoinIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    person: str = Field(min_length=1, description="The id of the saved person to add to the side.")
    fields: MembershipFields = Field(default_factory=MembershipFields)


class SidePerson(BaseModel):
    """One person as a side sees them: their shared name and contact, and that side's membership only."""

    id: str
    version: int = Field(description="The version of the person's record as read; sent back with a change.")
    name: str
    roles: list[RoleIO] = []
    stance: Literal["manage", "alongside", "report_to", "watch"] | None = None
    org: str | None = None
    org_name: str | None = None
    team: str | None = None
    team_name: str | None = None
    why_they_matter: str | None = None
    track_only: bool = False
    since: str | None = None
    dates: list[ImportantDateView] = []
    relation: str | None = Field(
        None, description="How they relate to the person, in plain words; filled on the personal side only."
    )


class PersonMembershipView(BaseModel):
    """One side a person is on, as their own page shows it: the side and that side's membership."""

    side: str
    side_name: str
    person: SidePerson


class PersonMemberships(BaseModel):
    person: str
    sides: list[PersonMembershipView]


class SidePersonOption(BaseModel):
    id: str
    name: str


class SideHolidayView(BaseModel):
    name: str = Field(description="What the side's choice is kept under: the holiday's first name on the calendar.")
    label: str = Field(description="The holiday's name for a reader.")
    observed: bool = Field(description="Whether the side takes it off.")
    chosen: bool = Field(
        description="True when the person chose this for the side; false when it follows the workspace's calendar."
    )


class SideHolidays(BaseModel):
    side: str
    personal: bool = Field(
        False, description="The person's own personal side, which keeps the workspace's calendar as it is."
    )
    calendar: str = Field(
        description="The workspace's holiday calendar the side's holidays come from (a language tag)."
    )
    holidays: list[SideHolidayView]
    read_version: int = Field(description="The side record's version, sent back with a change.")


class SideHolidayIn(BaseModel):
    observed: bool | None = Field(
        description="True takes the holiday off on this side, false works it, null follows the workspace's calendar."
    )
    read_version: int = Field(ge=1, description="The side record's version the change was made from.")


class SidePeople(BaseModel):
    side: str
    personal: bool = Field(
        False, description="The person's own personal side: the only side that keeps named dates, such as birthdays."
    )
    people: list[SidePerson]
    addable: list[SidePersonOption] = Field(
        default_factory=list, description="Saved people not yet on this side, for the list that adds one."
    )


class OrganizationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1)
    aliases: list[str] = []
    notes: str | None = None
    side: str | None = Field(None, description="The side (the id of its top project) it belongs to; none for no side.")
    distinct: bool = Field(
        False,
        description='The person\'s answer to "Another organization is called this. Is this a different one?": true '
        "saves it as another organization of the same name.",
    )


class OrganizationPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    read_version: int | None = Field(
        None,
        ge=1,
        description="The version the change was made from (`version` as read): a detail sent that changed since is "
        "refused, and one not sent stays as it is now.",
    )
    name: str | None = Field(None, min_length=1)
    aliases: list[str] | None = None
    notes: str | None = None
    distinct: bool = Field(
        False, description="The person's answer that a name another organization has is a different one."
    )


class ProjectView(BaseModel):
    id: str
    version: int = Field(description="The version of the project's record as read; sent back with a change.")
    name: str
    aliases: list[str] = Field(
        default_factory=list, description="Other forms it is called by: another name, a code or a ticket-key prefix."
    )
    group: str | None
    status: str | None
    phase: str | None
    priority: str | None = None
    target: str | None
    owner: str | None
    owner_name: str | None
    summary: str | None
    parent: str | None = Field(None, description="The project this one belongs to.")
    language: str = Field("en-US", description="The language work on it is written in, its own or inherited.")
    language_own: bool = Field(False, description="Whether the language is set on this project rather than inherited.")
    role: Literal["run", "design", "watch"] = Field(
        "run", description="The person's part in the project; a project with no role for them is one they run."
    )
    content_levels: list[str] = Field(default_factory=list)
    budget_usd: float | None = None
    spent_usd: float = Field(0.0, description="What AI work on it and everything in it has cost.")
    open_actions: int = 0
    open_questions: int = 0
    last_change: str | None = Field(None, description="When the project record last changed.")
    completed: bool = Field(
        False,
        description="Its status means finished (done), or is the one the settings name: it is listed under Completed, "
        "not removed.",
    )
    status_tone: Literal["ok", "warn", "danger", "neutral"] | None = Field(
        None, description="How its status is colored, from the status list; plain when none."
    )
    status_meaning: Literal["not_started", "open", "at_risk", "blocked", "done"] | None = Field(
        None, description="What its status means, from the status list; empty when it has none."
    )
    status_rank: int | None = Field(
        None,
        description="How urgent its status is by its meaning (0 first): at risk, blocked, open, not started, none, "
        "done.",
    )
    no_end: bool = Field(False, description="The personal project or an area: ongoing, so it has no target day.")
    overdue_actions: int = Field(0, description="Its open to-dos that are past their day.")
    quiet_weeks: int | None = Field(
        None,
        description="Whole weeks since the project last changed, once that reaches `workspace.project.quiet_weeks`; "
        "none before.",
    )
    target_passed: bool = Field(False, description="Its target day is behind it.")
    status_disagrees: bool = Field(
        False,
        description="Its status says all is well (open or not started) while the app sees overdue to-dos, no change "
        "for `workspace.project.quiet_weeks` weeks or more, or a target day that has passed.",
    )
    side: bool = Field(
        False,
        description="Personal or another side: a group that holds projects, never a project itself. A screen lists "
        "its projects under it, and shows only its name, other names and description.",
    )


class NoteView(BaseModel):
    id: str
    text: str
    project: str | None
    project_name: str | None
    side_name: str | None = Field(
        None,
        description="The side it is filed on directly, when it is in a side and in no project of it; its project "
        "name is then empty.",
    )
    created_at: str | None = Field(None, description="When the note was filed, from the first record of it.")
    trust: Literal["trusted", "untrusted"]
    words: WhoseWords | None = Field(None, description="For a note kept from an input: whose words that input holds.")


class UnfiledItem(BaseModel):
    kind: Literal["note", "action", "question", "fact"]
    id: str
    version: int
    text: str = Field(
        description="The item in one line: a note's or fact's words, an action's text, a question's title."
    )
    created_at: str | None = Field(None, description="When the assistant filed it.")
    trust: Literal["trusted", "untrusted"] = "trusted"


class UnfiledView(BaseModel):
    """What the assistant filed under no project (design 7.14), newest first. `count` is the length of `items`, so the
    screen never shows a zero: it shows nothing when there is none."""

    count: int
    items: list[UnfiledItem]


class UnfiledRef(BaseModel):
    kind: Literal["note", "action", "question", "fact"]
    id: str
    read_version: int | None = Field(
        None,
        description="The version of the item the person was looking at; the filing is refused if it changed since. "
        "Left out, the current version is used.",
    )


class UnfiledFile(BaseModel):
    project: str = Field(description="The project to file them under, from GET /api/projects.")
    items: list[UnfiledRef] = Field(min_length=1)


class FilingItem(BaseModel):
    kind: Literal["note", "action", "question", "fact"]
    id: str
    version: int
    text: str = Field(description="The item in one line.")


class FilingSide(BaseModel):
    """A side an item could move to."""

    side: str = Field(description="The id of the side's top project.")
    name: str = Field(description="The side's name.")


class FilingQuestion(BaseModel):
    """The question for a set of sides (design 6.32): the items that wait under Personal (or sit beside another side on
    the rules' guess, `kept_under`) and could be on any of them.
    Each item is in one question only; with several `sides` the person picks where they go, and the pick starts on
    `side`."""

    side: str = Field(description="The id of the side's top project the choice starts on: the first of `sides`.")
    name: str = Field(description="The name of the side the choice starts on.")
    sides: list[FilingSide] = Field(description="The sides the items could move to, in the person's order.")
    items: list[FilingItem]
    kept_under: FilingSide | None = Field(
        None,
        description="For items the rules filed beside this side on a guess (not under Personal): the side they sit on "
        "now, which Keep leaves them on, and Personal is among `sides`; none for items under Personal.",
    )


class FilingQuestions(BaseModel):
    """The grouped questions of which side unsure items belong to: each unsure item in one question, with a choice of
    the sides it could be on, at most once a day for a set of sides."""

    questions: list[FilingQuestion]


class FilingMove(BaseModel):
    side: str = Field(description="The side's top project, from GET /api/filing/questions.")
    items: list[UnfiledRef] = Field(min_length=1)
    keep: list[UnfiledRef] = Field(
        default_factory=list,
        description="For a move: the other items the question held, which the person unticked. They stay where they "
        "are and are not asked about again; one Undo of the move takes that back with it.",
    )


class FilingMoved(BaseModel):
    """What a move did: `changeset` is what Undo takes, `count` how many items moved and `rule` the standing rule it
    added, in use at once and taken back by the same Undo, when the same sender's items were moved a second time."""

    changeset: str
    count: int
    rule: str | None = None
    kept: int = Field(
        0, description="How many of the question's other items were kept where they are in the same step."
    )


class WhoseItem(BaseModel):
    kind: Literal["note", "action", "question", "fact"]
    id: str
    text: str


class WhoseCandidate(BaseModel):
    person: str
    name: str
    why: Literal["name", "first_name", "address", "domain", "mentioned"] = Field(
        description="Why it may be them: they have the name, their first name fits, the address holds their name, they "
        "write from the same domain, or the words mention them."
    )


class WhoseQuestion(BaseModel):
    """One question about where something came from (design 6.7): `new` asks which side someone is on whom the message
    names and nobody on file could be, `who` whom it is from, `side` which side `person` is on, `sender` which side
    mail from this address is for, `item` which side these items are for."""

    key: str
    about: Literal["new", "who", "side", "sender", "item"]
    name: str = Field("", description="The sender as the message names them, else their address; empty for none.")
    address: str = ""
    person: str | None = None
    person_name: str | None = None
    forged: bool = Field(
        False, description="The mail service found the sender isn't who it says: the answer files these items only."
    )
    items: list[WhoseItem] = Field(description="What the answer settles.")
    candidates: list[WhoseCandidate] = Field(description="For `who`: the people on file it may be, likeliest first.")


class WhoseQuestions(BaseModel):
    """The questions that wait, and the sides to answer with, the person's own life first."""

    questions: list[WhoseQuestion]
    sides: list[FilingSide]


class WhoseAnswer(BaseModel):
    """An answer. For `who`: `person` on file, `name` for someone new, or `business` with one side; the side may be
    said in the same answer. For `new` the same, and `sides` alone adds the person the question names. For the
    others: `sides`, more than one only for a person."""

    key: str
    person: str | None = None
    name: str | None = Field(None, max_length=200)
    business: bool = False
    sides: list[str] = Field(default_factory=list)
    distinct: bool | None = Field(None, description="`name` is someone else than whoever on file has it.")


class SamePersonAsk(BaseModel):
    """Whether two entries, or a sender and an entry, are one person (design 6.11): `person` is the entry that would
    stay, `other` the second entry. For a sender `other` is none, and `name` and `address` are what their mail shows."""

    key: str
    person: str
    person_name: str
    other: str | None = None
    name: str = Field(description="The second entry's name, or the name the sender writes under.")
    address: str = ""
    why: Literal["name", "address", "fits"] = Field(
        description="Why it is asked: they have the same name, share a way to be reached, or an address of one holds "
        "the other's first name and surname."
    )
    shared: str = Field(description="The name or the address the two share.")


class SamePersonAsks(BaseModel):
    questions: list[SamePersonAsk]


class SamePersonAnswer(BaseModel):
    """`same` yes makes one entry, or puts the sender's address on the entry there is; no is never asked again.
    `keep` is the entry that stays when it isn't the one offered."""

    key: str
    same: bool
    keep: str | None = None


class SamePersonAnswered(BaseModel):
    changeset: str = Field(description="What Undo takes back.")
    person: str = Field(description="The entry that stands; for a sender who is someone else, the entry added.")
    person_name: str


class SamePersonLost(BaseModel):
    """A detail both entries have: the one that stays and the one that goes."""

    field: str
    side: str | None = Field(None, description="The name of the side the detail is about, when it is about one.")
    kept: str
    lost: str


class SamePersonMoves(BaseModel):
    kind: str
    count: int


class SamePersonPreview(BaseModel):
    """What joining two entries would do, before anything changes. `problem` says why it can't be done."""

    person: str
    person_name: str
    other: str
    other_name: str
    read_version: int
    other_read_version: int
    problem: str | None = None
    moves: list[SamePersonMoves] = Field(
        default_factory=list, description="How many records of each kind name the second entry, the most first."
    )
    reach: list[str] = Field(default_factory=list, description="The ways to reach them the first entry gets.")
    names: list[str] = Field(default_factory=list, description="The other names the first entry gets.")
    sides: list[str] = Field(default_factory=list, description="The names of the sides the first entry gets.")
    lost: list[SamePersonLost] = Field(default_factory=list)
    rules: list[str] = Field(default_factory=list, description="The sorting rules that name the second entry.")
    approved: int = Field(0, description="Messages the person said yes to that need a new yes.")
    into_you: bool = Field(False, description="The entry that stays is the person's own.")


class SamePersonJoin(BaseModel):
    """The person's own word that `other` is a second entry for `person`, at the versions the preview gave."""

    person: str
    other: str
    read_version: int
    other_read_version: int


class WhoseAnswered(BaseModel):
    """What the answer did: `changeset` is what Undo takes back, all of it in one step."""

    changeset: str
    person_name: str | None = None
    count: int = Field(description="How many waiting items it filed.")
    side: str | None = Field(None, description="The name of the side they went to.")


class WhoseWrong(BaseModel):
    """ "That's wrong" on an item filed from an answer."""

    kind: Literal["note", "action", "question", "fact"]
    id: str


class FilingWrongSide(BaseModel):
    """ "Wrong side?" on an item the assistant filed by its own judgment."""

    kind: Literal["note", "action", "question", "fact"]
    id: str
    side: str = Field(description="The side's top project, from `filed.move_options` of the item.")
    read_version: int | None = Field(None, description="The version the person saw.")
    with_message: bool = Field(
        False, description="Also move the other open items from the same message or thread that sit on its side."
    )
    project: str | None = Field(
        None, description="A project of that side to move it to, when the person takes `filed.suggested`."
    )


class FilingWronged(BaseModel):
    """What "Wrong side?" did: `changeset` is what Undo takes, `count` how many items moved, `lesson` the describing
    lesson recorded (active at once, shown in Handled for you with "That's wrong"), none when the sender isn't known."""

    changeset: str
    count: int
    lesson: str | None = None


class FilingKept(BaseModel):
    signal: str


class ProjectIn(BaseModel):
    name: str = Field(min_length=1)
    aliases: list[str] = Field(default_factory=list, description="Other forms it is called by.")
    group: str | None = Field(None, description="From the project-group list.")
    status: str | None = Field(None, description="From the project-status list.")
    phase: str | None = Field(None, description="From the project-phase list.")
    priority: str | None = Field(None, description="From the project-priority list.")
    target: str | None = Field(None, description="A date, YYYY-MM-DD.")
    owner: str | None = None
    summary: str | None = None
    parent: str | None = None
    language: str | None = Field(None, description="A language tag such as en-US; unset to inherit.")
    budget_usd: float | None = Field(None, ge=0)
    content_levels: list[str] = Field(default_factory=list)


class ProjectPatch(BaseModel):
    read_version: int | None = Field(
        None,
        ge=1,
        description="The version the change was made from (`version` as read): a detail sent that changed since is "
        "refused, and one not sent stays as it is now.",
    )
    name: str | None = Field(None, min_length=1)
    aliases: list[str] | None = Field(None, description="Other forms it is called by; replaces the list.")
    parent: str | None = None
    language: str | None = Field(None, description="A language tag such as en-US; null to inherit.")
    budget_usd: float | None = Field(None, ge=0, description="null for no cap.")
    content_levels: list[str] | None = Field(
        None, description="Content levels its material carries, from the AI settings; the person's choice."
    )
    group: str | None = None
    status: str | None = None
    phase: str | None = None
    priority: str | None = None
    target: str | None = None
    owner: str | None = None
    summary: str | None = None


class ProjectRoleIn(BaseModel):
    """The person's own part in a project."""

    model_config = ConfigDict(extra="forbid")
    role: Literal["run", "design", "watch"] = Field(description="run, design or watch.")


class SideRemoveIn(BaseModel):
    """Remove a side after setup: what happens to the projects and to-dos filed under it."""

    model_config = ConfigDict(extra="forbid")
    where: Literal["personal", "end"] = Field(
        description="personal: its projects and to-dos move to Personal. end: they end with it."
    )
    organization: Literal["keep", "remove"] = Field(
        "keep",
        description="What happens to the organization the side made: keep it (the default), or remove it with the "
        "side, which is refused while other people work for it.",
    )


class Created(BaseModel):
    id: str


class BackupTarget(BaseModel):
    label: str | None
    last_success: str | None
    last_error: ScreenText | None


class SessionOpened(BaseModel):
    session: str = Field(
        description="A sign-in for this browser, kept in the page's own storage and sent as a bearer header, "
        "never as a cookie."
    )


class NoticesView(BaseModel):
    """The third-party notices of this copy of the app (`engine/notices.py`): plain text, shown as text."""

    text: str


class RuntimeConfig(BaseModel):
    base_path: str
    api_base: str
    assistant_name: str
    assistant_named: bool = Field(
        True,
        description="The assistant has a name to show (the default or the person's own); false when blank.",
    )
    workspace_name: str
    version: str
    build_number: int | None = Field(
        None,
        description="The installer build's number, stamped when it was built; none for a copy run from source.",
    )
    build_commit: str | None = Field(
        None, description="The commit the installer build was made from; none for a source run."
    )
    build_maker: str | None = Field(
        None, description="Who made the installer build, stamped when it was built; none for a copy run from source."
    )
    pm: str | None
    narrow_below_px: int
    toast_seconds: float
    toast_undo_seconds: float = Field(
        10,
        description="How long a message with Undo stays on screen in seconds; zero keeps it until closed "
        "(ui.toast_undo_seconds).",
    )
    request_timeout_seconds: int
    long_request_timeout_seconds: int
    title_words: int = Field(12, description="The most words a row's title holds before it is cut (ui.title_words).")
    twin_window_minutes: int = Field(
        10,
        description="How close in time the same change read from two accounts must be to show as one row naming both "
        "(ui.twin_window_minutes); zero shows each on its own.",
    )
    list_rows: int = Field(25, description="How many rows a page of a long list shows (ui.list_rows).")
    rail_rows: int = Field(
        3, description="The rows each card of Today's side column shows before Show more (ui.today.rail_rows)."
    )
    heavy_day_from: int = Field(
        30, description="From this many things that need the person Today is a heavy day (ui.today.heavy_day_from)."
    )
    group_rows: int = Field(
        5, description="On a heavy day, the lines each group of Today shows before Show more (ui.today.group_rows)."
    )
    short_wait_minutes: int = Field(
        5,
        description="A wait shorter than this many minutes is said in words, a longer one by the time of day "
        "(ui.short_wait_minutes).",
    )
    time_format: Literal["auto", "12h", "24h"] = Field(
        "auto",
        description="How times of day are written: by the language, or on the 12 or 24-hour clock (ui.time_format).",
    )
    time_step: int = Field(15, description="The minutes between the times a time box lists (ui.time_step).")
    shortcuts: dict[str, str]
    wording: dict[str, str]
    demo: bool = Field(False, description="The workspace holds made-up example data; every screen says so.")
    instance: str | None = Field(
        None, description="Changes every time the app starts, so a screen can tell it restarted."
    )
    feedback_to: str | None = Field(None, description="Where the feedback button writes its email, if anywhere.")
    report_enabled: bool = Field(False, description="Report a problem has an address to send to, so Help offers it.")
    brand_color: str | None = Field(None, description="The accent color as #rrggbb; none uses the app's own.")
    logo: bool = Field(False, description="The workspace has a logo, served at the API's brand/logo address.")
    theme: Literal["system", "light", "dark"] = Field("system", description="The workspace's default theme.")
    density: Literal["comfortable", "compact"] = Field("comfortable", description="The workspace's default density.")
    text_size: Literal["normal", "larger", "largest"] = Field(
        "normal", description="The workspace's default text size in the installed app's window."
    )
    timezone: str = Field(
        "UTC",
        description="The person's time zone (workspace.user.timezone), an IANA name: the screens write every time of "
        "day "
        "on that clock, whatever the computer showing them is set to.",
    )
    browser_notices: bool = Field(
        False,
        description="Notices are on and shown by this computer's browser (ui.notifications): only then does the open "
        "screen ask what waits for one.",
    )
    language: str = Field(
        "en-US",
        description="The workspace's language tag (workspace.language): the screens write numbers and amounts of money "
        "in its number format.",
    )
    walkthrough_may_open: bool = Field(
        False,
        description="The walkthrough may still open by itself (not closed or finished, not a sandbox): the first "
        "screen waits for setup to be read before drawing Today, so a new workspace opens on the welcome with nothing "
        "before it.",
    )


class PluginStatusView(BaseModel):
    name: str
    state: str
    version: str | None = None
    reason: ScreenText | None = None
    tools: dict[str, ScreenText] = Field(default_factory=dict, description="Each declared program and what was found.")
    notes: list[ScreenText] = Field(default_factory=list, description="What the person should know, though it loaded.")


class RecordReference(BaseModel):
    kind: str
    id: str


class StageLabel(BaseModel):
    id: str
    label: str


class StageCheckView(BaseModel):
    id: str
    passed: bool
    reason: ScreenText


class StageView(BaseModel):
    record: RecordReference
    title: str
    version: int
    current: str | None
    current_label: str | None
    next: StageLabel | None
    stages: list[StageLabel]
    checks: list[StageCheckView]
    ready: bool
    project: str | None = Field(None, description="The name of the item's first project, when it has one.")
    side_name: str | None = Field(
        None, description="The side the item's first project field names, when that is a side and no project."
    )
    owners: list[str] = Field(default_factory=list, description="The item's owners, in the workspace's owner format.")
    due: str | None = Field(None, description="The item's due date, when it has one.")


class StageHistoryEntry(BaseModel):
    sequence: int
    at: str
    from_stage: str | None
    to_stage: str | None
    version: int
    actor: str
    op: str
    changeset: str | None
    request: str | None
    source: dict[str, Any] | None


class RecordRefName(BaseModel):
    kind: str
    id: str
    name: str
    removed: bool = Field(
        False,
        description="The record this names has been deleted (a reference that doesn't block deleting keeps the id): "
        "the screen says it was removed, and `name` is empty.",
    )


class FiledMove(BaseModel):
    """A side an item can move to: the id of its top project and its name."""

    project: str
    name: str


class FiledSuggested(BaseModel):
    """A project an item seems to belong to, and the side it is on."""

    project: str
    name: str
    side: str


class FiledView(BaseModel):
    """Why the assistant filed an item under a project when words or a mail domain did (design 6.32): `by` is the
    signal (`sender`: the person's word on where this sender's mail goes, `word` the address; `thread`: the rest of
    its conversation is there; `source`: the watched source it was read from, `word` its label; `domain`: the sender's
    mail domain;
    `alias`, `name`: a project's alias or name; `word`: a configured side word; `message`: the message it came from is
    about the project, `word` being what it called it; `judgment`: the assistant's own
    placing, no rule named anything, with `side_name` the side it is on) and `word` what matched, under
    `project_name`; `side_name` is that name again when the project is a side (a group, not a project), so it reads
    "filed in <side>, not in a project". `move_options` lists every other side it can move to (Personal first), each
    by its top project and name; `move_to` and `move_to_name` name the one when there is exactly one (a one-click
    move) and are empty when there are several, which the person picks from. The item moves to a side in one step:
    POST /api/records/edit with `{field: id}` (a list for `projects`) and `read_version` set to `version`. Absent once
    the item is anywhere else."""

    by: Literal["sender", "thread", "source", "domain", "alias", "name", "word", "judgment", "message"]
    word: str | None = None
    project: str
    project_name: str
    side_name: str | None = Field(
        None, description="The same name when the project is a side, a group rather than a project."
    )
    move_to: str | None = None
    move_to_name: str | None = None
    move_options: list[FiledMove] = Field(default_factory=list)
    field: Literal["project", "projects"]
    version: int
    same_message: int = Field(
        0,
        description="For `by` judgment or message: how many other open items from the same message or thread sit on "
        'the same side, which "Wrong side?" can move with it.',
    )
    suggested: FiledSuggested | None = Field(
        None,
        description="The project on another side its message seems to be about, to move it to with one step "
        "(`filing/wrong-side` with its `side` and `project`).",
    )


class RecordDetail(BaseModel):
    """One field of a record, with any references in it resolved to names."""

    field: str
    value: Any
    type: Literal["date", "number", "bool", "enum", "list", "map", "text"]
    refs: list[RecordRefName] = Field(default_factory=list)


class OpenAction(BaseModel):
    id: str
    text: str
    due: str | None = None
    owners: list[str] = Field(default_factory=list, description="The owners, written in the workspace's owner format.")
    project: str | None = None
    project_name: str | None = None
    side_name: str | None = Field(
        None, description="The side it is filed on directly, when it is in a side and in no project of it."
    )
    origin: Origin | None = Field(None, description="Where the action came from, for its link.")
    series: str | None = Field(None, description="The series of meetings it is for, when it is on one.")
    series_title: str | None = None
    meeting_on: str | None = Field(
        None, description='The day of the meeting it sits on (YYYY-MM-DD), for "for Thursday\'s print sync".'
    )


class OpenQuestion(BaseModel):
    id: str
    title: str
    to: str | None = None
    to_name: str | None = None
    status: str | None = None
    unsent: Literal["waits", "never"] | None = Field(
        None,
        description="For a question to someone else that hasn't gone out, as in `OpMeta.unsent`.",
    )
    kind: str | None = None
    origin: Origin | None = Field(None, description="Where the question came from, for its link.")
    series: str | None = None
    series_title: str | None = None
    meeting_on: str | None = None


class CompletedAction(BaseModel):
    """Finished work: credited to who did it, with who said it was done (a nudge is never completion)."""

    id: str
    text: str
    project: str | None = None
    project_name: str | None = None
    side_name: str | None = Field(
        None, description="The side it is filed on directly, when it is in a side and in no project of it."
    )
    done_by: list[str] = Field(default_factory=list, description="Names of the people who did the work.")
    reported_by: str | None = Field(None, description="Name of the person who said it was done.")
    done_on: str | None = Field(None, description="The day it was closed, YYYY-MM-DD.")


class FactLine(BaseModel):
    """A fact recorded about a record, for the record's page: the statement, the day it held as of, and whether it is
    one of the facts that matter most."""

    id: str
    text: str
    as_of: str | None = Field(None, description="The day it was true as of, YYYY-MM-DD.")
    key: bool = False
    said_by: str | None = Field(
        None, description="Who said it, by name, when it is one person's claim; the line keeps whose word it is."
    )
    by_you: bool | None = Field(
        None, description="It is the person's own word, so the line says 'You said', never a name."
    )


class FactSource(BaseModel):
    """Who a fact rests on and where it came from, for the label in its meta line (never part of copied or published
    text). `basis` is person (the person said it), said (someone else did: `by`, reported by `reported_by` when another
    person's input carried it) or inferred (the assistant worked it out, so it feeds the record only until the person
    confirms it); null for a fact recorded before this was kept."""

    basis: Literal["person", "inferred", "said"] | None = None
    by: str | None = Field(None, description="Name of the person who said it, when someone else did.")
    reported_by: str | None = Field(None, description="Name of the person whose input carried what was said.")
    kind: Literal["email", "calendar", "change", "note", "pasted"] | None = Field(
        None, description="The kind of input it came from, never the input's own title."
    )
    sender: str | None = Field(None, description="Name of the person whose input it was, when that is known.")
    by_you: bool | None = Field(
        None, description="It is the person's own word, so the line says 'You said', never a name."
    )
    from_you: bool | None = Field(None, description="The input it came from was the person's own (mail they sent).")
    on: str | None = Field(None, description="The day it was confirmed, true as of, or filed, YYYY-MM-DD.")
    title: str | None = Field(
        None, description="The input's own short name (a message's subject), for a short label in the facts list."
    )
    origin: Origin | None = Field(None, description="Where it came from, for the link that is the label.")


class ActivityDetail(BaseModel):
    """A part of a change that is said in words of its own instead of by the field that holds it."""

    did: Literal["put_on", "taken_off", "added", "removed", "changed"] = Field(
        description="`put_on` and `taken_off` name a side; the others a contact detail."
    )
    side: str | None = Field(None, description="The name of the side someone was put on or taken off.")
    what: Literal["email", "phone", "contact"] | None = Field(None, description="The kind of contact detail.")
    many: bool = Field(False, description="Whether it was more than one.")


class ActivityEntry(BaseModel):
    """One change to the record, or to something open with it."""

    at: str
    kind: str
    id: str
    name: str
    op: str
    fields: list[str] = Field(
        default_factory=list,
        description="Every field the change wrote, in the order it wrote them. One that only says how another is known "
        "is left out beside it.",
    )
    made: Literal["added", "setup"] | None = Field(
        None,
        description="Set when the entry is the record being made, with every value written in that change folded in "
        "(then it names no field): added by the person, or by the workspace's own setup.",
    )
    details: list[ActivityDetail] = Field(
        default_factory=list, description="What the change did that is said in words of its own, besides `fields`."
    )
    actor: str
    by_assistant: bool = Field(
        description="False only for what the person pressed, typed or asked for. What the assistant made from a "
        "message the person sent is the assistant's, and `from_yours` says what it read."
    )
    from_yours: Literal["email", "calendar"] | None = Field(
        None, description="The kind of the person's own input the assistant made the change from by itself."
    )
    moved_again: int | None = Field(
        None,
        description="For a second or later move of the same date within the configured days: how many times the date "
        "has moved in that run (2 for the second). A first move isn't an entry at all.",
    )
    moved_since: str | None = Field(None, description="For a move that moved again: the day the run of moves began.")
    unsent: Literal["waits", "never"] | None = Field(
        None,
        description="For the making of a question to someone else that hasn't gone out, as in `OpMeta.unsent`.",
    )


class SeriesMeeting(BaseModel):
    """One meeting of a series: its calendar entry, when it starts (as written) and its day in the person's zone."""

    id: str
    title: str
    start: str
    on: str | None = Field(None, description="The day it falls on, YYYY-MM-DD.")


class SeriesItem(BaseModel):
    kind: Literal["action", "question"]
    id: str
    text: str = Field(description="An action's words or a question's title.")
    status: str | None = None
    due: str | None = None
    rolled_from: SeriesMeeting | None = Field(
        None, description="The meeting the item sat on before it moved to this one, when it moved."
    )


class SeriesMovedItem(BaseModel):
    kind: Literal["action", "question"]
    id: str
    text: str
    status: str | None = None
    to: SeriesMeeting | None = Field(None, description="The meeting it moved to.")


class SeriesPersonGroup(BaseModel):
    person: str | None = Field(None, description="The person the items are with; null when it is not known.")
    name: str | None = None
    is_pm: bool = Field(description='The person themselves, listed last and shown as "You".')
    items: list[SeriesItem]


class SeriesNext(SeriesMeeting):
    open: int = Field(description="How many open items sit on it.")
    groups: list[SeriesPersonGroup]


class SeriesPast(SeriesMeeting):
    settled: list[SeriesMovedItem]
    moved: list[SeriesMovedItem]


class SeriesRegular(BaseModel):
    """Someone who is on most of a series' meetings (design 7.14, answer 30)."""

    person: str
    name: str
    meetings: int = Field(description="How many of the meetings with a known guest list they are on.")
    of: int = Field(description="How many of the series' meetings have a known guest list.")


class SeriesPageView(BaseModel):
    """A series' page (design 7.14): the next meeting's open items by person, then the meetings that passed."""

    id: str
    title: str
    repeats: str | None = Field(None, description="How often it repeats, in the person's own words.")
    project: str | None = None
    project_name: str | None = None
    usually_with: list[SeriesRegular] = Field(
        default_factory=list,
        description="The people who are on most of its meetings, from the guest lists the calendar gave, resolved to "
        "people the workspace knows; empty when too few meetings have a guest list.",
    )
    next: SeriesNext | None = Field(None, description="The next meeting; null when none is scheduled.")
    past: list[SeriesPast] = Field(description="Meetings that passed, newest first.")
    open_without_next: int = Field(0, description="Open items waiting when no later meeting exists.")
    agenda: list[AgendaLine] = Field(
        default_factory=list,
        description="What is to be taken up at its meetings: the series' own agenda items, then those of its next "
        "meeting.",
    )


class KnowsInput(BaseModel):
    id: str
    title: str = Field(description="The input's short name.")
    received_at: datetime


class KnowsSource(BaseModel):
    """One place a project's inputs come from, with how many it gave and the latest. A watched source has its own
    `label`; any other input is grouped by the `kind` of way it arrived."""

    key: str
    label: str | None = Field(None, description="A watched source's name as set up.")
    kind: str | None = Field(
        None, description="How the input arrived (pasted, email and so on), for inputs not watched."
    )
    inputs: int = Field(description="How many inputs it gave about the project.")
    last: KnowsInput


class KnowsFact(BaseModel):
    id: str
    version: int
    text: str = Field(description="The fact as a statement, without its source.")
    key: bool = Field(description="One of the facts that matter most.")
    on: str | None = Field(None, description="For a fact about a day: that day, YYYY-MM-DD.")
    on_kind: str | None = Field(
        None,
        description="What kind of day it is: started or finished for the project's own days; else deadline, renewal, "
        "expiry, warranty or bill.",
    )
    source: FactSource


class KnowsTerm(BaseModel):
    id: str
    term: str
    meaning: str
    confidence: Literal["confirmed", "assumed", "unknown"]


class KnowsRouting(BaseModel):
    id: str
    topic: str
    who: str = Field(description="The person's or team's name.")
    negative: bool = Field(description="True when they don't answer it.")
    look_up: str | None = Field(None, description="Where to look it up instead, in plain words.")


class KnowsQuestion(BaseModel):
    id: str
    title: str
    to: str
    to_name: str
    status: Literal["open", "sent"]
    unsent: Literal["waits", "never"] | None = Field(
        None,
        description="For a question to someone else that hasn't gone out, as in `OpMeta.unsent`.",
    )
    asked_on: str = Field("", description="The day it was asked, or written when it hasn't gone out, as YYYY-MM-DD.")


class KnowsUnknown(BaseModel):
    """Something about the project nobody has said: one of its own blank fields (`field`) or a term with no meaning
    yet (`term`, and the `entry` that holds it), with the question already asked for it when there is one."""

    kind: Literal["field", "term"]
    field: Literal["status", "phase", "target", "owner", "summary"] | None = None
    term: str | None = None
    entry: str | None = None
    question: KnowsQuestion | None = Field(None, description="The open question that asks about it, if one does.")


class AreaKeep(BaseModel):
    offer: str = Field(min_length=1, description="The id of the offered area (the line's `subject`).")
    name: str | None = Field(
        None, description="The name the person chose for the area; the offered name (the line's `text`) when empty."
    )
    side: str | None = Field(
        None, description="The side it goes on, one of the line's `choices` when it has some; Personal otherwise."
    )


class AreaKept(BaseModel):
    """What keeping an offered area did: the area it started, and the two changes (filing, then starting) that Undo
    takes back in that order."""

    project: str
    filed: str
    started: str


class AreaDismiss(BaseModel):
    offer: str = Field(min_length=1, description="The id of the offered area (the line's `subject`).")


class AreaDismissed(BaseModel):
    """What turning an offered area down did: the one change that Undo takes back, and how many messages it set aside
    (Undo brings those back too)."""

    changeset: str
    mail: int = 0


class ProjectReader(BaseModel):
    account: str = Field(description="The account's short name.")
    name: str = Field(description="The name the person gave the account, as it is shown.")
    leaves: bool = Field(description="Whether reading the material sends it away from this computer to reach it.")
    unknown: bool = Field(
        False, description="Where its model runs isn't known: it counts as leaving, and the screen says it may send it."
    )


class ReaderChoice(BaseModel):
    """An account the picker on an area's page offers: whether it may read the area now, whether reading sends the
    material away from this computer, and `locked` when it can't be ticked (`parent`: a level the project above carries
    keeps it out)."""

    account: str = Field(description="The account's short name.")
    name: str = Field(description="The name the person gave the account, as it is shown.")
    reads: bool = Field(description="Whether it may read the area's material now.")
    leaves: bool = Field(description="Whether reading sends the material away from this computer to reach it.")
    locked: Literal["parent"] | None = Field(None, description="Why it can't be ticked, when it can't.")
    unknown: bool = Field(
        False, description="Where its model runs isn't known: it counts as leaving, and the screen says it may send it."
    )


class AreaReaderIn(BaseModel):
    """POST /api/projects/{id}/readers: one account the person ticked or unticked on the area's page. Who else reads
    the area is worked out from the state as it is, never from what the page showed."""

    model_config = ConfigDict(extra="forbid")

    account: str = Field(description="The account's short name.")
    may_read: bool = Field(description="Whether it may read the area.")


class ProjectReading(BaseModel):
    """Who may read a project's material (design 6.32): `state` is none (no account may), local (each that may runs
    on this computer) or away (at least one sends what it reads away from this computer). `levels` are the content
    levels the material carries, its own and those of the projects above it."""

    state: Literal["none", "local", "away"]
    levels: list[str]
    readers: list[ProjectReader]
    choices: list[ReaderChoice] = Field(
        default_factory=list,
        description="For an area: every account that could read it, ticked when it may, for the picker on its page. "
        "Empty for a project that isn't an area.",
    )


class ProjectKnowsView(BaseModel):
    """What the assistant knows about one project (design 7.18), for its page."""

    id: str
    name: str
    sources: list[KnowsSource] = Field(description="Where its inputs come from, the latest first.")
    facts: list[KnowsFact] = Field(description="Its facts that nothing replaces, key ones first, then newest.")
    terms: list[KnowsTerm] = Field(description="The glossary terms used there.")
    routing: list[KnowsRouting] = Field(description="Who answers what, for work on it.")
    unknown: list[KnowsUnknown] = Field(description="What is still unknown.")
    area: bool = Field(False, description="Whether the project is an area of life, which has no end day.")
    reading: ProjectReading = Field(description="Which accounts read the project's material and where it goes.")


class RepeatShapeView(BaseModel):
    """A repeat as data the screen says back from its wording sheet (`engine/repeat_phrases.py`): `kind` says which of
    the others are set. daily: interval. weekdays: none. weekly: interval and weekday. weekly_days: interval and
    weekdays. monthly_day: interval and day. monthly_days: interval and days. monthly_last_day: interval. monthly_nth:
    ordinal and weekday. monthly_nths: ordinals and weekday. monthly_weekday: position (first or last). yearly: month
    and day. yearly_nth: month, ordinal and weekday. Weekdays, months and ordinals are English words used as keys."""

    kind: Literal[
        "daily",
        "weekdays",
        "weekly",
        "weekly_days",
        "monthly_day",
        "monthly_days",
        "monthly_last_day",
        "monthly_nth",
        "monthly_nths",
        "monthly_weekday",
        "yearly",
        "yearly_nth",
    ]
    interval: int | None = None
    weekday: str | None = None
    weekdays: list[str] = Field(default_factory=list)
    day: int | None = None
    days: list[int] = Field(default_factory=list)
    ordinal: str | None = None
    ordinals: list[str] = Field(default_factory=list)
    position: Literal["first", "last"] | None = None
    month: str | None = None


class RepeatView(BaseModel):
    """How a to-do repeats: the words as typed, and what they were read as."""

    phrase: str = Field(description="The words the person typed.")
    rule: str = Field(description="The standard repeat rule the words were read as.")
    start: date = Field(description="The day of the first occurrence.")
    shape: RepeatShapeView


class EarlierOccurrence(BaseModel):
    """An occurrence of a repeating to-do that has ended: its day and how it ended."""

    id: str
    due: date | None = None
    how: Literal["done", "dropped"]


class RepeatCheckIn(BaseModel):
    phrase: str = Field(description="The words typed for the repeat.")
    start: date | None = Field(None, description="The to-do's day; left out, the repeat is read from today.")


class RepeatCheckView(BaseModel):
    """What words typed for a repeat say (POST /api/repeats/check). `ok`: the repeat starts on `start` with `shape`
    and `rule`. `off_start`: the words are clear but the day given isn't one of theirs; `start` is the first that is.
    `unclear`: nothing is read, and nothing repeats."""

    status: Literal["ok", "off_start", "unclear"]
    rule: str | None = None
    shape: RepeatShapeView | None = None
    start: date | None = None


class RepeatSetIn(BaseModel):
    phrase: str = Field(min_length=1, max_length=120, description="The words typed for the repeat.")
    start: date | None = Field(
        None, description="The first day; the to-do's own day, or, when it has none, the first day the words fall on."
    )


class TodoDayCheckIn(BaseModel):
    words: str = Field(description="The words typed for a to-do's day, such as 'next Friday'.")


class TodoDayView(BaseModel):
    """What words typed for a to-do's day say (POST /api/todos/day). `ok`: `day` is the day. `unclear`: the rules
    decline the words and nothing is guessed. `none`: no words, so the to-do has no day."""

    status: Literal["ok", "unclear", "none"]
    day: date | None = None


class TodoTitleIn(BaseModel):
    text: str = Field(max_length=4000, description="A to-do's title as it is being typed.")


class TodoTitleView(BaseModel):
    """What a to-do's title says of its day (POST /api/todos/title). `ok`: `phrase` is the words of it that say a day
    or a repeat, `title` the title to save, `day` the day (a repeat's first), `repeat` the words that set the repeat
    and `shape` what they mean; `time` is a time of day the title says beside its day, and stays in the title. `none`:
    it says no day of its own, so it is saved as typed. `unread`: `phrase` clearly means a day and none could be read
    from it ("by mid-June"), so it is saved as typed with no day."""

    status: Literal["ok", "none", "unread"]
    title: str
    phrase: str = ""
    day: date | None = None
    time: str | None = Field(None, description="The time of day, HH:MM.")
    repeat: str = ""
    shape: RepeatShapeView | None = None


class TodoAddIn(BaseModel):
    text: str = Field(min_length=1, max_length=300, description="What to do, in the person's words.")
    when: str | None = Field(
        None, max_length=120, description="The day in plain words; left out, the to-do has no day."
    )
    owners: list[str] = Field(description="The people who do it, by person id.")
    project: str | None = Field(None, description="The project it belongs to, by id.")
    repeat: str | None = Field(
        None, max_length=120, description="How it repeats, in plain words; left out, it doesn't."
    )
    effort_minutes: int | None = Field(
        None, ge=1, le=1440, description="About how long it takes, in minutes; left out, it says none."
    )


class TodoAdded(BaseModel):
    """The to-do added by hand: its `action` and the `changesets` made (the to-do, then its repeat when it has one).
    Undo takes them back from the last to the first."""

    action: str
    changesets: list[str]


class TieDone(BaseModel):
    """A calendar entry tied to a to-do (POST /api/actions/{id}/tie): `changeset` is what Undo (POST
    /api/changesets/{id}/undo) takes back."""

    changeset: str


class AttentionChosen(BaseModel):
    """The person's answer to the question about a kind of suggestion (POST /api/attention/{kind}/quiet, /stop or
    /show): `state` is what is kept now, `quiet` for the morning brief, `stopped` for not offered, `shown` for neither.
    Undo is POST /api/attention/{kind}/show."""

    kind: str
    state: Literal["quiet", "stopped", "shown"]


class GuestsDone(BaseModel):
    """The people proposed for a calendar entry, recorded as on it (POST /api/events/{id}/guests/confirm): `changeset`
    is what Undo (POST /api/changesets/{id}/undo) takes back."""

    changeset: str


class TieProposal(BaseModel):
    """The calendar entry proposed for a to-do, on its page: the `entry` and its `title`, and the `day` it is on. The
    answer is POST /api/actions/{id}/tie or POST /api/actions/{id}/not-this."""

    entry: str
    title: str
    day: date


class RecordPageView(BaseModel):
    """A record's page (design 7.14): its name, details in declared order with names resolved, what is open with
    it, and its activity, newest first."""

    kind: str
    id: str
    version: int
    name: str
    details: list[RecordDetail]
    open_actions: list[OpenAction]
    open_questions: list[OpenQuestion]
    completed_actions: list[CompletedAction] = Field(
        default_factory=list,
        description="Finished actions credited to this person (who did the work) or in this project, newest first.",
    )
    facts: list[FactLine] = Field(
        default_factory=list,
        description="The facts recorded about this record (a to-do, a question, a person, an organization, a pack's "
        "record), key facts first, then the newest.",
    )
    fact_source: FactSource | None = Field(None, description="For a fact: who it rests on and where it came from.")
    filed: FiledView | None = Field(
        None, description="For an item the assistant filed by words or the sender's domain: why, and where it can move."
    )
    agenda: list[AgendaLine] = Field(
        default_factory=list,
        description="For a calendar entry: what is to be taken up at it, its own items and, when it is the next "
        "meeting of a series, the series' after them.",
    )
    tie: TieProposal | None = Field(
        None,
        description="For a to-do with a calendar entry proposed for it: the entry, to tie it to (POST "
        "/api/actions/{id}/tie) or not (POST /api/actions/{id}/not-this).",
    )
    asked_who: AskedWho | None = Field(
        None,
        description="Set while the app asks who a name in this to-do is: the name as it is written, the question to "
        "answer, and the part that waits for it.",
    )
    repeat: RepeatView | None = Field(None, description="For a to-do that repeats: how, said back from data.")
    earlier_occurrences: list[EarlierOccurrence] = Field(
        default_factory=list,
        description="For a to-do that repeats: the occurrences that ended, oldest first, with how each ended.",
    )
    may_change: list[Literal["reword", "reroute", "drop"]] | None = Field(
        None, description="For a question: what the person may do to it besides answering it."
    )
    activity: list[ActivityEntry]


class RecordView(BaseModel):
    kind: str
    id: str
    version: int
    data: dict[str, Any]
    stages: StageView
    stage_history: list[StageHistoryEntry]


class StageMove(BaseModel):
    record: RecordReference
    to: str = Field(min_length=1)
    read_version: int = Field(ge=1)


class StageMoved(BaseModel):
    changeset: str
    stages: StageView


class ReadVersion(BaseModel):
    read_version: int = Field(ge=1)


class TreatAsIn(ReadVersion):
    """Treat a message as work, optionally as one of the person's sides."""

    side: str | None = Field(
        None,
        description="The id of the side (a top-level project) to file it under; left out, the message is filed where "
        "its people and words place it.",
    )


class BringInIn(TreatAsIn):
    """Treat a message as work from Handled for you, with one line of the person's own on why it matters."""

    note: str | None = Field(
        None,
        max_length=500,
        description="One line of the person's own on why it matters, read with the message as their words; used when "
        "the message was set aside and is brought in.",
    )


class StageTaskOrigin(BaseModel):
    kind: str
    record: str
    stage: str
    changeset: str


class StageRequestView(BaseModel):
    id: str
    version: int
    task: str
    state: str
    approval: Literal["required", "granted"]
    waiting: ScreenText | None
    stage_start: StageTaskOrigin
    estimate_usd: float | None = Field(None, description="What the run was estimated to cost, once it has an estimate.")


class FileView(BaseModel):
    """A file a person added or a program wrote; its content is fetched separately."""

    id: str
    version: int
    name: str
    media_type: str
    size: int
    file_kind: str
    kind_label: str = Field(description="What to call the file kind on screen.")
    project: str | None
    meta: dict[str, Any]
    origin: Literal["upload", "tool"]
    replaces: str | None
    from_person: str | None = Field(
        None, description="The id of the person it came from; none when no one in particular."
    )
    added_at: str
    data_level: Literal["open", "internal", "restricted"] = Field(
        "internal", description="How sensitive its content is: it goes only to AI accounts allowed this level."
    )
    description: str | None = Field(
        None,
        description="What the person said about it when they added it or later, empty when nothing; none when its kind "
        "of file keeps no description.",
    )


class FileEdit(BaseModel):
    """POST /api/files/{id}/edit: a new name, a new description, or both, resting on the version the person read."""

    read_version: int = Field(ge=1, description="The version of the file that was read; the change waits on it.")
    name: str | None = Field(None, description="The new name; left out to keep the name.")
    description: str | None = Field(None, description="The new description; left out to keep it.")
    project: str | None = Field(None, description="The project the file now belongs to; left out to keep it.")
    clear_project: bool | None = Field(None, description="Take the file out of its project, so it belongs to none.")


class FileRemove(BaseModel):
    """POST /api/files/{id}/remove: take a file away, resting on the version the person read."""

    read_version: int = Field(ge=1, description="The version of the file that was read; the removal waits on it.")


class UnreadFilesIn(BaseModel):
    """POST /api/files/unread/put-away and put-back: the files of the line, as its `unread` gives them."""

    files: list[str] = Field(min_length=1)


class FileForget(BaseModel):
    """POST /api/files/{id}/forget: remove a file and forget its stored copy, resting on the version the person read."""

    read_version: int = Field(ge=1, description="The version of the file that was read; the forget waits on it.")


class PersonForget(BaseModel):
    """POST /api/records/person/{id}/forget: forget a person, resting on the version the person read."""

    read_version: int = Field(
        ge=1, description="The version of the person's record that was read; the forget waits on it."
    )
    with_named_mail: bool = Field(
        False,
        description="Also forget what shows only one of their names, as the preview counted it: the mail that shows "
        "one of their names but none of their addresses, and their first name and other names in the other records "
        "that are not about them.",
    )
    renew_copies: bool = Field(
        False,
        description="Afterwards make a fresh backup in every place, and delete the older copies where it was made.",
    )


class KeptCopies(BaseModel):
    """Copies of the workspace of one kind in one place, which hold everything as it was when they were made. `kind`:
    daily, before (made before a change), unchecked (they don't say which workspace made them, so they are never
    deleted), away (the place isn't there now, so nothing can be said of what it holds), restore and handover (set aside
    by a restore, and when the synced folder's copy was taken or passed over), update (what an update can go back to)
    and waiting (a restore staged for the next start)."""

    kind: Literal["daily", "before", "unchecked", "away", "restore", "handover", "update", "waiting"]
    place: str = Field("", description="What the place is called; empty for this computer.")
    made: list[str] = Field(default_factory=list, description="When each was made, oldest first (ISO times).")
    until: str | None = Field(
        None, description="When the last of them goes, on the backup schedule; null when newer ones replace them."
    )


class PersonForgetPreview(BaseModel):
    """GET /api/records/person/{id}/forget: what forgetting them would reach, counted before anything changes. `mail`
    is the mail from one of their addresses; `named_only` the mail that shows one of their names but none of their
    addresses, which may be someone else and is kept unless the person ticks it; `named_records` the other records that
    show only their first name or another of their names and are not about them, changed only when the person ticks
    it too; `files` the files kept from their mail; `records` the other records whose words would lose their name or
    details; `people` the other people (id and name) whose records would change; `copies` the kept copies of the
    workspace, which hold them until they go."""

    mail: int
    named_only: int
    named_records: int
    files: int
    records: int
    people: list[Option]
    copies: list[KeptCopies] = Field(default_factory=list)


class PersonForgotten(BaseModel):
    """What forgetting a person came to: the `changeset` (it has no Undo), or none and `refused` saying in a kind why
    it was not done: `changed` (the record changed since it was read), `forgotten` (they were forgotten already),
    `you` (the person this workspace is for can't be forgotten) or `history` (the workspace's export history is
    copied elsewhere and can't be rebuilt from here; `reason` says why). The screen words the kind."""

    changeset: str | None = None
    refused: Literal["changed", "forgotten", "you", "history"] | None = None
    reason: str | None = None
    copies: list[KeptCopies] | None = Field(
        None, description="With `renew_copies`: the older copies that stay after all; empty when none does."
    )


class FileChanged(BaseModel):
    """What changing or removing a file came to: the `changeset` (Undo is POST /api/changesets/{changeset}/undo; a
    forgotten file's changeset has none, the screen offers no Undo for it), or
    none and `refused` saying in a kind why it was not done: `changed` (the file changed since it was read) or
    `referred_to` (a newer version, a working copy or an add-on's record still needs it). The screen words the kind."""

    changeset: str | None = None
    refused: Literal["changed", "referred_to"] | None = None


class FileUse(BaseModel):
    """One record that refers to a file: a newer version of it, a working copy made from it, or an add-on's record."""

    kind: str = Field(description="The record's kind, for its page.")
    id: str
    kind_label: str = Field(description="What to call the kind of record on screen.")
    label: str = Field(description="The record's own name, title or text, else its id.")


class FileUsedBy(BaseModel):
    """What refers to a file, so the person sees what removing or replacing it would touch."""

    items: list[FileUse]


class RetryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    use: str | None = Field(None, description='Another account to try, as "provider/model" from the AI settings.')


class AccountChoice(BaseModel):
    """An AI account the person may send this request to; named as in their settings, never by model."""

    use: str
    label: str


class TextVersionView(BaseModel):
    id: str
    number: int
    version: int = Field(description="The record version, to state when reviewing it.")
    status: str
    source: str
    words: int
    base: int | None
    note: str | None
    unmapped: list[str] = Field(
        default_factory=list, description="Taken back from a working copy: what couldn't be read back, to show."
    )
    questions: list[str] = Field(default_factory=list, description="A draft's questions for the person, to show.")
    secret_left_out: bool | None = Field(
        None,
        description="Whether a password, a code or an account number was left out of the draft, said beside it.",
    )
    day: date | None = Field(
        None, description="For a prep note of a repeating calendar entry: the day of the date it is for."
    )
    created_at: str


class AuthorSpan(BaseModel):
    start: int
    end: int
    kind: str = Field(description="person, assistant (drafted) or assistant_edit (the person's text changed).")
    words: int = 0


class TextFieldView(BaseModel):
    """A long text field: its current text, who wrote what, and every version. For the prep note of a repeating
    calendar entry the text is the one kept for the date asked about."""

    text: str
    current: int | None
    authorship: list[AuthorSpan]
    versions: list[TextVersionView]


class TextRegion(BaseModel):
    id: str = Field(description="The change's id for the choices; empty for the current text's own changes (kept).")
    side: str = Field(description="pending, current (kept as is) or both (a conflict).")
    base: str
    current: str
    pending: str


class TextReview(BaseModel):
    """What reviewing a pending version needs."""

    version: TextVersionView
    current: int | None
    three_way: bool = Field(description="The text moved on since the version's base; changes are against both.")
    regions: list[TextRegion]
    pending_text: str


class DeliveryCarriersView(BaseModel):
    """The carriers a person can pick for a delivery."""

    model_config = ConfigDict(extra="forbid")
    carriers: list[str]


class TextChoices(BaseModel):
    model_config = ConfigDict(extra="forbid")
    read_version: int = Field(ge=1)
    choices: dict[str, Literal["accept", "reject"]] = Field(default_factory=dict)


class TextEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    id: str
    field: str
    text: str
    occurrence: str | None = Field(
        None,
        description="For the prep of a calendar entry that repeats: which date of it the page was on, as when its rule "
        "had it (the prep's `occurrence`). Left out, the text is for the date that is coming.",
    )


class Applied(BaseModel):
    changeset: str


class FollowupAllowSides(BaseModel):
    allow: bool = Field(
        True,
        description="True to allow the sides the message's questions use, false to take the allowance back.",
    )
    message: Literal["first", "follow_up"] = Field(
        description="Which of the section's two messages the person ticked: the first one, or the follow-up. Only that "
        "one's questions are allowed."
    )
    questions: list[HeldItem] = Field(
        default_factory=list,
        description="Every question that message showed, with the version it had. Needed to allow: when the message "
        "holds other questions now, or one of them changed, the request is refused and nothing is allowed.",
    )
    scope: SectionScope | None = Field(
        None, description="The section the message is for, when Follow-ups shows one per side."
    )


class PickSide(BaseModel):
    side: str | None = Field(
        None,
        description="The side the outward work is for (the id of its top project, from the line's `choices`); leave "
        "out to leave the work with no side, so nothing is drafted.",
    )


class CreateDraft(BaseModel):
    seen: str = Field(
        description="The version of the offer the person was shown (the line's `offer_seen`); a recipient or a side "
        "that changed since makes the server refuse the go, and nothing is queued.",
    )


class PersonFactsSide(BaseModel):
    side: str = Field(
        description="The side the person's role, organization, team, stance and why they matter are for (the id of "
        "its top project, from the line's `choices`), or `all` for every side.",
    )


class DropDone(BaseModel):
    """A to-do dropped (POST /api/actions/{id}/drop) or answered as no longer needed: `changeset` is the drop. When it
    had reached people, `drafts` are the changes that drafted a note to each of them and `acts` the notes, each
    waiting in Waiting to go out for the person's yes on its exact content; Undo takes the drafts and the drop back
    together. Both are empty when nobody had been told."""

    changeset: str
    drafts: list[str]
    acts: list[str]
    notes: DropNotesView | None = Field(
        None, description="Who a note was drafted to and who has no address on file; none when nobody had been told."
    )


class EntryTodoMade(BaseModel):
    """The to-do made from a calendar entry: its `action` and the `changeset` Undo takes."""

    action: str
    changeset: str


class ReminderIn(BaseModel):
    """The person's own change to an action's reminder: a snooze choice, or a time they picked (one without a zone is
    on their own clock). Neither clears the reminder."""

    model_config = ConfigDict(extra="forbid")

    choice: Literal["in 1 hour", "later today", "this evening", "tomorrow morning", "next week"] | None = Field(
        None, description="A snooze choice, moved to the time it resolves to now."
    )
    at: datetime | None = Field(None, description="The time the person picked, which must still be ahead.")
    read_version: int | None = Field(
        None, ge=1, description="The action's version the person saw; the latest if unset."
    )


class WorkingCopyFormatView(BaseModel):
    name: str
    label: str
    extension: str


class WorkingCopyOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: str
    kind: str
    id: str
    field: str


class WorkingCopyView(BaseModel):
    """A long text field handed out as a file, and what came back."""

    id: str
    format: str
    label: str
    field: str
    base: int | None
    status: str
    stale: bool = Field(description="The text moved on since it was handed out; taking it back merges three ways.")
    file: str = Field(description="The file handed out; download it from /files/<id>/content.")
    proposal: str | None
    handed_at: str
    returned_at: str | None


class TakenBack(BaseModel):
    unchanged: bool = Field(description="The file came back untouched, so nothing was proposed.")
    version: str | None = Field(description="The text version it became, to review.")
    unmapped: list[str] = Field(description="What couldn't be read back into the text.")


class FieldView(BaseModel):
    name: str
    description: ScreenText = ""
    long_text: str | None = Field(None, description="The long text format, for a long text field.")
    refers_to: str | None = Field(None, description="The kind of record the field holds an id of.")
    type: Literal[
        "text", "long_text", "number", "yes_no", "date", "day_or_time", "choice", "reference", "list", "other"
    ] = Field(
        "other",
        description="What kind of value it holds, for the edit form. A day_or_time is a day, with a time of day when "
        "one is given.",
    )
    options: list[str] = Field(
        default_factory=list,
        description="For a choice: the values allowed. For a number: the values to pick from, when it has a known set.",
    )
    value_list: str | None = Field(
        None, description="For a field whose values come from a value list: its name, so the form can add to it."
    )
    required: bool = False
    editable: bool = Field(True, description="The person can change it with a field edit (not the id or stage).")


class ValueListView(BaseModel):
    """A value list: what a field's dropdown offers."""

    id: str
    name: str
    label: str
    values: list[str] = Field(description="The values offered, in order.")
    retired: list[str] = Field(description="Values no longer offered that records may still hold.")
    used_by: list[str] = Field(description="The fields that take their values from it, as kind.field.")
    status: bool | None = Field(
        None, description="Whether its values carry a meaning (a status list), asked for when one is added."
    )
    tones: dict[str, Literal["ok", "warn", "danger", "neutral"]] = Field(
        default_factory=dict, description="How each value is colored; a value left out is neutral."
    )
    meanings: dict[str, Literal["not_started", "open", "at_risk", "blocked", "done"]] = Field(
        default_factory=dict, description="What each value of a status list means; ranking and colors read this."
    )


class ListValueIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str = Field(min_length=1, max_length=80)
    tone: Literal["ok", "warn", "danger", "neutral"] | None = Field(
        None, description="How the value is colored, when adding one; left out, the suggestion is used."
    )
    meaning: Literal["not_started", "open", "at_risk", "blocked", "done"] | None = Field(
        None, description="What the value means, when adding one to a status list; left out, the suggestion is used."
    )


class ListSuggestionView(BaseModel):
    """The tone and meaning offered for a typed value, which the person can change."""

    tone: Literal["ok", "warn", "danger", "neutral"]
    meaning: Literal["not_started", "open", "at_risk", "blocked", "done"] | None = Field(
        None, description="Empty for a list whose values have no meanings."
    )


class ListRenameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str = Field(min_length=1)
    to: str = Field(min_length=1, max_length=80)


class ListMergeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str = Field(min_length=1, description="The value that goes away.")
    into: str = Field(min_length=1, description="The value that takes its place; it must be offered on the list.")


class DroppedQuestionView(BaseModel):
    """A question that is closed as dropped, kept on record."""

    id: str
    title: str
    text: str
    to: str = Field(description="The id of the person it was for.")
    to_name: str
    reason: str | None = Field(None, description="Why the person dropped it; none when the app closed it itself.")
    dropped_at: datetime | None = Field(None, description="When it was dropped.")
    projects: list[str] = Field(default_factory=list)
    origin: Origin | None = Field(None, description="Where the question came from, for its link.")


class KindView(BaseModel):
    """What a kind of record holds, for screens that show any record."""

    kind: str
    fields: list[FieldView]


class RepeatChangeIn(BaseModel):
    """How a to-do repeats from now on, as typed in its editor."""

    model_config = ConfigDict(extra="forbid")
    phrase: str = Field(max_length=120, description="The words typed for the repeat; empty stops it repeating.")
    start: date | None = Field(None, description="The first day; the to-do's own day when left out.")


class RecordEdit(BaseModel):
    """The person's own change to fields of a shown record."""

    model_config = ConfigDict(extra="forbid")
    kind: str
    id: str
    fields: dict[str, Any]
    read_version: int = Field(ge=1)
    repeat: RepeatChangeIn | None = Field(
        None,
        description="For a to-do: how it repeats, saved with the fields as one change with one Undo. Left out, the "
        "repeat stays as it is.",
    )
    opened: str | None = Field(
        None,
        description="For a calendar entry that repeats: which of its dates the form showed, so a new day or time is "
        "about that one and the others move with it. Left out, it is the first one.",
    )
    brought: bool | None = Field(
        None,
        description="For a to-do's notes: whether words added to them were pasted. Left out, it can't be told, and "
        "what they say that reaches further than the to-do asks first.",
    )


class GenericRecordView(BaseModel):
    """Any shown record: its ordinary fields and the names of its long text fields (read those from /texts)."""

    kind: str
    id: str
    version: int
    fields: dict[str, Any]
    long_text: list[str]
    origin: Origin | None = Field(
        None, description="For an action or a question: where it came from, for its link. Null for any other record."
    )
    changed_at: datetime | None = Field(
        None,
        description="When the record was last written. An edit refused because it changed meanwhile says when.",
    )
    may_change: list[Literal["reword", "reroute", "drop"]] = Field(
        default_factory=list, description="For a question: what the person may do with it besides answering."
    )


class OutsideEditView(BaseModel):
    path: str = Field(description="The file in the synced folder.")
    proposal: str | None = Field(None, description="The changeset it became, to review.")
    version: str | None = Field(None, description="The text version it became, to review.")
    problem: ScreenText | None = Field(None, description="Why it couldn't be read back.")


class SyncView(BaseModel):
    """The synced folder's state."""

    folder: str = Field(description="The configured folder; empty when off.")
    problem: ScreenText | None = Field(description="Why it can't be written now, if it can't.")
    stopped: bool = Field(description="Another computer opened the workspace; this copy stopped writing.")
    changed_outside: list[str]
    removed_outside: list[str]
    rebuilt: list[str]
    outside_edits: list[OutsideEditView]
    conflict_copies: list[str]
    shared: bool = Field(description="Anyone else can change the folder, so outside edits are content to check.")
    handover: Literal["diverged", "chosen", "unreadable", "newer", "elsewhere", "taken"] | None = Field(
        None,
        description="Why the folder isn't being written, when the person has something to settle "
        "(GET /api/sync/handover).",
    )


class HandoverSideView(BaseModel):
    """What one side has that the other lacks."""

    computer: str = Field(description="The computer that made the changes; empty when it isn't known.")
    changes: int = Field(description="How many changes the other side doesn't have.")
    latest: datetime | None = Field(None, description="When the latest of them was made, on the person's own clock.")
    recent: list[str] = Field(
        default_factory=list, description="The newest of those changes in a few plain words each."
    )
    newer: bool | None = Field(None, description="This side's latest change is later than the other side's.")


class HandoverView(BaseModel):
    """Why the synced folder isn't being used and what the person can do about it (design 5.0). `diverged`: this
    computer and the folder each changed while they couldn't sync; the person chooses which copy to keep, and the
    choice is carried out at the next start (`chosen` once noted). `elsewhere`: another computer opened the workspace
    (`computer`, `last_seen`, `minutes_left` until it can be opened here without it closing first); there is nothing to
    choose. `taken`: another copy of the app took over the workspace on this computer (`computer`), so nothing more is
    saved here; the person closes this copy. `unreadable`: the folder's history can't be read (`problem` says why), so
    the app opened on this computer's copy and reads and writes nothing in the folder until a start reads it cleanly;
    the person puts a good copy back, turns the synced folder off in Settings, or keeps this computer's copy (`chosen`
    "here"; what is in the folder is set aside first, at the next start). `newer`: another computer's changes came to
    the folder while this copy was open (`computer`), and a restart loads them. `clear`: nothing to settle."""

    state: Literal["clear", "diverged", "chosen", "unreadable", "newer", "elsewhere", "taken"]
    here: HandoverSideView | None = Field(None, description="This computer's side (diverged, chosen).")
    folder: HandoverSideView | None = Field(None, description="The synced folder's side (diverged, chosen).")
    computer: str = Field("", description="The other computer (elsewhere).")
    last_seen: datetime | None = Field(None, description="When the other computer was last seen (elsewhere).")
    minutes_left: int = Field(0, description="Minutes until the workspace can be opened here (elsewhere).")
    chosen: Literal["here", "folder"] | None = Field(None, description="The copy the person chose to keep.")
    folder_set: bool = Field(False, description="A synced folder is set up, so there is a copy to be in step with.")
    last_checked: datetime | None = Field(
        None, description="When the app last looked over the synced folder without a problem; none before the first."
    )
    problem: str = Field("", description="Why the folder's history can't be read, in the refusal's words (unreadable).")


class HandoverChoice(BaseModel):
    which: Literal["here", "folder"] = Field(description="Keep this computer's copy or the synced folder's.")


class AgendaLine(BaseModel):
    """One thing on a meeting's agenda: the action, question or note it came from, in the words it is there under."""

    kind: Literal["action", "question", "note"] = Field(description="The kind of record it came from.")
    id: str = Field(description="The id of the record it came from, to link to its page.")
    text: str = Field(description="The words it is on the agenda under.")
    added_by: str | None = Field(
        None, description="The id of the person who put it there; none when the assistant did."
    )
    added_by_name: str | None = Field(None, description="Their name.")
    added_at: datetime = Field(description="When it was put on the agenda.")


class AgendaSpanView(BaseModel):
    """The first and last day the agenda covers."""

    first: date
    last: date


class DeliveryView(BaseModel):
    """What makes an own calendar entry a delivery: the parcel or order and how far it has got."""

    order: str | None = Field(None, description="The order number, as the mail gave it.")
    carrier: str | None = Field(None, description="Who carries it, as the mail gave it.")
    track: str | None = Field(
        None,
        description="The carrier's public tracking page for this parcel, when the carrier is known; untrusted, so "
        "show its real domain. The schedule never gets the tracking number itself; the entry's own page shows it.",
    )
    status: Literal["on_its_way", "out_for_delivery", "arrived"] = Field(
        "on_its_way", description="How far it has got; it only moves forward."
    )
    dated: bool = Field(
        True,
        description="Whether a date or window is known. When false the entry is on no day: show it under an "
        "'On its way' heading, not on a day.",
    )


class AgendaItemView(BaseModel):
    """An event from a watched calendar, or an entry in the app's own calendar, on today or the next configured days."""

    snapshot: str = Field(description="The item's id: the snapshot of a watched event, or the id of an own entry.")
    source: str = Field(
        description="The watched source's id; its label is in GET /api/sources. For an own entry, the source it came "
        "from, or empty."
    )
    title: str
    start: str = Field(description="ISO 8601: a date-time with its offset, or a date for an all-day event.")
    end: str | None = None
    all_day: bool
    where: str | None = None
    link: str | None = Field(None, description="Where to open it; untrusted, so show its real domain.")
    cancelled: bool = Field(description="The organizer called it off.")
    days: list[date] = Field(description="The days it falls on, in the person's time zone.")
    held: bool | None = Field(
        None,
        description="True when it is called off and waiting for a new date or a drop (design 6.33): the screen says it "
        "is on hold, and its to-dos wait with it.",
    )
    called_off_why: str | None = Field(
        None,
        description="For an own entry the assistant called off because a later mail cancelled it (`event.cancel`): the "
        "exact words of that mail, shown as the reason beside 'Called off'. None otherwise.",
    )
    own: bool = Field(
        False,
        description="An entry in the app's own calendar (recorded from what came in), not an event read from a "
        "connected calendar. Its end is the last day or moment, included.",
    )
    entry: str | None = Field(
        None,
        description="For an event read from a connected calendar: the id of the calendar entry kept for this date "
        "(its page shows who is asked), when there is one.",
    )
    series: str | None = Field(None, description="The series this date or entry is one meeting of, when it is.")
    repeats: Literal["day", "week", "two_weeks", "month"] | None = Field(
        None, description="For one date of the person's own entry that happens again: how often it does."
    )
    occurrence: str | None = Field(
        None,
        description="For such a date: when the repeat rule had it, as ISO 8601 text, to move or cancel that date alone "
        "(POST /api/events/{id}/move and /cancel with `occurrence`).",
    )
    open_items: int = Field(
        0, description="For a meeting of a series: how many open actions and questions sit on it (never shown as zero)."
    )
    todo_offer: str | None = Field(
        None,
        description="For a plain entry (nobody else invited, no description) whose title starts with a task verb and "
        "that has no to-do yet: the to-do it is offered as, in its own words. Posting to `/api/events/{entry}/todo` "
        "makes it.",
    )
    agenda: list[AgendaLine] = Field(
        default_factory=list,
        description="What is to be taken up at this meeting: its own agenda items and, for the next meeting of a "
        "series, the series' agenda after them.",
    )
    delivery: DeliveryView | None = Field(
        None,
        description="For an own entry that is a parcel or order on its way: its order, carrier, tracking page and "
        "status. One whose `dated` is false has no days (`days` is empty) and is shown under 'On its way'.",
    )
    side: str | None = Field(
        None,
        description="The id of the side's top project the entry is on: that of the entry the app keeps for it, else "
        "the one side the calendar it comes from serves; none for neither. The screen's side filter shows an entry "
        "with none under every choice.",
    )
    views: list[str] = Field(
        default_factory=list,
        description="The ids of the views its project is in (design 6.32); empty when its project is in none. A view "
        "only changes what a screen shows.",
    )
    also_in: list[str] = Field(
        default_factory=list,
        description="The ids of the other watched sources that hold the same invitation (the same identity and start): "
        "it is listed once, under `source`, and these are the other accounts' calendars that hold it too.",
    )
    made_by: Literal["assistant", "person"] | None = Field(
        None,
        description="For an own entry: who added it. assistant: an AI run found it in something that came in. person: "
        "typed in or made from a screen. None for an event read from a connected calendar.",
    )


class SchedulePlaceView(BaseModel):
    """Another place one payment was read from, beside the entry it stands as."""

    kind: Literal["event", "own", "delivery", "due", "target", "fact"]
    source: str = Field(
        description="The calendar it is in, or for a saved day the input it was read from; may be empty."
    )
    id: str = Field(description="Which one it is there: the calendar entry's id, or the fact's.")
    title: str = Field(description="Its words there.")
    quote: str | None = Field(None, description="For a saved day: the words it was read from.")


class ScheduleEntryView(AgendaItemView):
    """One entry on one day of the schedule: the agenda item and the part of it that falls on that day."""

    sides: list[str] = Field(
        default_factory=list,
        description="Every side the entry is on when the calendar it comes from serves more than one (and `side` is "
        "none): the side filter shows it under each of them and under no other side. Empty otherwise.",
    )

    slot: Literal["all_day", "timed"] = Field(
        description="Where it sits in its day: with the all-day entries at the top, or among the timed ones in time "
        "order. An entry with no time of day, or one that goes on through the whole day, is all-day."
    )
    begins: str | None = Field(
        None,
        description="When it starts, as a date-time on the person's clock, when that is on this day; none for an entry "
        "that came in from the day before.",
    )
    ends: str | None = Field(
        None,
        description="When it ends, as a date-time on the person's clock, when that is on this day; none for an entry "
        "that goes on past it or names no end.",
    )
    kind: Literal["event", "own", "delivery", "due", "target", "fact"] = Field(
        "event",
        description="What the entry is: an event of a connected calendar, an entry of the app's own calendar, a parcel "
        "or order (an own entry with `delivery`), the due date of a to-do or promise, a project's target day "
        "(`snapshot` is the project's id), or a saved day (`snapshot` is the fact's id, `source` the input it was read "
        "from, when there is one). The last three are all-day, take no time and never clash.",
    )
    action: str | None = Field(
        None,
        description="For a due date: the id of the to-do, whose page is at GET /api/records/{id}. `snapshot` is the "
        "same id.",
    )
    in_project: bool = Field(
        False, description="Whether it is filed under a project, for the side filter's views; false on a side itself."
    )
    state: Literal["open", "on_hold", "overdue", "done", "to_check"] = Field(
        "open",
        description="For a due date: where the to-do stands. One past due stands at today, and `start` is the day it "
        "was due. One whose day the person hasn't confirmed (`to_check`) stands on that day and is never past due.",
    )
    whose: list[OwnerNameView] = Field(
        default_factory=list, description="For a due date: who owns the to-do when it isn't the person's own."
    )
    day_kind: Literal["deadline", "renewal", "expiry", "warranty", "bill", "started", "finished"] | None = Field(
        None,
        description="For a saved day: what kind of day it is; none for a day somebody else set for their own part.",
    )
    quote: str | None = Field(
        None, description="For a saved day: the words it was read from, to show in the input it came from."
    )
    also: list[SchedulePlaceView] = Field(
        default_factory=list,
        description="For a payment told in more places than this one (two calendars, or a calendar and a saved day, "
        "with the same day, amount and payee): the other places. It stands once, and its details name them all.",
    )


class ScheduleDayView(BaseModel):
    """One day of the schedule."""

    date: date
    all_day: list[ScheduleEntryView] = Field(
        description="The all-day entries: the calendars' first, then the app's own, then projects' target days, saved "
        "days and the to-dos due (on today, everything past due too)."
    )
    timed: list[ScheduleEntryView] = Field(description="The timed entries by when they begin that day.")


class ConnectedPersonView(BaseModel):
    """Someone on a connected calendar's event, as the calendar names them."""

    address: str | None = None
    name: str | None = None
    response: str | None = Field(None, description="Their answer to the invitation as the calendar says it.")


class ConnectedEventView(BaseModel):
    """What a connected calendar says about one date of an event the app keeps no entry for (GET
    /api/schedule/events/{snapshot}). Read-only; every word is the calendar's, so it is untrusted text."""

    snapshot: str
    source: str = Field(description="The watched source's id; its label is in GET /api/watch.")
    title: str
    start: str = Field(description="A date-time on the person's clock, or a date for an all-day event.")
    end: str | None = Field(
        None, description="When it ends, or for an all-day event its last day; none when it names none."
    )
    all_day: bool
    where: str | None = None
    cancelled: bool = Field(description="The organizer called it off.")
    link: str | None = Field(None, description="Where to open it in the calendar; untrusted, so show its real domain.")
    repeats: str | None = Field(None, description="The repeat rule as the calendar wrote it, for an item of a series.")
    organizer: ConnectedPersonView | None = None
    attendees: list[ConnectedPersonView] = Field(default_factory=list)


class ScheduleClashEntryView(BaseModel):
    """One of the two entries of a clash: the `snapshot` and `start` of its schedule entry (`ScheduleEntryView`)."""

    snapshot: str
    start: str


class ScheduleClashView(BaseModel):
    """Two entries that clash, by the rules Today's clash lines follow (`kind`, `minutes`)."""

    group: str = Field(
        description="Names the run of clashes this pair counts in: pairs that share a meeting on a day are one group, "
        "and a group is one clash wherever clashes are counted (Today's lines, the schedule, the timeline)."
    )
    day: date = Field(description="The day the later of the two starts, on the person's clock.")
    first: ScheduleClashEntryView = Field(description="The entry that starts first.")
    second: ScheduleClashEntryView
    kind: Literal["overlap", "travel"] = Field(
        description="overlap: they are on at the same time; travel: they are in different places with less time "
        "between them than `travel_minutes`."
    )
    minutes: int = Field(
        description="For an overlap, how long they are on at once; for travel, how many minutes short."
    )
    travel_minutes: int = Field(
        description="The travel time the rules ask for between two places (`steward.clashes.travel_minutes`)."
    )


class ScheduleLeftOutView(BaseModel):
    """Two entries that are on at the same time but make no clash, and why, so the screen can say so where it draws
    them over one another."""

    day: date = Field(description="The day the later of the two starts, on the person's clock.")
    first: ScheduleClashEntryView = Field(description="The entry that starts first.")
    second: ScheduleClashEntryView
    reason: Literal["called_off", "declined", "not_accepted", "window", "free", "same_asked", "same", "fine"] = Field(
        description="called_off: one is called off; declined: the person declined one; not_accepted: the person "
        "hasn't accepted one yet; window: one is a time window (a booking, a stay or a delivery), not a meeting; "
        "free: the calendar shows the person as free during one; "
        "same_asked: they look like one appointment held twice and the person was asked; same: they are one "
        "appointment held twice; fine: the person said this clash is fine."
    )


class TimelineOffView(BaseModel):
    """A day people don't work, on the timeline."""

    day: date
    kind: Literal["weekend", "holiday", "team", "away"] = Field(
        description="weekend: a weekly rest day of the workspace; holiday: a named holiday of its calendar; team: a "
        "day off of the team the lane's owner is in; away: a period the lane's owner is away."
    )
    reason: str = Field(
        "", description="Why, in words for a reader (a holiday's name, a closure's label); empty for a weekend."
    )


class ScheduleView(BaseModel):
    """The schedule (GET /api/schedule): a run of days from `first`, in the person's time zone."""

    today: date = Field(description="The person's today, so a screen can mark it and return to it.")
    first: date
    days: list[ScheduleDayView]
    on_its_way: list[ScheduleEntryView] = Field(
        default_factory=list,
        description="The parcels and orders with no date yet: on no day, so listed apart.",
    )
    clashes: list[ScheduleClashView] = Field(
        default_factory=list,
        description="The pairs of entries on these days that clash, by the same rules as Today's clash lines (design "
        "6.32): never an all-day entry, one called off, declined or not accepted, or a pair the person said is fine. "
        "The screen draws a clash only for these pairs.",
    )
    left_out: list[ScheduleLeftOutView] = Field(
        default_factory=list,
        description="The pairs of timed entries on these days that are on at the same time but are not in `clashes`, "
        "each with why, so the screen can say why two entries drawn over one another are not a clash.",
    )
    work_days: list[int] = Field(
        description="The days of the working week, Monday as 0 through Sunday as 6, from "
        "`steward.reminders.working_first_day` and `working_last_day`."
    )
    week_starts_on: int = Field(description="The first day of a week, Monday as 0 (`ui.schedule.week_starts_on`).")
    grid_starts: str = Field(description="The first time of day the time grid shows (`ui.schedule.day_starts`).")
    grid_ends: str = Field(description="The last time of day the time grid shows (`ui.schedule.day_ends`).")
    event_minutes: int = Field(
        description="How long a new entry lasts when only its start is given (`ui.schedule.event_minutes`)."
    )
    month_entries: int = Field(
        description="How many entries a day lists in the month view (`ui.schedule.month_entries`)."
    )
    off_days: list[TimelineOffView] = Field(
        default_factory=list,
        description="The days of the working week in these days that are holidays or the person's team's closures, "
        "each with its reason, so the calendar can mark them (weekly rest days are left out).",
    )


class TimelineItemView(BaseModel):
    """One thing on a timeline lane, drawn with its kind's own shape; a bar when it runs over several days."""

    kind: Literal["entry", "todo", "promise", "target", "fact"]
    id: str = Field(
        description="The id of the record it is: the entry's (or connected event's), the to-do's, the project's for "
        "its target day, the fact's."
    )
    title: str
    start: date
    end: date = Field(description="The last day; the same as `start` for a thing on one day.")
    state: Literal["open", "overdue", "done"]
    owners: list[OwnerNameView]
    detail: str | None = Field(
        None,
        description="For a dated fact: what kind of day it is (deadline, renewal, expiry, warranty, bill). For an "
        "overdue to-do or promise, which the timeline draws at today: the day it was due.",
    )
    short: str = Field(
        "",
        description="Its title for a lane: a saved day's in a few words (what it is and for whom), any other thing's "
        "own title. Its details and its name for a screen reader say `title`.",
    )
    must: bool = Field(
        False, description="Whether it is a payment or a deadline, which a crowded week names before other things."
    )
    entry: ScheduleEntryView | None = Field(
        None,
        description="The schedule's own entry for it, as the other views have it (`GET /api/schedule`): its sides and "
        "views to filter by, its words and what it opens.",
    )


class TimelineLaneView(BaseModel):
    """One project's lane, with its side and views so the side filter narrows it as it narrows every schedule view."""

    project: str | None = Field(
        None, description="The project's id; none for the lane of entries filed under no project."
    )
    name: str = Field(description="The project's name; empty for the lane of entries filed under no project.")
    side: str | None = Field(None, description="The id of the side it is on; none when it is on none.")
    in_project: bool = Field(description="True for a project; false for a lane that is a side itself or none.")
    views: list[str] = Field(description="The ids of the views its project is in.")
    parent: str | None = None
    parent_name: str | None = Field(
        None, description="The name of its parent project when that has no lane of its own."
    )
    depth: int = Field(description="How far in it is shown: its parent lane's depth plus one.")
    owner: str | None = Field(None, description="The person id of the project's owner (its parent's when it has none).")
    team: str | None = Field(None, description="The id of the owner's team.")
    days_off: list[TimelineOffView] = Field(
        description="The days off beyond the workspace's: holidays its work side chose to take off, its owner's team's "
        "and the owner's own away periods.",
    )
    works_on: list[date] = Field(
        default_factory=list,
        description="The workspace's holidays that its work side chose to work: days off for the workspace, working "
        "days for this lane.",
    )
    items: list[TimelineItemView]


class TimelineView(BaseModel):
    """The schedule's timeline (GET /api/schedule/timeline): lanes of what falls between `first` and `last`."""

    today: date
    first: date
    last: date
    range: Literal["two_weeks", "ten_weeks", "quarter"] = Field(description="The range shown, by name.")
    days: int = Field(description="How many days it is.")
    lanes: list[TimelineLaneView]
    off_days: list[TimelineOffView] = Field(
        description="The days off of the whole workspace (weekly rest days and holidays), the same for every lane."
    )
    clashes: list[ScheduleClashView] = Field(
        default_factory=list,
        description="The pairs of calendar entries in the range that clash, by the same rules as the other views "
        "(`GET /api/schedule`): `first` and `second` name the entries by the id they have on a lane.",
    )
    work_days: list[int]
    week_starts_on: int
    default_range: Literal["two_weeks", "ten_weeks", "quarter"] = Field(
        description="The range to show when the person has picked none (`ui.schedule.timeline_range`)."
    )


class ArrivedView(BaseModel):
    """A message from a watched mailbox, received within the configured hours."""

    snapshot: str
    source: str
    title: str
    sender: str | None = Field(
        None,
        description="Who it came from, as a name when the message gives one or the sender is a person on file, else "
        "as written.",
    )
    sender_address: str | None = Field(None, description="The sender's bare address when `sender` is shown as a name.")
    sender_known: bool | None = Field(
        None, description="A person on file has the address; the screen shows the address of anyone else."
    )
    received: str = Field(description="ISO 8601 date-time with its offset.")
    unread: bool | None = None
    link: str | None = None
    version: int = Field(0, description="The version of the saved message read, for a correction made from the list.")
    saved: str | None = Field(
        None,
        description="The id of the saved copy of the message, when it was handed in; its page is where a row opens.",
    )
    also_in: list[str] = Field(
        default_factory=list,
        description="The ids of the other watched sources that hold a copy of the same message or thread (they share a "
        "message id): it is listed once, under `source`, and these are the other mailboxes that hold it too.",
    )
    sides: list[str] = Field(
        default_factory=list,
        description="The ids of the sides (top projects) its source serves. The screen's side filter shows a message "
        "under each of them, and under every choice when the source serves none.",
    )


class TodoView(BaseModel):
    """One of the person's own open actions."""

    action: str = Field(description="The action's id; its record is at GET /api/records/{id}.")
    text: str
    project: str | None = None
    due: date | None = None
    overdue: bool = Field(
        description="Whether it is past its due date; never true while it is on hold or its date is to be checked."
    )
    due_check: bool | None = Field(
        None,
        description="Its date is one the rules couldn't read for certain: the row says to check it, and it is never "
        "overdue until the person confirms it.",
    )
    on_hold: str | None = Field(None, description="What it waits for while it is on hold; its due date is kept.")
    blocker: BlockerView | None = Field(
        None,
        description="What its hold is blocked on, when the hold names a blocker. When the blocker is over (the "
        "question answered, the action finished) it says so, `on_hold` is empty and the to-do is first on the list.",
    )
    origin: Origin | None = Field(None, description="Where the action came from, for its link.")
    remind_at: datetime | None = Field(
        None, description="When the person asked to be reminded of it, on their own clock (their time zone)."
    )
    repeat: RepeatView | None = Field(None, description="How it repeats, when it does, said back from data.")
    effort_minutes: int | None = Field(None, description="About how long it takes, in minutes, when it says.")


class HeldChoice(BaseModel):
    """One answer to a held question that offers records to pick from: the record's `id`, its `name` and a `detail`
    that tells it apart from the others."""

    id: str
    name: str
    detail: str = ""


class HeldAsk(BaseModel):
    """A held item as the question the person is asked (design 7.6): `ask` is what is proposed (close an item, change
    its date, give it to another owner, send a question to someone else instead, drop it, or, for an ending of a
    promise, move its date or record a part delivered, or keep a guess at how long it takes (`effort`, with the minutes
    in `value`), or keep a reminder proposed for a dated fact or a to-do (`remind`, with the moment in `value`, the day
    it is for in `day` and the reminder it has now in `from_value`), or confirm a day the rules found in a message
    (`fact_date`, the day in `value`, its kind in `day`), or say whether a named organization is one already kept
    (`organization`, the name in `item`, the candidates in `choices`); `ending`: the words said only that it is closed,
    so the person is asked whether it is done by its owners or no longer needed), `item` the words of what it is about,
    `value` and `from_value` the new and the present date, `to_name` the person it would go to, `told` the people a
    drop would leave out of the loop (told on `told_on`) and `quote` the words the assistant rested it on. An ending of
    an action also carries what the input says happened: the action's id in `record`, its `owners` in the owner
    format, `reporter` (who said it), and by ask the words of a new date (`due_words`) with the promise's own earlier
    words (`earlier`), what was `delivered` and what is `left`, or the `reason` it is called off. A rule the person
    stated that contradicts rules in force (`contradiction`) names the new rule in `item` and the words of those rules
    in `against`. The screen words the title and the answers from these."""

    ask: Literal[
        "close",
        "date",
        "owner",
        "routing",
        "drop",
        "move",
        "part",
        "ending",
        "effort",
        "remind",
        "contradiction",
        "fact_date",
        "organization",
        "contact",
        "relation",
        "sender",
        "person",
        "typed_rule",
        "project_side",
        "step",
    ]
    item: str
    value: str | None = None
    from_value: str | None = None
    day: str | None = None
    to_name: str | None = None
    told: list[str] = Field(default_factory=list)
    told_on: str | None = None
    drop_notes: DropNotesView | None = Field(
        None,
        description="For a drop or an ending of an action people were told about: who gets a note when it is dropped "
        "and who has no address on file. None when nobody, and for a question.",
    )
    quote: str | None = None
    quotes: list[str] | None = Field(
        default=None,
        description="When several messages made the same proposal and it is shown once: the distinct words each rests "
        "on, `quote` the first. Absent for a proposal made once.",
    )
    record: str | None = None
    owners: list[str] = Field(default_factory=list)
    reporter: str | None = None
    due_words: str | None = None
    earlier: str | None = None
    delivered: str | None = None
    left: str | None = None
    reason: str | None = None
    step: str | None = Field(
        None,
        description="For any other change that waits (`step`): which kind of change it is (`engine.held_steps`), so "
        "the screen words its question and its two answers.",
    )
    field: str | None = Field(None, description="For a `step` that sets one field of a record: the field.")
    until: str | None = Field(None, description="For a `step` that has an end as well as a start: the end.")
    record_kind: str | None = Field(None, description="The kind of `record`, so the screen can open it.")
    todos: list[str] | None = Field(
        None,
        description="For a new project: the to-dos of the same message that are on no project until this is answered.",
    )
    from_title: str | None = Field(
        None, description="For a day found in a message (`fact_date`): the message's title, which the question names."
    )
    from_name: str | None = Field(None, description="For a day found in a message: who sent it, when that is known.")
    amount: str | None = Field(
        None, description="For a day found in a message: the amount its sentence says is due, when it names one."
    )
    day_passed: str | None = Field(
        None,
        description="The day the change would set or is about, when that day has passed while the question waited.",
    )
    typed: str | None = Field(
        None,
        description="For a rule written beside someone else's words that isn't just the whole of what the person typed "
        "(`typed_rule`): their message. `item` is the rule that would be saved, `added` and `left_out` the "
        "difference, `applies` where the rule applies, and `pauses` and `check` what it pauses and checks.",
    )
    applies: ReadBackApplies | None = None
    pauses: ReadBackPause | None = None
    check: str | None = None
    added: list[str] = Field(default_factory=list)
    left_out: list[str] = Field(default_factory=list)
    against: list[str] | None = Field(
        None,
        description="For a rule that contradicts rules already in force (`contradiction`): the words of each of them. "
        "`item` is the new rule and `record` the first rule it contradicts.",
    )
    choices: list[HeldChoice] | None = Field(
        None,
        description="For a named organization the evidence doesn't settle (`organization`): the organizations already "
        "kept that it could be. `item` is the name. For a suggested project whose side isn't sure (`project_side`): "
        "the sides it could go on, one of which the yes names.",
    )
    detail_kind: str | None = Field(
        None, description="For a way to reach someone (`contact`): what the detail is, such as phone or address."
    )
    side_name: str | None = Field(
        None,
        description="For a contact detail, a relation or a sender's address (`contact`, `relation`, `sender`): the "
        "side it is for. `item` is the person and `value` what would be saved. For a new project: the side it would go "
        "on, empty when that is none of the person's sides.",
    )
    comes_with: list[HeldAsk] = Field(
        default_factory=list,
        description="For news of where a project stands (`step` `standing`): the other changes to the same project "
        "from the same input, which come in with this one's yes and go with its no.",
    )


class PromisePerson(BaseModel):
    id: str
    name: str = Field(description="The person's name; for an owner, written in the workspace's owner format.")


class PromiseNews(BaseModel):
    """Something heard about a promise that didn't end it. A part that was delivered is `delivered` and credited to the
    owners (in the owner format), so it reads as done."""

    place: int = Field(description="Which of the to-do's news it is, for taking it off.")
    on: date
    text: str
    quote: str | None = None
    delivered: bool = False
    credited: list[str] = Field(default_factory=list)


class NewsOff(BaseModel):
    """One piece of news the person says isn't about the to-do: its `place` in what the screen showed at
    `read_version`."""

    place: int = Field(ge=0)
    read_version: int = Field(ge=1)


class PromiseView(BaseModel):
    """Why a promise exists and what is known of it (design 6.33): the exact words (`quote`) and where they came from
    (`origin`), who owes it (`owners`, in the owner format) and to whom (`promised_to`), its day with the words it was
    read from (`due_words`, and `due_check` when the reading is doubtful), how it is known (`basis`: said outright or
    worked out; never a score), and what was heard since (`news`, newest first). `mine` is true when the person owes it.
    `version` is what a correction states it read."""

    action: str
    version: int
    text: str
    status: Literal["held", "open", "done", "dropped"]
    quote: str | None = None
    owners: list[PromisePerson]
    mine: bool
    promised_to: list[PromisePerson]
    promised: bool = Field(
        False,
        description="Whether somebody said they would do it. False for a to-do somebody only asked for: `promised_to` "
        "is then whom it is for.",
    )
    due: date | None = None
    due_words: str | None = None
    due_check: bool = False
    basis: Literal["inferred", "said"] | None = None
    said_by: str | None = None
    origin: Origin | None = None
    news: list[PromiseNews]


class PromiseCorrection(BaseModel):
    """One correction to a promise, picked from a list: who owes it (a person's id), to whom (person ids), how it is
    known, or a new day. Only the fields given change; `read_version` is the version the screen showed."""

    read_version: int = Field(ge=1)
    owner: str | None = Field(
        None, description="The person who owes it now. When several people owe it, `part` says whose part they take."
    )
    part: str | None = Field(
        None, description="With `owner`: the id of the owner whose part is taken over; the other owners stay."
    )
    promised_to: list[str] | None = Field(None, description="The people it is promised to, replacing the list.")
    basis: Literal["inferred", "said"] | None = None
    due: date | None = Field(None, description="The new day; the words the old one came from are dropped.")


class AfterMoveCheck(BaseModel):
    """The one structured answer a question after a move has (design 7.7). `date`: the question asks whether an
    action's day (`from_day`) should move to the day the record moved to (`to_day`); the answers are Move it (the
    person's own edit of the action's due day, POST /api/records/edit with `version`, then the answer) and Keep it (the
    answer alone). `plan`: it asks whether the plan for the moved record still holds; the answers are It holds and
    Needs a change, which carries the person's note. Each is the question's answer, POST /api/questions/{id}/answer."""

    kind: Literal["date", "plan"]
    action: str | None = Field(None, description="For a date question: the action it asks about.")
    version: int | None = Field(None, description="The action's version as read, to state when moving its day.")
    text: str | None = Field(None, description="The action's words.")
    from_day: str | None = Field(None, description="The action's own day now, YYYY-MM-DD.")
    to_day: str | None = Field(None, description="The day the record moved to, YYYY-MM-DD.")
    record: str | None = Field(None, description="For a plan question: the record that moved.")


class AfterMoveRow(BaseModel):
    """One question of a moved group, and its structured answer when it has one."""

    question: str
    check: AfterMoveCheck | None = None


class AfterMove(BaseModel):
    """The move a question (or a group of them) came after (design 7.7): the record that moved, by its own name, the day
    it moved to and whether that is earlier than where it was. `others` names the people the same follow-on run asked
    questions of, and `to_ask` those it wrote a question for that the person hasn't sent yet; both are in Follow-ups."""

    kind: str = Field(description="What moved: event, action or fact.")
    record: str
    title: str
    to: str | None = Field(None, description="The day it moved to, YYYY-MM-DD.")
    earlier: bool = False
    by: Literal["assistant", "pm"] = Field(description="Whether the person or the assistant (from an input) moved it.")
    replaced: bool = Field(False, description="A fact that was replaced rather than a date that moved.")
    request: str
    changeset: str | None = Field(None, description="The follow-on run's own change, which Undo takes back.")
    others: list[str] = Field(default_factory=list)
    to_ask: list[str] = Field(default_factory=list)
    check: AfterMoveCheck | None = Field(
        None, description="For a question that stands as a row of its own: its structured answer, when it has one."
    )
    rows: list[AfterMoveRow] = Field(
        default_factory=list, description="For the line that groups several: each question and its structured answer."
    )


class SnoozeDayView(BaseModel):
    """A day a line can be snoozed to: `days` from today, and `on` the day it comes back (a date)."""

    days: int
    on: date


class SnoozeChoiceView(BaseModel):
    choice: Literal["in 1 hour", "later today", "this evening", "tomorrow morning", "next week"]
    at: datetime = Field(description="The moment the choice moves the reminder to, on the person's own clock.")


class ReminderItemView(BaseModel):
    action: str
    text: str
    at: datetime = Field(description="When the reminder was set for, on the person's own clock.")


class ReviewDid(BaseModel):
    """What one op did: its name (`action.drop`) and the words of the item it is about."""

    op: str
    item: str
    unsent: Literal["waits", "never"] | None = Field(
        None,
        description="For a question to someone else that hasn't gone out, as in `OpMeta.unsent`.",
    )


class MadeByRule(BaseModel):
    id: str = Field(description="The rule's id as the change names it.")
    label: str | None = Field(None, description="The rule's own name when a rule record has one; none otherwise.")


class MadeBySource(BaseModel):
    title: str = Field(description="The input's own short name, shown as the link's words.")
    origin: Origin = Field(description="One click to the input: its page or its saved text.")


class MadeByAnswer(BaseModel):
    how: Literal["kept", "answered", "dropped"] = Field(
        description="kept: the person said yes to a suggested change. answered: the person gave an answer. dropped: "
        "the person set the question aside."
    )
    on: date | None = Field(None, description="The day, on the person's own clock.")
    answer: str | None = Field(None, description="The answer given, for answered.")


class MadeBy(BaseModel):
    """Who made the item a Today line is about (design 7.7). `kind`: the assistant's run, a rule (`rule`) or the
    person's own entry, which the screen says nothing about. `state`: suggested (waits for the person's yes) or added
    (applied, with Undo). `source` is the input it came from; `answered` how the person answered a suggestion;
    `inferred` that the assistant worked it out rather than being told."""

    kind: Literal["assistant", "rule", "person"]
    rule: MadeByRule | None = None
    source: MadeBySource | None = None
    state: Literal["suggested", "added"]
    answered: MadeByAnswer | None = None
    inferred: bool = False


class NudgeDueItem(BaseModel):
    """One to-do a nudge line names: its words and the day it is (or was) due."""

    id: str
    text: str
    due: str = Field(description="The day it is due, as an ISO date.")
    overdue: bool = Field(description="Whether that day has passed, where the workspace is.")


class QueueBlock(BaseModel):
    """Open work that waits on a decision or question: its action id, its words and its due day, when it has one."""

    action: str
    text: str
    due: str | None = None


class ReplyFactView(BaseModel):
    """A fact the answer in a drafted reply comes from: its id, which the screen opens, and its words."""

    id: str
    text: str


class ReplyOwedView(BaseModel):
    """The reply a to-do owes, for its own page: the same line Today shows, or none when it owes none now (it is no
    reply, it is closed, or it is on hold)."""

    line: QueueLineView | None = None


class QueueLineView(BaseModel):
    """One line of Today's queue (design 7.7), in rank order. The screen words it from `kind` and the counts. `stuck`
    is background work that stopped checking in (`waiting_since`, when it last did; the screen offers Restart
    now). `restart`
    is work held until the person restarts the app (`count` waiting; the screen offers Restart now, which is
    POST /api/restart); `limit` is queued work the day's or month's spending limit has no room for (`text` is `day` or
    `month`, `count` the requests held, `until` when the limit lifts; it goes by itself then, or when the limit is
    raised), `paused` is an AI account waiting for its usage limit to reset (`account`, `until`, `count`
    waiting), after which the work runs again by itself; `borrow` asks whether another kind of work's free account
    (`account`, `model`) may take the `tier`'s work that waits on the paused account named in `text`, until `until`,
    when that account's limit resets (`count` waiting items it would take, `estimate_usd`, `unpriced`; the answer is
    POST /api/ai/borrow); `offline` is work that has waited for the network longer than
    the configured time (`count` waiting, `waiting_since`), which runs again by itself once the network is back;
    `catch_up_go` is the learning runs for the catch-up list held together for one go (`count`, `estimate_usd`,
    `unpriced`; the go is POST /api/knowledge/catch-up/go); `intake_go` is a newly added source (`source`, `subject` its
    label) whose first read is held for one go (`count` items, `estimate_usd` and `unpriced` for the total, `days` how
    far back its mail was read, none for a source with no mail; the go is POST /api/watch/{source}/intake/go);
    `older_read` is a read of a source's older mail (`source`, `subject` its label) that stopped partway and ran out of
    tries (`count` items taken in so far, `problem_kind` why it stopped, `waiting_since` when); the line's button
    carries it on from where it stopped, POST /api/watch/{source}/older-read/continue;
    `no_effect` is the person's answer or correction to a question that was handled twice and changed nothing
    (`subject` the question's title, `question` its id, `text` the person's own words, cut short; the line opens the
    question to answer again, and Leave it is POST /api/requests/{request}/dismiss);
    `sent_folder` is a connected mailbox that reads no sent folder, so promises the person makes in their own mail
    can't be found (`source` its first source's id, `subject` the mailbox's name; it opens where the source's folders
    are chosen, and Dismiss is POST /api/watch/{source}/sent-folder/dismiss, which ends it for good);
    `folder_rename` offers once to rename a folder made under the product's earlier name (`state` backups or
    workspace, `subject` the folder as it is named now, `text` as it would be named; Rename is POST
    /api/folder-offers/{state}/rename and Keep POST /api/folder-offers/{state}/keep; nothing moves without the
    person's yes, and the workspace folder is renamed the next time the app starts);
    `update` offers a newer version of the app (`subject` its version, `names` up to five lines of what changed, `at`
    its date, `text` the page of everything that changed, none when there is none); Later is POST
    /api/update/{subject}/later with Undo at /api/update/{subject}/later/undo, and Update and restart is POST
    /api/update/{subject}/install (`state` manual when this copy isn't the installed app: the line then has no
    install, only the page); `updated` says the app was updated (`subject` its version, `names` what changed, `text`
    the page of everything that changed, `at` when), shown once: Got it is POST /api/update/updated/seen (`state`
    highlights when the version has highlights still to be seen: `names` are their titles, and What's new opens them);
    `restore` is a restore of a backup copy over the workspace (`state` pending, restored or not_restored, `at` the
    moment the workspace goes back to or went back to, `text` the folder holding what was there before, or why the swap
    didn't happen); Restart now is POST /api/restart, Cancel is POST /api/backups/restore/cancel, Put back what was
    there before is POST /api/restore/put-back and Dismiss is POST /api/restore/dismiss;
    `intake_review` is what the first read of a newly added source found (`source`, `subject`, `count` items with
    something to look over, `outcome` their results counted, `items` what needs a look), one line in place of a line
    for each; the list opens on Today and Dismiss lets it go (POST /api/changesets/dismiss); `batches` is
    the batches left unopened for `ui.today.fold_batches_after_days`, folded into one line (`count` of them, each in
    `parts`, oldest first); `sends` is the lines of messages to send, one for each person, folded into one when
    `ui.today.fold_sends_from` or more people have some (`count` the items in all, each person's line in `parts`,
    `ready_since` the oldest day any became ready; it opens Follow-ups, To send); `credential` is a key or sign-in that
    stops working on
    `due` or already has (`credential_kind`, `credential_name`, `waiting_days` left, below zero once past, and
    `places`, everywhere the same credential is used); `switch_failed` is a switch of the `tier`'s account or model
    whose check found problems or couldn't finish (the new `account`, the earlier one in `text`, `count` and `names`
    of what didn't come out right, `check_failed` when it couldn't finish; Switch back is POST
    /api/ai/switch/{tier}/back and Keep it POST /api/ai/switch/{tier}/keep); `account_move` is a saved account
    (`account`, its service's name in `subject`) that uses the generic connection to a service that has its own (the
    read-back is GET /api/ai/accounts/{account}/move, Move is POST to it and Not now POST .../move/not-now);
    `model_watch` is news about an account's models (`account`, the tiers in `names`): with `state` newer, a newer model
    of each tier's own family exists (`candidates`, by tier), `usd_per_day` what it would change in cost per day at
    the current use (none when a price isn't known), `reason` why it isn't moved to on its own (asks, costs_more,
    price_unknown, check_failed with `count` cases and `check_failed` when the check couldn't finish, or check_cost
    with the check's `estimate_usd`); Switch is the settings' own switch with its check and Not now is POST
    /api/ai/model-watch/{account}/{state}/not-now; with `state` price, a tier's current model went up in price by
    `usd_per_day`; `cost_gap` is an account (`account`) whose provider charged well above the app's own figure on
    `count` settled days (`provider_usd` against `app_usd` over them; Open shows the comparison in Settings, Not now is
    POST /api/ai/costs/{account}/not-now); `cost_read_failed` is an account whose report of what its provider charged
    failed three reads in a row (`account`, `state` the kind of failure: auth, no_key, quota, rate_limited,
    provider_down, timeout, offline, invalid_output or other); `model_moved` is a tier (`tier`) moved on its own to a
    newer model of its family after a check passed (the new `account`, the earlier one in `text`, `usd_per_day` the
    change in cost; Switch back and Keep are the switch routes above); `identity` is a command-line agent
    account (`account`) whose sign-in changed (`state` changed: the sign-in found now in `text`, the recorded one in
    `subject`; Keep is POST /api/ai/accounts/{account}/identity/keep, Sign in again opens the account) or isn't set
    for the level of the work waiting on it (`state` level: `text` the sign-in, none when unknown, `names` the levels
    of the waiting work, `count` the requests); `work_access` is an account (`account`) the person answered "Not now"
    about reading their work mail and notes (Allow is POST /api/ai/accounts/{account}/allow-work, with Undo, and the
    line goes once the account may see the internal level); `no_account` is work with no AI account
    at all (`count` kinds of work, their tiers in `names`, the first in `tier`); `pack_tier` is a tier an add-on
    declared for its own work (`tier` its id, `subject` its label, `count` its kinds of work) that the person hasn't
    mapped to an account, so that work runs on the core tier named in `text` until they do (GET /api/ai/pack-tiers
    lists it for mapping); `slow_work` is background work that now runs in the app itself, more slowly, because the
    programs it builds the assistant's packets in stopped working (`text` says why in plain words, `since` when); it
    goes after a restart or when the settings change; `failing_step` is parts of the background work that keep failing
    while the rest goes on (`names` the parts: backup, reading, synced_folder, export, notices, requests or other;
    `count` how many, `waiting_since` when the first began to), which clears once they work, once a report went, or by
    Not now (POST /api/report/failing/seen); `addon_off` is an add-on the app turned off while it runs, or
    the parts of a running one it turned off (`subject` its name, `text` why; Start again is POST
    /api/packs/{name}/start-again); `addon_update` is a newer version of an add-on that is on, one line for each
    release file (`subject` the add-on whose install takes the file, `names` every one it updates, `text` the version
    here, `version` the one offered; Update is POST /api/packs/{subject}/install and Not now is POST
    /api/packs/{subject}/update/later, with Undo at .../later/undo); `extractor` is a kind of file that
    isn't being read (`file_kind`, and `text` says why), which clears once a file of that kind reads well, or one file
    that couldn't be read for a cause of its own (`subject` its name, `file` the copy kept, `text` why), or, with no
    name, how many more there are (`count`), which goes when it is put away (POST /api/files/unread/put-away with
    `unread`);
    `source_unread` is a watched source that has failed for longer than its usual gap (`source` its id, `subject` its
    label, `problem_kind` the kind of failure, `text` what went wrong and what to do, `waiting_since` when it was last
    read, or first tried when it never was), which clears once it is read again; `todo_now` is one of the
    person's own to-dos that is for today (its id in `actions`, its words in `text` and `subject`): with `state` due it
    is due today (`due`, and `at` when it is due at a meeting of today), with `state` urgent somebody says it can't wait
    and it has no day (`person`, or `sender` the name as written); what `ui.today.due_lines` of them leave over is one
    line, `count` of them, each one's line in `parts` and `state` mixed when both sorts are in it; its choices are the
    action's own routes; `promise` is one open action that
    needs a look: the person's own past its date, or one someone else owes with its date near or past, or with none and
    nothing heard for a while (its id in `actions`, its words in `text` and `subject`, its day in `due`, none when it is
    undated, `waiting_days` past that day, below zero while it is ahead, or days with nothing heard when undated, and
    `person`, the one to chase, none when it is the person's own; its choices are the action's own routes and GET
    /api/promises/{id} says why it exists); `reminder` is an open action whose reminder has reached the person (its id
    in `actions`, its words in `text` and `subject`, `at` the moment it was set for, `late` when it came due while the
    app or the computer was not running, and `snoozes` the choices that still have a time, each with the moment it
    moves the reminder to; a snooze is POST /api/reminders/{id}); `reminder_digest` is the reminders that waited, shown
    together: those that fell in quiet hours (`late` false) or, when the person chose one summary, those missed while
    the computer slept (`late` true), each in `reminders`; `reply` is a reply the person owes, one open action (its id
    in `actions`, its words in `text`, the message's `subject`, who it is to in `person` or, for nobody known, `sender`
    as written, and the drafted `reply` with `reply_reviewed`; Copy reply and Edit are POST /api/actions/{id}/reply, No
    reply needed is POST /api/actions/{id}/drop and Answered another way is POST /api/replies/{id}/answered, each with
    Undo); `work_draft` is what the assistant wrote for one to-do and waits to be used or dropped (`draft` its version,
    looked over with GET /api/text-versions/{id}/review); `sent_check` asks whether a message the person copied went
    out (`sent_copy` its copy's id, `person` who it
    was for, `questions` and `actions` what it covered; the answers are POST /api/copies/{id}/settle with `how`,
    each undone by POST /api/copies/{id}/unsettle; it is there only while a sent folder is being read and no sent
    message has matched the copy); `since_yesterday` is what the assistant or a rule did that the person hasn't looked
    over, one line for all of it (`count` entries, counted by act in `outcome`; Look over opens GET
    /api/since-yesterday, and opening it is POST /api/since-yesterday/seen);
    `escalate` suggests asking someone else about one thing (`text` its words, in `questions` or `actions` its id,
    `person` who hasn't answered, `count` the follow-ups it has had, `waiting_days` the days since the last word; Pick
    who is POST /api/questions/{id}/reroute for a question and POST /api/records/edit on the action's owners for an
    action, each with Undo; nothing is ever sent); `capacity` says the to-dos due today need more time than the calendar
    leaves (`minutes` free, `needed_minutes` needed, `count` to-dos proposed to move with their ids in `actions`, and in
    `due` the day to offer; the proposal is GET /api/capacity and each move is the person's own date change, with Undo);
    `clash` is two meetings that overlap or leave too little time to get from one place to the next (`state` overlap or
    travel, `minutes`, `text` and `other` the two titles, `due` the day and `at` the later one's start,
    `entry` the entry to open); `tie` is a calendar entry proposed for an open to-do whose words and the entry's
    title contain one another on its day (the to-do's id in `actions` and its words in `text`, the entry in `entry`
    and its title in `other`, `due` the day; Tie it is POST /api/actions/{id}/tie and Not this is
    POST /api/actions/{id}/not-this, both with Undo); `attention` is the question of whether to quiet a kind of
    suggestion the person keeps putting off (the kind in `text`, how many times in `count`, `state` quiet or stopped;
    Quiet them is POST /api/attention/{kind}/quiet or /stop, Keep showing is POST /api/attention/{kind}/keep, both
    with Undo); `stale` is the person's own open to-dos nobody has touched for
    `ui.today.stale_after_days` (`count` of them, their ids in `actions`, `waiting_days` the oldest's days untouched;
    Look over opens GET /api/open-items narrowed to them); `pattern` is
    something the person keeps putting off (`state` moved, redated or replies; `count` how many times or how many
    replies, `text` the first to-do's words, `person` who the replies are owed to, the to-dos' ids in `actions`) with
    its `choices`; a `stale` line also carries `choices`; `unfiled` is
    what the assistant filed under no project (`count` items, never zero: with none there is no line; they are listed
    by GET /api/unfiled; `state` which_side when a business is set, so the line is the one question of which side
    they belong to, the business's name in `subject`); `nudge` is the one follow-up line for a person the person is
    waiting on (`person`, `count` their items, `overdue` how many are past their date with the oldest in `due`,
    `waiting_days` the longest wait; it opens the one message to them, GET /api/followups); `backup` is no backup
    that works, or one place that is behind (`state`: unset, never, failed, overdue, smaller or settings, whose copy
    holds settings that can't be used, with why in `text`; `age_hours` since the
    last copy that worked there, and with more than one place its name in `subject`; Back up now is POST /api/backup);
    `invitation` is a calendar entry that came as an invitation, has not been answered and starts within
    `steward.meetings.invitation_days_ahead` days (`event`, its title in `text`, who invited in `subject`, `at` when it
    starts; it opens the entry's page, where Accept, Maybe, Decline and Propose a time draft the answer for the
    person's yes, and it goes once the person has answered); `meeting_prep` is a calendar entry with other people on it
    that starts soon (`event`, its title in `text`, `at`
    when it starts, `names` the known people coming, `count` how many others are on it and `open_items` how many things
    are open with them; it opens GET /api/meetings/{id}/prep and goes when the entry starts); `meeting_capture` is an
    entry with other people on it that has ended with nothing written down (`event`, `text`, `at` when it ended; it
    goes when the person writes down what happened or says there is nothing to note, POST /api/meetings/{id}/capture);
    `quiet_promise` is an open promise with no news for `steward.people.quiet_promise_days` (its id in `actions`, its
    words in `text`, `person` to follow up with, `state` to when the person promised it to them and from when they
    promised it to the person, `due` and `waiting_days` with no news; GET /api/people/{id}/memory says what else is
    open with them); `whose` asks who something is from, or which side they are on, for `count` items made with their
    place left open (their words in `names`, the first in `text`; `state` new, who, side, sender or item, `subject` the
    sender as the message names them, `sender_address`, `person` once they are known; it opens GET /api/whose and is
    answered with POST /api/whose/answer, with Undo); `same_person` asks whether two are one person: `person` with the
    name in `subject` is the entry that would stay, `other` the second entry's name or the name a sender writes under
    (with `sender_address`), `state` why it is asked (name, address, fits) and `text` what they share (GET
    /api/same-person, answered with POST /api/same-person/answer, with Undo); `terms` is the questions the
    assistant asked about unknown words,
    as one line (`count` of them, their ids in `questions`; each is answered or dropped with the question routes, and a
    dropped one is never asked again); `project_ending` is an ending of the project named in `subject` that was read
    from an input and waits for the person, with the open items it would drop (`count`, their ids in `actions` and
    `questions`); the changeset is in `changeset` and the held op in `op`; GET
    /api/changesets/{id}/ops/{index}/project-ending lists the items to keep and what the add-ons leave open, and POST to
    it keeps the ticked items and ends the project with the rest; `endings` is the to-dos one message asks to close or
    drop, each with a plain yes or no (`count` of them, their ids in `actions`, the held line of each in `parts`),
    answered with POST /api/changesets/{id}/endings."""

    key: str = Field(description="Stable while the thing it stands for waits.")
    group: Literal["decide", "risk", "review", "send", "setup"]
    kind: Literal[
        "decision",
        "question",
        "who_is",
        "owner",
        "held",
        "go",
        "first_go",
        "catch_up_go",
        "intake_go",
        "older_read",
        "source_older_copy",
        "source_gone",
        "side_needed",
        "whose",
        "same_person",
        "draft_offer",
        "person_side",
        "intake_review",
        "batches",
        "batch_item",
        "refused",
        "no_effect",
        "restart",
        "stuck",
        "handover",
        "failed",
        "paused",
        "limit",
        "borrow",
        "offline",
        "overdue",
        "todo_now",
        "promise",
        "reminder",
        "reminder_digest",
        "reply",
        "sent_check",
        "work_draft",
        "account_check",
        "switch_failed",
        "account_move",
        "sent_folder",
        "folder_rename",
        "model_watch",
        "model_moved",
        "cost_gap",
        "cost_read_failed",
        "identity",
        "work_access",
        "credential",
        "no_account",
        "pack_tier",
        "backup",
        "extractor",
        "slow_work",
        "failing_step",
        "ended",
        "addon_off",
        "addon_update",
        "forget_unfinished",
        "source_unread",
        "review",
        "rule_review",
        "people_offers",
        "send",
        "sends",
        "nudge",
        "escalate",
        "stale",
        "needs_date",
        "capacity",
        "clash",
        "tie",
        "guests",
        "same",
        "attention",
        "unfiled",
        "moved",
        "since_yesterday",
        "invitation",
        "called_off",
        "called_off_todos",
        "meeting_prep",
        "meeting_capture",
        "quiet_promise",
        "date_reminder",
        "answer",
        "area",
        "pattern",
        "terms",
        "project_ending",
        "endings",
        "restore",
        "update",
        "updated",
    ]
    count: int
    fact: str | None = Field(
        None,
        description="For a date_reminder line: the id of the dated fact it is about; `due` is its day, `state` its "
        "kind (deadline, renewal, expiry, warranty or bill), `at` the moment of the reminder and `text` the fact.",
    )
    promised: bool | None = Field(
        None,
        description="For a quiet_promise line: whether somebody said they would do it. False when it was only asked "
        "for, so the line says whom it is for and not that it was promised.",
    )
    asks: Literal["act", "use"] | None = Field(
        None,
        description="For a date_reminder line: what the day asks of the person, as the assistant read it. act: they "
        "have to do something by then. use: something of theirs runs out then that they may use. None when nobody "
        "said; then nothing on the line says that something is due.",
    )
    plain: ScreenText | None = Field(
        None,
        description='For a date_reminder line: the day in a few everyday words, which the day itself follows ("Your '
        'library card ends" and then "today"). None when the assistant gave none; `text` is then shown.',
    )
    event: str | None = Field(
        None,
        description="For an invitation, meeting_prep or meeting_capture line: the id of the calendar entry; its page "
        "is GET /api/meetings/{id}/prep and what happened at it is written down with POST /api/meetings/{id}/capture.",
    )
    open_items: int | None = Field(
        None, description="For a meeting_prep line: how many things are open with the people coming."
    )
    minutes: int | None = Field(
        None,
        description="For a capacity line: the working minutes left today that no meeting takes. For a clash line: the "
        "minutes the two meetings overlap, or that the travel time between them falls short by.",
    )
    needed_minutes: int | None = Field(
        None, description="For a capacity line: the effort, in minutes, of the to-dos due today or late."
    )
    other: str | None = Field(
        None, description="For a clash line: the title of the second meeting; `text` is the first."
    )
    entry: str | None = Field(
        None, description="For a clash line: the calendar entry to open, when one is kept for the first meeting."
    )
    source_name: str | None = Field(
        None, description="For a clash line: the calendar the first meeting comes from; none for the app's own."
    )
    other_source_name: str | None = Field(
        None, description="For a clash line: the calendar the second meeting comes from; none for the app's own."
    )
    starts: str | None = Field(
        None, description="For a clash line: when the first meeting starts, on the person's clock."
    )
    ends: str | None = Field(None, description="For a clash line: when the first meeting ends, on the person's clock.")
    other_starts: str | None = Field(None, description="For a clash line: when the second meeting starts.")
    other_ends: str | None = Field(None, description="For a clash line: when the second meeting ends.")
    other_entry: str | None = Field(
        None, description="For a clash line: the calendar entry to open, when one is kept for the second meeting."
    )
    occurrence: str | None = Field(
        None,
        description="For a line about one date of the person's own repeating entry (`event`, or `entry` for a clash): "
        "when its rule had that date, as ISO 8601 text. The entry's prep, its prep note and what happened at it are "
        "asked for by it, and a change to that date names it.",
    )
    other_occurrence: str | None = Field(
        None, description="For a clash line: the same for the second meeting (`other_entry`)."
    )
    event_page: str | None = Field(
        None,
        description="For a clash line: the page of what its calendar says about the first meeting (the event and the "
        "date of it), when the app keeps no entry for it.",
    )
    other_event_page: str | None = Field(
        None, description="For a clash line: the same for the second meeting, when the app keeps no entry for it."
    )
    calendar_link: str | None = Field(
        None, description="For a clash line: the first meeting's address in its calendar, shown with its real domain."
    )
    other_calendar_link: str | None = Field(
        None, description="For a clash line: the second meeting's address in its calendar, shown with its real domain."
    )
    travel_minutes: int | None = Field(
        None,
        description="For a clash line where the meetings are in different places: the travel time the app asks for "
        "between them, so the line can say how much time is between them and how much is needed.",
    )
    place: str | None = Field(None, description="For a travel clash line: where the first meeting is, when it says.")
    other_place: str | None = Field(
        None, description="For a travel clash line: where the second meeting is, when it says."
    )
    overdue: int | None = Field(
        None, description="For a nudge line: how many of its items are past their date; `due` is the oldest of those."
    )
    due_items: list[NudgeDueItem] = Field(
        default_factory=list,
        description="For a nudge line: its to-dos that are overdue or due within the follow-up window, earliest "
        "first. The line names the first two with their days; a line with none reads as waiting.",
    )
    replies: int | None = Field(
        None,
        description="For a promise or nudge line: how many replies that didn't answer its promise has had since the "
        'line began (the most of its promises, for a nudge). The line says it: "replied twice without a date".',
    )
    age_hours: float | None = Field(
        None, description="For a backup line: the hours since the last backup that worked; none when none has."
    )
    text: str | None = Field(None, description="The decision, question, name or held item in one line.")
    title: ItemTitle | None = Field(None, description="The input the line is about.")
    person: str | None = Field(None, description="Whom the line is about (send, nudge).")
    person_name: str | None = None
    drop_notes: DropNotesView | None = Field(
        None,
        description="For a line about one action: the people it reached (told or chased): who gets a note when it is "
        "dropped and who has no address on file. None when nobody.",
    )
    project: str | None = None
    project_name: str | None = None
    side_name: str | None = Field(
        None,
        description="The side it is filed on directly, when it is in a side and in no project of it; its project "
        "name is then empty.",
    )
    parent_name: str | None = Field(None, description="The name of the project its project is part of, if any.")
    notes: str | None = Field(
        None,
        description="For a line about one action: that action's notes, which the screen shows on hover and in the "
        "inspector.",
    )
    side: str | None = Field(
        None,
        description="Which side the line is on, from its project: the id of that side's top project (the "
        "personal project's or another side's), or none for neither (the screen's side filter shows such lines "
        "under every choice).",
    )
    sides: list[str] = Field(
        default_factory=list,
        description="For a line about entries or messages on more than one side (a clash between two calendars that "
        "serve different sides): the ids of every side it is on. The screen's side filter shows it under each of them. "
        "Empty for a line that is on one side or none, which `side` says.",
    )
    holds: list[str] = Field(
        default_factory=list,
        description="For a clash line, the key of every clash in its run (the line's own `key` is its first). A side's "
        "briefing names a clash by its own key, so the screen opens the line that holds it. Empty for any other line.",
    )
    views: list[str] = Field(
        default_factory=list,
        description="The ids of the views its project is in (design 6.32); empty when its project is in none. A view "
        "only changes what a screen shows.",
    )
    area: str | None = Field(
        None,
        description="Which area of life the line is in, from its project: the id of that area's project, or none "
        "for a line in no area, which Today's area filter shows only under All.",
    )
    area_name: str | None = Field(None, description="The area's name, for the tag on the line.")
    due: date | None = None
    needed_by: str | None = Field(
        None,
        description="For a question or decision: when it is needed by, a day (YYYY-MM-DD) or a day with a time "
        "(YYYY-MM-DDTHH:MM), as the person or the source said it. The queue is in the order of these times.",
    )
    blocks: list[QueueBlock] = Field(
        default_factory=list,
        description="For a question or decision: the open work that waits on it, which its row names.",
    )
    ahead_of_undated_risk: bool | None = Field(
        None,
        description="Whether the line ranks ahead of an undated At-risk line: the screen draws the rows it adds of "
        "that kind (accounts that aren't being read) right after the lines marked so.",
    )
    waiting_days: int | None = None
    waiting: ScreenText | None = Field(None, description="Why the work stopped, in plain words.")
    subject: str | None = Field(
        None,
        description="The one thing's own words when a review or overdue line covers exactly one, which the screen "
        "uses as the line's title; null when the line groups several.",
    )
    request: str | None = None
    changeset: str | None = None
    question: str | None = None
    op: int | None = Field(None, description="The held item's index in its changeset.")
    actions: list[str] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)
    outcome: dict[str, int] = Field(
        default_factory=dict,
        description="What needs a look, counted: actions_added, questions, drafts; and held, refused. Facts, sources "
        "and notes are filed quietly and never counted.",
    )
    did: ReviewDid | None = Field(
        None,
        description="For a review line that covers one applied op: what it did, as the op's name and the item's own "
        "words, which the screen says in the past tense; null when the line groups several.",
    )
    draft: str | None = Field(
        None, description="For a `batch_item` that is a draft: the drafted text, shown so it can be approved."
    )
    quote: str | None = Field(
        None,
        description="For a `batch_item`: the exact words of the input the item rests on, shown when the review opens "
        "the item's evidence; null when the op carries none.",
    )
    evidence_source: str | None = Field(
        None,
        description="For a `batch_item`: the id of the input the `quote`'s words are in, or that a `refused` one was "
        "found in (GET /api/sources/{id}).",
    )
    not_added: NotAddedView | None = Field(None, description="For a `refused` `batch_item`: why it couldn't be added.")
    assistant_settles: bool | None = Field(
        None,
        description="The assistant's own continuing work can answer this line's question (the items it asks about get "
        "filed or closed as more is read): when it leaves unanswered by the person, the screen says the assistant "
        "worked it out.",
    )
    settled: Literal["dropped", "done", "answered", "gone"] | None = Field(
        None,
        description="For a `batch_item` whose to-do or question is no longer as the assistant made it: where it stands "
        "now, so the review says so and offers no Correct; null while it is as made.",
    )
    settled_by_you: bool | None = Field(None, description="With `settled`: the person's own hand did it.")
    settled_change: str | None = Field(
        None, description="With `settled`: the change that did it; Undo takes back its op `settled_op` alone."
    )
    settled_op: int | None = Field(
        None, description="With `settled_change`: the op in that change that settled it, the only one Undo takes back."
    )
    record: RecordReference | None = Field(
        None,
        description="For a row of a batch: the to-do or question the assistant made, so its words open it; for a "
        "`refused` one, the person's own to-do in the same words, so there is never a second.",
    )
    person_you: bool | None = Field(None, description="The line's `person` is the person using the app, shown as You.")
    copies: int | None = Field(
        None,
        description="For a held line: how many messages made the same proposal when it is shown once (the one answer "
        "applies to every copy); none or 1 when only one did.",
    )
    deciding: list[str] = Field(
        default_factory=list,
        description="For a review line: the keys of the lines under Decide that ask about its own held ops, which the "
        "line leaves out of its count and the screen links to.",
    )
    what: Literal["action", "question", "draft", "refused"] | None = Field(
        None,
        description="For a `batch_item`: whether it is a to-do, a question or a draft the assistant made, or "
        "something it found that could not be recorded (`refused`).",
    )
    items: list[QueueLineView] = Field(
        default_factory=list,
        description="For a batch to look over (review, intake_review): what in it needs a look, one `batch_item` line "
        "for each (its `what` says which kind; `request`, `changeset` and `op` say where it came from) "
        "and a `held` line for each thing that waits for the person's yes, answered where it is.",
    )
    parts: list[QueueLineView] = Field(
        default_factory=list,
        description="For `batches`: the review and intake_review lines folded into it, oldest first. For a who_is line "
        "whose answer settles several messages: the other messages' lines, `count` counting this one too. For an "
        "`endings` line: the held line of each to-do, all of them.",
    )
    changesets: list[str] = Field(
        default_factory=list,
        description="For a batch to look over, and `batches`: the changesets Dismiss lets go "
        "(POST /api/changesets/dismiss, undone by POST /api/changesets/bring-back).",
    )
    untrusted: bool = Field(False, description="Built from outside content.")
    estimate_usd: float | None = Field(
        None,
        description="The estimated cost of everything the line starts (first_go, catch_up_go, intake_go), when any has "
        "a price.",
    )
    estimate_max_usd: float | None = Field(
        None, description='With `estimate_usd` on intake_go: the most the work could cost ("at most").'
    )
    unpriced: int = Field(
        0, description="How many of the things the line starts have no price (first_go, catch_up_go, intake_go)."
    )
    account: str | None = Field(None, description="The AI account waiting for its limit to reset (paused).")
    subscription: bool | None = Field(
        None,
        description="The paused account is a subscription (a command-line agent, or one marked flat-rate): with no "
        "reset given, its plan's allowance is used up rather than its credit. Left out for a pay-per-use account.",
    )
    hold_cause: Literal["auth", "signed_out", "no_key", "unsupported", "too_long", "unsafe"] | None = Field(
        None,
        description="Why the account is held when it isn't a usage limit: it refused its key (auth), its sign-in ended "
        "(signed_out), its key wasn't found (no_key), the service no longer lets the program run with this kind of "
        "account (unsupported), its model holds less than one read takes (too_long), or its check hasn't shown its "
        "tools are off (unsafe). The work waiting on it goes on once a check of the account passes or the accounts "
        "change. Left out for a usage limit.",
    )
    until: datetime | None = Field(
        None,
        description="When the account's limit resets and the work waiting on it runs again by itself (paused), when "
        "the spending limit that holds the work lifts (limit), or "
        "when the line comes back if the person says Not now (rule_review), on the person's own clock (their time "
        "zone).",
    )
    waiting_since: datetime | None = Field(
        None,
        description="When the oldest request waiting for the network began waiting (offline), on the person's own "
        "clock (their time zone).",
    )
    ready_since: str | None = Field(
        None,
        description="For a send line: the day (a date) the oldest of the messages to send became ready to send, where "
        "the workspace is; the screen says it only when it is before today.",
    )
    state: (
        Literal[
            "diverged",
            "chosen",
            "unreadable",
            "newer",
            "unread",
            "elsewhere",
            "taken",
            "changed",
            "level",
            "unset",
            "folder_missing",
            "unlocked",
            "due",
            "urgent",
            "mixed",
            "none",
            "key_pending",
            "place_asked",
            "never",
            "smaller",
            "settings",
            "failed",
            "overdue",
            "name",
            "address",
            "fits",
            "first_day",
            "read",
            "handed",
            "note",
            "mail",
            "which_side",
            "new",
            "who",
            "side",
            "sender",
            "item",
            "newer",
            "price",
            "to",
            "from",
            "overlap",
            "travel",
            "deadline",
            "renewal",
            "expiry",
            "warranty",
            "bill",
            "moved",
            "redated",
            "replies",
            "quiet",
            "to_check",
            "stopped",
            "backups",
            "workspace",
            "pending",
            "restored",
            "not_restored",
            "no_person",
            "own",
            "connected",
            "mail",
            "no_agenda",
            "manual",
            "highlights",
            "auth",
            "no_key",
            "quota",
            "rate_limited",
            "provider_down",
            "timeout",
            "offline",
            "invalid_output",
            "other",
            "offered",
            "drafting",
            "drafted",
        ]
        | None
    ) = Field(
        None,
        description="For a decision line: unread when it tells of what a read couldn't fetch, so there is nothing to "
        "answer. For a draft_offer line: offered (the person decides), drafting (the draft is being written) or "
        "drafted (the pending message is in `offer_act`). For a date_reminder line: the kind of day, deadline, "
        "renewal, expiry, warranty or bill. For a "
        "cost_read_failed line: why the reads failed (auth, no_key, quota, rate_limited, provider_down, timeout, "
        "offline, invalid_output or other). For a "
        "clash line: overlap (the two meetings overlap) or travel (they are in different places with "
        "less than the configured travel time between them). For a model_watch line: newer (a newer model of a tier's "
        "family exists) or price (a tier's current model went up in price). For a handover line: diverged (this "
        "computer and the synced folder each changed; the person chooses which copy to keep), chosen (the choice "
        "waits for the restart), unreadable (the folder's history can't be read, so the app opened on this computer's "
        "copy and syncing is paused until a start reads it cleanly; `text` is the refusal's own words) or elsewhere "
        "(another computer opened the workspace, so this copy stopped writing to the folder) or taken (another copy of "
        "the app took the workspace over, so nothing more is saved here). Otherwise `text` is the other "
        "computer's name. For an "
        "identity line: changed (the agent's sign-in is a different one than the one recorded) or level (its sign-in "
        "isn't set for the level of the work waiting). For a backup line: unset (no backup folder is chosen), never (a "
        "folder, and no backup has worked yet), failed (the last try failed and none has worked) or overdue (the last "
        "one that worked is older than it should be; `age_hours` says how old). For an unfiled line: which_side when a "
        "business is set, so the line asks which side the items belong to, once, for all of them. For a quiet_promise "
        "line: to (the person promised it to them) or from (they promised it to the person). For a pattern line: "
        "moved (one of the person's own to-dos whose day has moved again and again), redated (a promise they made, "
        "moved the same way) or replies (the same person was owed `count` replies). For a folder_rename line: backups "
        "or workspace, which folder is offered a rename. For a restore line: pending (a restore waits for the "
        "restart that swaps it in), restored (the swap was made; `text` is the folder holding what was there before) "
        "or not_restored (it wasn't; `text` says why and the workspace is as it was). For a refused or failed line "
        "that stands for several requests with one cause: no_person when no one is set as the person the app is for. "
        "For a called_off line: own (the person's own entry), connected (a connected calendar holds it) or mail (the "
        "assistant called it off because a mail cancels the booking it was made from). For a todo_now line: due (it is "
        "due today), urgent (somebody says it can't wait) or, for the line of several, mixed (some of each).",
    )
    choices: list[str] = Field(
        default_factory=list,
        description="For a side_needed line: the ids of the person's sides to pick from, in order, with their own "
        "names in `names` in the same order; the pick is POST /api/requests/{request}/pick-side. "
        "For an area line whose items say more than one side: the ids of those sides; the "
        "pick is POST /api/areas/keep. "
        "For a person_side line: the ids of the sides the person is on, with their names in `names`; the pick is "
        "POST /api/people/{person}/facts-side with one of them or `all` (every side). "
        "For a pattern line and a stale line: the choices it offers, in order, each acting at once with "
        "Undo (POST /api/suggestions/choose, which names the line's key and the choice): drop, weekly, hold, "
        "no_reply, leave, keep or snooze. The first is the line's main button.",
    )
    offer_seen: str | None = Field(
        None,
        description="For a draft_offer line: the version of the offer the person is shown; their Create draft "
        "(POST /api/actions/{id}/create-draft) carries it back, and the server refuses it when the recipient or the "
        "to-do's side changed since.",
    )
    offer_act: str | None = Field(
        None, description="For a draft_offer line whose draft exists: the id of the pending message."
    )
    rules: list[str] = Field(
        default_factory=list, description="For a rule_review line: the ids of the rules flagged, most present first."
    )
    stable_size: int | None = Field(
        None,
        description="For a rule_review line: the size of what every run is sent, in characters, on the latest run.",
    )
    stable_budget: int | None = Field(
        None, description="For a rule_review line: the size that section may be before rules move out of it."
    )
    moved: int | None = Field(
        None,
        description="For a rule_review line: how many rules the latest run had moved out of the always-sent part, so "
        "they go only to the runs they cover.",
    )
    days: int | None = Field(
        None,
        description="For a rule_review line: how many days the flagged rules have been given and never applied. For "
        "an intake_go line: how many days back the source's mail was read; none when it holds no mail.",
    )
    file_kind: str | None = Field(
        None,
        description="For an extractor line: the kind of file that isn't being read (document, spreadsheet, "
        "presentation, pdf or text), or the label an add-on gave its own kind. `text` says why. For a source_gone "
        "line: `event` when what the source lacks are a calendar's events, not a folder's files.",
    )
    file: str | None = Field(
        None, description="For an extractor line about one file: the id of the copy kept, when one was."
    )
    unread: list[str] = Field(
        default_factory=list, description="For an extractor line about files: the files Put away and its Undo name."
    )
    source: str | None = Field(
        None,
        description="For a source_unread, source_older_copy or source_gone line: the watched source's id; its label is "
        "in GET /api/watch. A source_older_copy line (`waiting_since` is when the newer copy was last read) is "
        "answered by POST /api/watch/{id}/accept-copy; a source_gone line (`count` files a folder read, or events "
        "a calendar read, lacked) by POST /api/watch/{id}/removals/confirm or /removals/wait.",
    )
    problem_kind: str | None = Field(
        None,
        description="For a source_unread line: the kind of failure (auth, no_access, not_found, outage, or another "
        "kind a connector reports), which the screen words as what to do; `old_data` for a source whose own data is "
        "older than its normal refresh.",
    )
    days_old: int | None = Field(
        None, description="For a source_unread line of old data: how many days old the source's data is."
    )
    credential_kind: Literal["account", "sign_in"] | None = Field(
        None, description="For a credential line: an AI account's key or an add-on's sign-in."
    )
    credential_name: str | None = Field(
        None, description="For a credential line: the account's short name or the sign-in's name."
    )
    credential_account: str | None = Field(
        None,
        description="For a credential line of a sign-in: the address of the account to sign in again, when the add-on "
        "names its accounts; the button starts the sign-in for that account.",
    )
    places: list[str] = Field(
        default_factory=list,
        description="For a credential line: every place the same credential is used, in plain words.",
    )
    tier: str | None = Field(
        None,
        description="For an account_check line: the tier whose fallback chain holds the account. For a switch_failed "
        "line: the tier that was switched.",
    )
    names: list[str] = Field(
        default_factory=list,
        description="For a switch_failed line: what the check found didn't come out right, by name, the first few. "
        "For a side_needed line and a person_side line: the names of the sides in `choices`, in the same order. "
        "For a sent_folder line that covers several mailboxes: their names. For an addon_update line: the add-ons the "
        "file updates, as its catalog names them.",
    )
    version: str | None = Field(None, description="For an addon_update line: the version offered.")
    mail: list[str] = Field(
        default_factory=list,
        description="For an area line: the subjects of the messages waiting with the offer until it is answered, "
        "newest first, one for the messages of one case, order or saved search.",
    )
    names_told: list[int] = Field(
        default_factory=list, description="For an area line: of how many items each of `names` is one row, in order."
    )
    mail_told: list[int] = Field(
        default_factory=list, description="For an area line: of how many messages each of `mail` is one row, in order."
    )
    sources: list[str] = Field(
        default_factory=list,
        description="For a sent_folder line that covers several mailboxes: the watched sources' ids, one for each. For "
        "an intake_go line: every source of the account its Start sets off.",
    )
    more_coming: bool | None = Field(
        None,
        description="For an intake_go line: older mail is still being looked up, beyond what is counted, and Start "
        "agrees to that as well.",
    )
    model: str | None = Field(
        None, description="For an account_check line: the short name of the account's model in that chain."
    )
    check_failed: bool | None = Field(
        None,
        description="For an account_check line: true when the account's last check failed, false when it was never "
        "checked for that work. For a switch_failed line: true when the check couldn't finish.",
    )
    usd_per_day: float | None = Field(
        None,
        description="For a model_watch or model_moved line: what the change costs per day at the current use, in US "
        "dollars (below zero: less); none when a price isn't known.",
    )
    provider_usd: float | None = Field(
        None, description="For a cost_gap line: what the provider charged over its days, in US dollars."
    )
    app_usd: float | None = Field(
        None, description="For a cost_gap line: what the app worked out for the same days, in US dollars."
    )
    reason: str | None = Field(
        None,
        description="For a model_watch line of a newer model: why it isn't moved to on its own (asks, costs_more, "
        "price_unknown, check_failed or check_cost). For an update line: other_key when its files are signed by a key "
        "the person's settings add, not by the one built into the app; early when it is a version that isn't finished "
        "yet, offered because the person asked for those.",
    )
    candidates: dict[str, str] = Field(
        default_factory=dict,
        description="For a model_watch line of a newer model: the newer model of each tier's family, by tier, to send "
        "with Switch; never shown.",
    )
    suggestion: OwnerSuggestionView | None = Field(
        None,
        description="For an owner line: who the routing entries suggest owns the action and why, and the nearest open "
        "action to fold it into; none when nothing applies.",
    )
    at: datetime | None = Field(
        None,
        description="For a reminder line: when it was set for, on the person's own clock (their time zone). For a "
        "source_older_copy line: when the older "
        "copy the source serves was made.",
    )
    said: str | None = Field(
        None,
        description="For a decision or question line: the words the person last answered it with, when they changed "
        "nothing and the question is still open.",
    )
    since: datetime | None = Field(
        None,
        description="For a backup line whose folder isn't there: when the newest copy on this computer was made, on "
        "the person's own clock (their time zone).",
    )
    late: bool | None = Field(
        None,
        description="For a reminder line: true when it came due and was not shown in time. For a reminder_digest "
        "line: true when it lists reminders that were missed, false when it lists those that waited for quiet hours "
        "to end.",
    )
    asleep: bool | None = Field(
        None,
        description="For a late reminder line, or a reminder_digest line of missed ones: true only when the app knows "
        "it was not running (the computer asleep or the app closed) when each came due. Otherwise the screen says "
        "only that the reminder is overdue.",
    )
    snoozes: list[SnoozeChoiceView] = Field(
        default_factory=list,
        description="For a reminder line: the snooze choices that still have a time, in order, each with the moment it "
        "resolves to. A choice with no time left today is not listed.",
    )
    snooze_days: list[SnoozeDayView] = Field(
        default_factory=list,
        description="For a quiet_promise line: the days it can be snoozed for, each with the day it comes back "
        "(POST /api/quiet-promises/{id}/snooze, taken back by POST /api/suggestions/not-now/{signal}/undo). For a "
        "date_reminder line: the days Remind me later offers (POST /api/suggestions/not-now with `until`).",
    )
    ways: list[Literal["leave_name", "done", "later", "not_needed"]] = Field(
        default_factory=list,
        description="How the person can put the line away, beyond the buttons of its own kind. leave_name: leave the "
        "name it asks about as it is written (POST /api/questions/{id}/answer with `leave`). later: it goes and comes "
        "back by itself (POST /api/suggestions/not-now). done and not_needed: a dated fact that is dealt with, or that "
        "the person doesn't need (POST /api/date-reminders/put-away). Each has Undo.",
    )
    reminders: list[ReminderItemView] = Field(
        default_factory=list, description="For a reminder_digest line: the reminders it lists, oldest first."
    )
    reply: str | None = Field(
        None,
        description="For a reply line: the reply the assistant drafted, none when no recorded fact holds the answer.",
    )
    secret_left_out: bool | None = Field(
        None,
        description="Whether a password, a code or an account number was left out of the drafted reply.",
    )
    reply_reviewed: bool | None = Field(
        None,
        description="For a reply line: whether the person has approved or written the reply; until then it is a draft.",
    )
    reply_asks: str | None = Field(
        None,
        description="For a reply line: what the message asks, in the assistant's own recorded words; none when it "
        "recorded none (the screen then shows `reply_message`, marked as from outside).",
    )
    reply_message: str | None = Field(
        None,
        description="For a reply line: the first lines of the message's own new text, outside words, shown beside the "
        "reply box; none when the message can't be read.",
    )
    origin: Origin | None = Field(
        None,
        description="For a reply line: where the message can be opened, its page in its service or its saved text.",
    )
    sender: str | None = Field(
        None, description="For a reply line to nobody known: who the message is from, as the message writes it."
    )
    sender_address: str | None = Field(
        None, description="For a reply line to nobody known: the address the message is from."
    )
    sender_alike_name: str | None = Field(
        None,
        description="For a reply line to nobody known: the name of the person on file whose name the message gives, "
        "when it came from an address that isn't theirs.",
    )
    reply_unread: str | None = Field(
        None,
        description="For a reply line to nobody known: the assistant's draft, which may say what the records hold. "
        "`reply` is empty until the person has read it and kept it (POST /api/actions/{id}/reply with its words). The "
        "same for a message that can't be read.",
    )
    reply_from: list[ReplyFactView] = Field(
        default_factory=list,
        description="For a reply line: the facts the draft's answer comes from, for the person alone; never part of "
        "the reply.",
    )
    reply_needs: str | None = Field(
        None,
        description="For a reply line with no draft: what the person has to add, in a few words that finish \"You'll "
        'need to add ..."; none when the assistant said nothing of it.',
    )
    sender_unsaid: bool | None = Field(
        None,
        description="For a reply line: nothing says who asked, as the message names nobody or can't be read. The line "
        "says so.",
    )
    reply_address: str | None = Field(
        None,
        description="For a reply line: where a reply goes, when the message asks for replies at another address than "
        "the one it is from.",
    )
    reply_actions: list[str] = Field(
        default_factory=list,
        description="For the question of who something is from: the to-dos among what waits on it that are replies "
        "owed, whose drafts can be read before it is answered (GET /api/actions/{id}/reply).",
    )
    reply_leaves_out: list[str] = Field(
        default_factory=list,
        description="For a reply line: who on the message a reply to everyone can't reach, as their address can't be "
        "read, each as the message wrote them.",
    )
    stance: Literal["manage", "alongside", "report_to", "watch"] | None = Field(
        None,
        description="For a promise line someone else owes: who they are to the person (design 6.34). The screen says "
        "Chase for manage and alongside, and Waiting on, with no follow-up, for report_to; null for the person's own.",
    )
    draft: str | None = Field(
        None, description="For a work_draft line: the version of the to-do's text the assistant wrote that waits."
    )
    sent_copy: str | None = Field(
        None, description="For a sent_check line: the id of the copy the person is asked about."
    )
    after_move: AfterMove | None = Field(
        None,
        description="For a question the person was asked after something moved, and for the moved line that groups "
        "several: the move it came after. A moved line's `questions` are its rows and `changeset` is the follow-on "
        "run's change.",
    )
    replaces: list[str] = Field(
        default_factory=list,
        description="For a line that follows from the person's answer to another (which side someone is on), or a "
        "review line that redoes work the person sent back: the keys of the lines it takes the place of, so a screen "
        "that had one of them open follows it to this line.",
    )
    held: HeldAsk | None = Field(
        None,
        description="For a held line that rests on an inference or would drop something that reached someone: the "
        "question it asks. Keeping things as they are is POST /api/changesets/{id}/ops/{index}/decline.",
    )
    made_by: MadeBy | None = Field(
        None,
        description="For a line about one item: who made it, read from the change that made it and the item itself, "
        "for the inspector to say (never put in anything copied, shared or sent). None for a line about several "
        "things and for an item no maker is known for.",
    )


class FirstGoStarted(BaseModel):
    started: int = Field(description="How many runs the first go started.")


class CatchUpStarted(BaseModel):
    started: int = Field(description="How many learning runs for the catch-up list the go started.")


class FirstPromise(BaseModel):
    """One open promise on the walkthrough's first-result screen: its words, who owes it (in the owner format, `mine`
    when the person does), to whom, its day and the exact words it was read from."""

    action: str
    text: str
    owner: str
    mine: bool
    promised_to: list[str]
    due: date | None = None
    quote: str | None = None


class FirstFollowUp(BaseModel):
    """The one follow-up ready to copy on the first-result screen: whom it is to (`person`, a person id), and the
    message the Follow-ups screen composes for them. Copying it is POST /api/followups/{person}/mark-sent."""

    person: str
    name: str
    message: str
    to_send: int


class FirstFolder(BaseModel):
    """One source the first result reads: its `name` (its label), the mailbox `folder` its settings name, whether it
    holds the person's own `sent` mail, how its latest try went (`outcome`: read, failed, offline, throttled or
    not_yet) and the day mail is read from (`from_date`, none for a source that isn't mail)."""

    source: str
    name: str
    folder: str | None = None
    sent: bool
    outcome: Literal["read", "failed", "offline", "throttled", "not_yet"]
    from_date: date | None = None


class FirstPlace(BaseModel):
    """The sources of one kind read as one account on the first-result screen: `account` is its label (none when it
    isn't known), and `missing_sent` says a mail account reads no sent folder, so promises made in mail the person sent
    can't be found until one is added (Connections: POST /api/watch/{source}/sent-folder)."""

    kind: Literal["mail", "calendar", "other"]
    account: str | None = None
    folders: list[FirstFolder]
    missing_sent: bool


class FirstPromisesView(BaseModel):
    """Where the walkthrough's first result stands. `stage`: no_mail (no mail or calendar is read), no_ai (no AI
    account is chosen), reading (the first read hasn't happened), offer (the look back over the last `days` of mail is
    held for the person's go: `count` items, about `estimate_usd`, `unpriced` of them with no price), working
    (`finished` of `count` done) or ready (up to the setting's number of `promises` and the `more` that aren't shown,
    with one `follow_up` ready when there is someone to send it to). The go is POST /api/setup/first-promises/go."""

    stage: Literal["no_mail", "no_ai", "reading", "offer", "working", "ready"]
    sources: list[str] = Field(description="What is read, by its label.")
    coverage: list[FirstPlace] = Field(
        description="What is read, by kind and account, from the settings the reads use, with how each source went."
    )
    complete: bool = Field(
        description="Every source was read and no mail account lacks its sent folder; false whenever the list could "
        "be missing something."
    )
    days: int | None = Field(None, description="How many days of mail the look back covers; none without mail.")
    count: int = Field(description="The items the look back takes in.")
    finished: int = Field(description="How many of them are done.")
    estimate_usd: float | None = Field(
        None, description="About what the look back costs; none when nothing has a price."
    )
    estimate_max_usd: float | None = Field(
        None, description='The most the look back could cost ("at most"); none when nothing has a price.'
    )
    unpriced: int = Field(description="How many of the items have no price.")
    promises: list[FirstPromise]
    more: int = Field(description="Open promises beyond the ones shown.")
    follow_up: FirstFollowUp | None = None
    messages_read: int = Field(
        0, description="With no promise found: how many messages the look back covered, sent mail included."
    )
    meetings_week: int = Field(0, description="With no promise found: how many meetings fall in the next seven days.")


class IntakeStarted(BaseModel):
    started: int = Field(description="How many requests of the source's intake the go started.")


class OlderReadStopped(BaseModel):
    """What stopping a source's read of older mail did, or what its Undo put back."""

    stopped: bool = Field(
        description="True: the read of older mail is stopped (what it took in stays); false: nothing was stopped, or "
        "Undo set it going again."
    )
    requests: int = Field(
        description="How many of the older mail's requests that had not started were withdrawn, or came back on Undo."
    )


class IntakeSeen(BaseModel):
    requests: list[str] = Field(
        description="The requests of the source's intake marked seen, which Undo "
        "(POST /api/watch/{source}/intake/unseen) gives back."
    )


class IntakeUnseenIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requests: list[str] = Field(description="The requests POST /api/watch/{source}/intake/seen marked.")


class IntakeUnseen(BaseModel):
    restored: int = Field(description="How many requests were put back as not yet seen.")


class LookBackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: int = Field(ge=1, description="How many days further back to look, one of the source's choices.")


class FullReadOptionView(BaseModel):
    """One reach offered for reading mail in full, with what it takes in and about what it costs."""

    days: int = Field(description="How many days back from today.")
    count: int = Field(
        description="Items it takes in beyond what the first read took; 0 when the first read covers it."
    )
    held: int = Field(
        0,
        description="Items the first read already found and holds for the person's go, which choosing any reach "
        "starts. The cost holds theirs too.",
    )
    estimate_usd: float | None = Field(
        None,
        description="About what they cost: the sorting of every message, the full read of the share the sorting keeps "
        "and the cache's price for the repeated part; None when no price is known.",
    )
    estimate_max_usd: float | None = Field(
        None,
        description='The most they could cost ("at most"): every message read in full at the full price. The same as '
        "`estimate_usd` when the account has no cached price and nothing is set aside.",
    )
    unpriced: int = Field(0, description="How many of the items have no price.")
    reaches: bool = Field(True, description="False when the source holds no mail as far back as asked.")
    capped: bool = Field(
        False,
        description="The count stopped at the most one read asks a source for, so there may be more: it reads as "
        '"at least" this many, and the cost as "at least" this much.',
    )
    estimate: bool = Field(
        False,
        description='The count is the source\'s own rough figure, not an exact count: it reads as "about" this many, '
        'and the cost as "about" this much.',
    )
    unknown: bool = Field(
        False,
        description="How many there are isn't known: the source has not been read yet, or the service could not say "
        "(it asked to wait, failed or could not be reached). `most_items` and `most_usd` are then the most the "
        "choice agrees to.",
    )
    most_items: int = Field(
        0,
        description="With `unknown`: the most messages the choice can take in, what the first days hold included.",
    )
    most_usd: float | None = Field(
        None,
        description="With `unknown`: the most they could cost. Work that would go past it waits for a new go. None "
        "when no price is known.",
    )


class FullReadView(BaseModel):
    """The question a first sign-in asks: how far back to read mail in full. Nothing is chosen; `answered` is None
    until the person answers."""

    options: list[FullReadOptionView]
    answered: int | None = Field(None, description='The reach the person chose in days; 0 for "not now".')
    day_stop_usd: float | None = Field(
        None,
        description="The most the assistant starts in a day (the budget's daily limit): the app's own limit on what it "
        "starts, from its estimates, never a limit on what a provider bills.",
    )
    can_start_from_now: bool | None = Field(
        None,
        description="True while the source has not been read: the person can choose to read nothing older than the "
        "moment it is first read (From now on). False once it has been read.",
    )


class FullReadIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: int = Field(
        ge=0,
        description='One of the offered reaches, or 0 for "not now". A reach is the one ask for the source\'s reading: '
        "it is also the go for what its first window holds and for what the older mail brings.",
    )
    from_now: bool = Field(
        False,
        description="With `days` 0, before the source's first read: read nothing older than that read. Its first read "
        "notes everything and hands in nothing. Refused once the source has been read.",
    )


class ReadingCheckRefusalView(BaseModel):
    """One refusing answer the account's gate saw during a reading check: its status and reason code (never the
    service's own words), the wait the service asked for and when it ends."""

    status: int | None = Field(None, description="The answer's status code, when it had one.")
    reason: str = Field(description="The refusal's reason as a code, such as `throttled` or `throttled:rate_limit`.")
    wait_seconds: float | None = Field(None, description="The wait the service asked for; None when it gave none.")
    at: datetime = Field(description="When the answer came.")
    until: datetime | None = Field(None, description="When the wait ends.")


class ReadingCheckView(BaseModel):
    """What a reading check of one account found: the gate's own counts from before the short read to after it."""

    account: str = Field(description="The account's address.")
    asked: int = Field(description="How many of its newest headers the check asked for.")
    read: int = Field(description="How many the account gave.")
    ended: str = Field(
        description="`read` when the account answered, else the kind of the error that stopped the check "
        "(`throttled`, `offline`, `outage`, `auth`, `no_access`, `not_found`)."
    )
    requests: int = Field(description="Requests sent to the account's service, whatever the answer.")
    held: int = Field(
        description="Requests the gate stopped before sending (it was waiting, or the turn was too far off)."
    )
    refusals: list[ReadingCheckRefusalView] = Field(description="The refusing answers, oldest first.")
    waiting_until: datetime | None = Field(
        None, description="When the account's gate opens again, when it is still holding requests."
    )
    pace_per_second: float | None = Field(None, description="The pace the gate settled on, in requests a second.")
    declared_per_second: float | None = Field(None, description="The pace the gate started at.")
    paced_seconds: float = Field(0, description="Seconds requests waited for their turn at the pace.")
    log_line: str = Field(description="The same as one line of codes and numbers, to copy.")


class LookBackView(BaseModel):
    """What looking further back takes in (GET) or took in (POST): the items, what they cost and how far the source
    reaches."""

    days: int
    from_date: date = Field(description="The day asked for: mail from this day on is looked at.")
    count: int = Field(description="Items the look takes in (before: would take in); none that a rule closes.")
    estimate_usd: float | None = Field(
        None,
        description="About what they cost; after the look, what everything held for the source's go costs. None when "
        "no price is known.",
    )
    estimate_max_usd: float | None = Field(
        None, description='The most they could cost ("at most"); None when no price is known.'
    )
    unpriced: int = Field(0, description="How many of the items have no price.")
    reaches: bool = Field(
        description="False when the source holds no mail as far back as asked: `available_from` is where its mail "
        "starts and nothing earlier can be taken in."
    )
    available_from: date | None = Field(None, description="The oldest mail the source has returned, when it is later.")
    taken: int = Field(0, description="After the look: the requests made.")
    started: bool = Field(
        False, description="After the look: they started at once; False when they wait for the go or none was made."
    )
    capped: bool = Field(
        False,
        description="The count stopped at the most one look asks a source for, so there may be more: it reads as "
        '"at least" this many, and the cost as "at least" this much.',
    )
    skipped: dict[str, int] = Field(
        default_factory=dict,
        description="After the look: how many messages it couldn't read, by kind (`too_large`, `other`). A kind with "
        "none is left out.",
    )
    estimate: bool = Field(
        False,
        description='The count is the source\'s own rough figure, not an exact count: it reads as "about" this many, '
        'and the cost as "about" this much.',
    )
    expected: int = Field(0, description="After the look: how many the source said it held of those days.")
    expected_estimate: bool = Field(False, description="After the look: that figure was only an estimate.")
    gave: int = Field(0, description="After the look: how many messages the source gave.")
    short: bool = Field(
        False,
        description="After the look: the source gave fewer than a third of what it said it held, which the screen "
        "says in plain words.",
    )
    stopped: str | None = Field(
        None,
        description="After the look: the service slowed the read down or failed partway (`throttled`, `outage`, "
        "`offline`, or another kind the person has to deal with; `queued` for a full read saved to be read in the "
        "background, `reading` for a slice that left more to read, `first_look` for an answer kept until the source's "
        "first read). What was read is kept; the date moved only over "
        "the days read whole.",
    )
    continues_at: datetime | None = Field(
        None,
        description="After a look that stopped: when the rest is read by itself; none when it waits for the person "
        "or has nothing more to read.",
    )
    gave_up: bool = Field(
        False,
        description="After a look that stopped: it ran out of tries and waits for the person to carry on from Today.",
    )
    unknown: bool = Field(
        False,
        description="The service could not say how many there are (it asked to wait, failed or could not be reached): "
        "no number is shown and the read goes on all the same.",
    )


class OlderCopyView(BaseModel):
    """A source serving an older copy: when that copy was made and when the newer copy served before was last read."""

    made_at: str | None = Field(None, description="When the older copy was made, as the source said.")
    newer_seen_at: str | None = Field(None, description="When the newer copy was last read.")


class RemovalHoldView(BaseModel):
    """What a folder read held back instead of taking as removals (POST /api/watch/{id}/removals/confirm or /wait)."""

    count: int = Field(description="How many files it lacked.")
    known: int = Field(description="How many files it held before.")
    since: str
    waiting: bool = Field(description="The person chose to wait for them to come back.")


class RemovalAnswer(BaseModel):
    """What the person's answer about a held folder read did: how many removals it handed in."""

    count: int


class OlderReadView(BaseModel):
    """A read of older mail that stopped partway and waits to carry on from where it stopped."""

    kind: str = Field(
        description="Why it waits: throttled, outage or offline when it stopped; failed when a page of it couldn't be "
        "worked through here; queued before its first page and reading between slices."
    )
    at: datetime | None = Field(None, description="When it carries on by itself; none once it gave up.")
    gave_up: bool = Field(False, description="It ran out of tries: Today offers to read the rest.")
    taken: int = Field(0, description="Items taken in so far by the read that stopped.")
    tries: int = Field(0, description="Stops in a row without getting further.")
    about: int | None = Field(
        None,
        description="About how many items the read will take in altogether, as the service said when the person "
        "chose the reach; none when it did not say.",
    )


class FirstGoSorting(BaseModel):
    """The sorting run the first go also makes, for mail handed in unsorted while the go was pending."""

    runs: int = Field(description="How many sorting runs the go makes; none when no mail waits for sorting.")
    estimate_usd: float | None = Field(
        None, description="What the runs that have a price cost together; none when none has one."
    )
    unpriced: int = Field(0, description="How many of the runs have no estimate, so their price is unknown.")


class SortingCostView(BaseModel):
    """About what the assistant's sorting costs a typical day of mail, on the account that would sort it."""

    kind: Literal["money", "runs", "unknown", "none"] = Field(
        description="money: a priced account, an amount a day; runs: a plan, runs a day and no money; unknown: an "
        "account whose price isn't known, runs a day; none: no account takes the work, so the built-in rules sort."
    )
    messages: int = Field(description="The typical day's messages.")
    runs: int = Field(description="How many sorting runs a typical day makes.")
    estimate_usd: float | None = Field(None, description="What a typical day costs, for a priced account.")
    measured: bool = Field(description="The typical day was counted from mail already read, not set by the person.")
    day_usd: float | None = Field(
        None,
        description="What all the assistant's work cost on one of the person's own days, the average of the recent "
        "days on which something was charged; null before three of them.",
    )
    days: int = Field(0, description="How many days that average is over.")


class PersonLookCostView(BaseModel):
    """About what the weekly look at who the person deals with costs a week, on the account that would do it."""

    kind: Literal["money", "runs", "unknown", "none"] = Field(
        description="money: a priced account, an amount a week; runs: a plan, looks a week and no money; unknown: an "
        "account whose price isn't known; none: no account takes the work, so nothing is looked at."
    )
    every_days: int = Field(description="The days between one look and the next, as set.")
    looks_a_week: float = Field(description="How many looks that is a week.")
    per_look_usd: float | None = Field(None, description="What one look costs, for a priced account.")
    per_week_usd: float | None = Field(None, description="What the looks of a week cost, for a priced account.")


class MailboxCount(BaseModel):
    source: str = Field(description="The id of the watched source.")
    count: int


class InboxView(BaseModel):
    items: list[ArrivedView] = Field(description="At most `ui.today.mail_max` of them, newest first.")
    total: int = Field(description="Every message of these hours, also the ones past the most that are listed.")
    mailboxes: list[MailboxCount] = Field(
        description="The same total for each mailbox that has any; a message two mailboxes hold counts once, under the "
        "one it is listed under."
    )
    left_out: int = Field(description="Messages in the same hours that a triage rule closed (newsletters, say).")
    set_aside: int = Field(0, description="Messages in the same hours that are in the Set aside folder.")
    quiet: int = Field(
        0, description="Automatic messages in the same hours that were read and gave the person nothing: only counted."
    )


class InboxCheckView(InboxView):
    """Came in after reading every source now, with what the read found. Older mail found by a first read is counted
    apart (`older_found`), never as new."""

    new_items: int = Field(description="New items handed in during this read, never counting older mail.")
    changed_items: int = Field(0, description="Items handed in as changed.")
    removed_items: int = Field(0, description="Items handed in as gone.")
    older_found: int = Field(0, description="Older messages a first read took in, apart from new mail.")
    checked_at: datetime | None = Field(None, description="When this check ran.")
    sources_read: int = Field(description="How many sources were read.")
    sources_failed: int = Field(description="Sources that could not be read this time; their problem shows on Sources.")
    sources_offline: int = Field(0, description="Sources not tried because there was no network.")
    sources_throttled: int = Field(
        0, description="Sources the service asked to wait on; they are read again by themselves."
    )
    sources_busy: int = Field(description="Sources that were already being read, so this read left them alone.")
    problems: list[CheckProblem] = Field(
        default_factory=list,
        description="One entry for each source that couldn't be read this time: its kind, label and why.",
    )


class TodayLineView(BaseModel):
    """A line a plugin adds to Today."""

    plugin: str
    id: str
    text: str
    about: RecordReference | None = None
    action: str | None = Field(None, description="The one thing to do from it: a person action or a kind of work.")
    action_is: Literal["action", "task", "core"] | None = Field(
        None,
        description="action: run it as a person action (/plugin-actions); task: start it as AI work; core: one of the "
        "core's own (open, review, go, answer, move-stage) on `about`.",
    )
    why: ScreenText = ""
    until: str | None = None
    group: Literal["decide", "risk", "review", "send"] | None = Field(
        None,
        description="Which of the queue's groups the line sits in; none puts it under the fallback heading at the end.",
    )


class PanelView(BaseModel):
    """A plugin's screen, described as data (design 7.2)."""

    name: str
    title: str
    tab: str
    kind: str
    view: str = Field(description='"list", "table" or "board" for records; "document" for a composed page.')
    columns: list[str]
    column_labels: dict[str, str] = Field(
        default_factory=dict,
        description="For a computed column, the wording key of its heading (from the add-on's wording); a column "
        "with none is headed by its key made readable.",
    )
    primary_action: str | None
    row_actions: list[str]
    new_action: str | None = Field(None, description="A person action on the workspace that adds one, shown above.")


class DocumentInline(BaseModel):
    """A run of text in a document: plain, strong, emphasis or code, or a link to a record or to a page outside."""

    text: str
    strong: bool = False
    em: bool = False
    code: bool = False
    record: RecordReference | None = Field(None, description="A record the link opens.")
    url: str | None = Field(None, description="A page outside the app; show `domain` beside it.")
    domain: str | None = None


class DocumentBlock(BaseModel):
    """One block of a document panel, drawn by the screens as their own elements (never HTML)."""

    type: Literal["heading", "paragraph", "list", "table", "rule"]
    level: int | None = Field(None, description="A heading's level, 1 to 3.")
    inlines: list[DocumentInline] = Field(default_factory=list, description="A heading's or paragraph's text.")
    ordered: bool = False
    items: list[list[DocumentInline]] = Field(default_factory=list, description="A list's items.")
    header: list[list[DocumentInline]] = Field(default_factory=list, description="A table's header cells.")
    rows: list[list[list[DocumentInline]]] = Field(default_factory=list, description="A table's rows of cells.")


class DocumentView(BaseModel):
    """A document panel as it reads now; `blocks` is None when the add-on has nothing to show yet."""

    blocks: list[DocumentBlock] | None


class PanelRow(BaseModel):
    id: str
    values: dict[str, Any]


class JobView(BaseModel):
    """A plugin's scheduled work and its last run."""

    name: str
    plugin: str
    enabled: bool
    every_minutes: int
    last_run_at: str | None
    last_outcome: str | None
    last_error: ScreenText | None


class TaskKindView(BaseModel):
    """AI work the person can start, on a record of kind `on` or on the whole workspace."""

    name: str
    label: str
    on: str | None
    needs_note: bool = Field(
        False, description="It can't start without the person's note, so the start control asks for it first."
    )


class TaskStart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    about: RecordReference | None = None
    note: str = Field("", description="Anything the person wants to say about this run; their own words.")


class TaskStarted(BaseModel):
    request: str


class PersonActionView(BaseModel):
    """Something a person can start on a record, a file or the workspace."""

    name: str
    label: str
    on: str | None = Field(description="The record kind it works on; none means the whole workspace.")


class ActionRun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: RecordReference | None = None
    choices: dict[str, str | bool] = Field(default_factory=dict)
    previous: str | None = Field(
        None, description="The review this one replaces; its ticks carry over to unchanged items."
    )
    kept: dict[str, bool] = Field(default_factory=dict, description="Items to keep (true) or drop (false), by id.")


class ActionApply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str
    kept: dict[str, bool] = Field(default_factory=dict, description="The person's final ticks, by item id.")
    kept_requests: dict[str, bool] = Field(
        default_factory=dict, description="The person's final ticks on the AI work it would queue, by request id."
    )


class ChoiceOption(BaseModel):
    value: str
    label: str


class ActionChoice(BaseModel):
    id: str
    label: str
    value: str | bool
    options: list[ChoiceOption] = Field(description="The values to pick from; none means on or off.")
    help: str = ""
    group: str | None = None
    text: bool = Field(False, description="The person types the value, up to max_length characters.")
    max_length: int = 200


class ActionGroup(BaseModel):
    id: str
    heading: str
    explanation: str = ""


class ActionItem(BaseModel):
    """A change the person keeps or drops without running the action again."""

    id: str
    label: str
    group: str | None = None
    kept: bool
    ops: list[ProposedOp]
    refused: ScreenText | None = Field(None, description="Why this would be refused if applied now; it starts dropped.")


class ActionPreviewItem(BaseModel):
    name: str
    media_type: str
    caption: str = ""
    alt: str = Field("", description="What an image shows, for people who can't see it.")
    data_base64: str = Field(description="The preview's bytes; pictures or plain text only.")


class ProposedFile(BaseModel):
    name: str
    media_type: str
    size: int
    file_kind: str


class ProposedOp(BaseModel):
    op: str
    label: str


class ActionRequestView(BaseModel):
    id: str = Field(description="Its id in this review, for keeping or dropping it.")
    task: str
    label: str
    about: RecordReference | None = None
    note: str = ""
    kept: bool = True
    group: str | None = Field(None, description="The group it belongs to, so setting a group sets it too.")
    item: str | None = Field(None, description="The item it goes with: dropping that item drops it too.")


class ActionProposalView(BaseModel):
    """One action's proposal for the person's review; applying it needs the token."""

    token: str
    action: str
    summary: str
    ops: list[ProposedOp] = Field(description="Everything that applies with the ticks as they are now.")
    items: list[ActionItem] = Field(default_factory=list)
    groups: list[ActionGroup] = Field(default_factory=list)
    files: list[ProposedFile]
    previews: list[ActionPreviewItem]
    choices: list[ActionChoice]
    notes: list[ScreenText]
    requests: list[ActionRequestView] = Field(
        default_factory=list, description="AI work queued when it is applied, each waiting for the person's go."
    )
    problems: list[ScreenText] = Field(
        default_factory=list, description="Why parts outside the items would be refused if it were applied now."
    )
    expires_at: str


class ActionApplied(BaseModel):
    changeset: str
    applied: int
    held: int
    refused: int


class FileKindView(BaseModel):
    """A kind of file that can be added, with the details it asks for (as a JSON schema) and what it accepts."""

    name: str
    label: str
    accept: list[str]
    max_mb: float
    details_schema: dict[str, Any]


# ---- settings and setup ----------------------------------------------------------------------------------------------


class SettingItem(BaseModel):
    """One config key, for the Settings forms."""

    key: str = Field(description="Its dotted key, as in `thimbleby config show`.")
    file: str
    group: str = Field(description="The section it belongs to: the file, or the file and its first part.")
    description: ScreenText
    type: Literal["text", "number", "integer", "yes_no", "choice", "list", "other"]
    options: list[str] = Field(default_factory=list)
    value: Any = None
    default: Any = None
    source: Literal["default", "file", "env", "flag"]
    locked: bool = Field(description="Set by an environment variable or a flag, so the screen can't change it.")
    basic: bool = Field(description="Shown first; the rest sit behind More settings.")
    editable: bool = Field(description="The screen can change it; others are changed in the file.")
    enabled_by: str | None = Field(
        None,
        description="The key of the switch this setting only matters with: shown after it, and greyed while that "
        "switch is off (a yes/no) or empty (a folder, say).",
    )
    picker: Literal["folder", "file"] | None = Field(
        None, description="Offer a chooser for this path instead of typing it."
    )
    file_types: list[str] = Field(
        default_factory=list,
        description="With a file chooser: the endings of the files it offers (such as .ics), so it lists only those.",
    )
    widget: Literal["color", "image"] | None = Field(
        None,
        description="The control this setting has instead of a box to type in: a color picker, or the upload of a "
        "picture (the picture is kept by `POST /api/brand/logo`, and the setting holds its file name).",
    )
    renamed_from: str | None = Field(
        None,
        description="The old name of this setting that is still in use (in a file, an environment variable or a "
        "flag); it is read for one more release, and saving the setting writes the new name only.",
    )
    plugin: str | None = Field(
        None,
        description="The add-on whose setting this is (its file is plugins/<name>); its name and label are in "
        "GET /api/plugins. None for the app's own settings.",
    )
    choices: str | None = Field(
        None,
        description="The name of the list a choice setting picks from (time_zones, languages, times_of_day), when it "
        "has one.",
    )
    secret: bool | None = Field(
        None,
        description="True when the value is a reference to a secret (a password, a key, a private address): the "
        "screen offers a box to type it in, kept by the app, instead of asking where it is kept.",
    )
    advanced: bool | None = Field(
        None,
        description="True when it is technical: a form lists it only behind Advanced, and Settings lists it under "
        "Advanced, so the setup path never shows it.",
    )
    page: Literal["you", "ai", "today", "backups", "appearance", "business", "advanced"] | None = Field(
        None,
        description="The page of Settings it is a row of, or advanced for one whose topic has no page of its own; "
        "empty for a setting that is no row (an add-on's, or one a part of a screen edits in its own way). A setting "
        "with `advanced` set sits in its page's closed More settings fold.",
    )
    topic: (
        Literal["ai", "backups", "appearance", "learns", "followups", "notices", "filing", "mail", "meetings"] | None
    ) = Field(None, description="For an advanced setting: the topic it belongs to.")
    money: bool | None = Field(
        None,
        description="True when the value is an amount of US dollars: the screen shows it as currency with two "
        'decimals in the person\'s number format and reads "1.5" and "$1.50" alike.',
    )
    max_length: int | None = Field(
        None, description="For a text setting: the most characters it takes, so the box stops there."
    )
    by_setup: bool | None = Field(
        None,
        description="The value held in the files was written by setup, so it reads as set up for the person, never as "
        "changed by them (no Changed mark, no Reset); false once they change it or put it back.",
    )


class SettingsView(BaseModel):
    fingerprint: str = Field(description="Send it back with a save, so two saves never race.")
    changed_at: datetime | None = Field(
        None,
        description="When the settings files were last written. A save refused because they changed meanwhile says "
        "when, so the person can see what changed underneath them.",
    )
    items: list[SettingItem]
    search_words: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Words a person may search Settings by that the settings themselves don't use, each with the "
        "words that find the same things (`language.settings_search_words`, shipped data a workspace can replace).",
    )


class LogoUploaded(BaseModel):
    """A picture kept as the workspace's logo file; the setting `ui.brand.logo` is not changed until it is saved."""

    name: str = Field(description="The file's name in the configuration folder, to save as `ui.brand.logo`.")


class SettingsSave(BaseModel):
    model_config = ConfigDict(extra="forbid")

    changes: dict[str, Any] = Field(default_factory=dict, description="Key to its new value.")
    reset: list[str] = Field(default_factory=list, description="Keys going back to their defaults.")
    fingerprint: str
    by_setup: bool | None = Field(
        None,
        description="True when a setup step makes the save: the values it writes read as set up in Settings, not as "
        "changed by the person.",
    )


class SettingChangeView(BaseModel):
    key: str
    before: Any = None
    after: Any = None
    was_default: bool
    is_default: bool


class SettingsSaved(BaseModel):
    changes: list[SettingChangeView] = Field(description="What changed, for the read-back and Undo.")
    warnings: list[str] = Field(
        default_factory=list,
        description="Things the person should know about what they just saved, which was saved all the same: the "
        "assistant given the name of someone in People, for one.",
    )
    fingerprint: str
    needs_restart: bool = Field(
        description="These settings take effect after a restart. Nothing restarts until the person chooses to: ask "
        "them first, then POST /api/restart. False when the change is in use already (AI accounts are)."
    )
    applying: bool | None = Field(
        None,
        description="An add-on was turned on or off and the app is replacing itself in place, between requests, to use "
        "it: nothing for the person to choose. `needs_restart` is false then.",
    )
    kept_secrets_going: int | None = Field(
        None,
        description="How many passwords or keys kept on this computer go with what was just removed (a source or an "
        "account). They are removed once Undo can no longer need them; left out when nothing was kept for it.",
    )
    kept_secrets_undo_minutes: int | None = Field(
        None,
        description="How many minutes they stay so Undo can bring them back "
        "(`storage.kept_secrets.undo_grace_minutes`); left out with the count.",
    )


class DataLevelAllowed(BaseModel):
    request: str = Field(description="The request, queued again.")
    account: str = Field(description="The account that was let see the level.")
    level: Literal["open", "internal", "restricted"]
    saved: SettingsSaved = Field(description="What changed in the settings, for the read-back and Undo.")


class SetupStepView(BaseModel):
    id: str = Field(
        description="A core step (workspace, ai, mail, backup, people, template, first_note, addons) or a plugin's."
    )
    done: bool
    skipped: bool
    label: str = Field("", description="A plugin step's own words; core steps take theirs from the wording sheet.")
    explanation: str = ""
    action: str | None = Field(None, description="A plugin step's person action, if it has one.")
    plugin: str | None = None
    settings: dict[str, Any] = Field(
        default_factory=dict, description="Core settings a plugin step suggests, applied with the step's Apply."
    )
    adds: dict[str, list[Any]] = Field(
        default_factory=dict,
        description="Values a step suggests adding to list settings, by setting: only those the person's list lacks "
        "now. Apply (the same route as `settings`) adds them to the person's own list, with Undo.",
    )
    kind: Literal["file_types", "tiers"] | None = Field(
        None,
        description="For a step the core adds for an add-on (`plugin`): file_types adds the media types its file kinds "
        "take to the accepted ones (`adds`); tiers maps its own tiers to accounts (GET /api/ai/pack-tiers).",
    )
    sign_in: str | None = Field(None, description="For a step the core adds per sign-in: the sign-in's name.")
    group: Literal["you", "work", "ai", "mail", "backup", "people", "done"] = Field(
        "done",
        description="The walkthrough screen the step is on. A step on the last screen is an optional extra.",
    )
    counted: bool = Field(False, description="The step counts toward finishing the setup.")
    place: int | None = Field(
        None,
        description='A counted step\'s place in the one list of counted steps, from 1 (the 1 of "You · 1 of 7"); the '
        "walkthrough, its last screen and Today's setup line all read it from here.",
    )
    reason: Literal["none_added"] | None = Field(
        None,
        description="Why a skipped step was skipped: none_added, when the person moved on from People without adding "
        "anyone.",
    )
    applies: bool | None = Field(
        None, description="False when there is nothing for the person to do here, so the step isn't offered."
    )


WalkthroughScreen = Literal["welcome", "you", "work", "ai", "mail", "reading", "people", "backup", "done"]


class WalkthroughView(BaseModel):
    """Where the new-start walkthrough stands, kept on this computer so it resumes after a restart."""

    open: bool = Field(description="It should open by itself now: not closed, not finished, setup still to do.")
    step: WalkthroughScreen = Field(description="The screen to open at.")
    closed: bool = Field(description="The person chose Finish later; it stays closed until they open it again.")
    finished: bool = Field(description="The person pressed the last button.")


class WalkthroughIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step: WalkthroughScreen | None = None
    closed: bool | None = None
    finished: bool | None = None


class ReadingView(BaseModel):
    """Reginald's first reading after Mail and calendar, for the setup screen that waits for it."""

    state: Literal["none", "working", "done"] = Field(
        description="none: there is nothing to wait for (see why); working: it is reading (see stage); done."
    )
    why: Literal["no_mail", "no_ai"] | None = Field(
        None,
        description="For none: mail was left out or none is read (no_mail), or there is no AI account (no_ai).",
    )
    stage: Literal["fetching", "sorting", "looking", "waiting", "limit"] | None = Field(
        None,
        description="For working: reading the mail and calendar (fetching), sorting what it found (sorting), "
        "looking at who the person writes to (looking), waiting for the mail service, which asked to slow down "
        "(waiting, with `until`), or held by a spending limit that is used up (limit, with `limit` and `limit_until`).",
    )
    limit: Literal["day", "month"] | None = Field(
        None, description="For the limit stage: which spending limit holds the work."
    )
    limit_until: str | None = Field(None, description="For the limit stage: when that limit lifts.")
    sources: int = Field(0, description="How many mail and calendar sources are read.")
    read: int = Field(0, description="How many of them were read once.")
    waiting: int = Field(0, description="How many of them wait for the mail service, which asked to slow down.")
    until: str | None = Field(None, description="When the earliest waiting source can be read again.")
    pending: list[str] = Field(
        default_factory=list,
        description="The names of the sources still being read, while there are few enough to name; empty when "
        "there are more (the counts say it then).",
    )
    found: int = Field(0, description="How many items the first reads took in.")
    standing: ReadingStandingView | None = Field(
        None,
        description="Where all the reading stands, older mail included: the step never waits for it, and says so in "
        "the same words as the header, Today and the account card.",
    )
    restart_waits: int = Field(
        0,
        description="How many of its requests are held until the person restarts the app; above 0 the step says so, "
        "with Restart now.",
    )


class SetupView(BaseModel):
    steps: list[SetupStepView]
    finished: bool = Field(description="Every step that counts is done or skipped; the optional extras never count.")
    total: int = Field(
        description='How many steps count (the "7" of "1 of 7"), the same on every screen that shows it.'
    )
    settled: int = Field(description='How many of the counted steps are done or skipped (Today\'s "Setup n of 7").')
    local: bool = Field(description="The app runs on the person's own computer, so folders can be picked here.")
    walkthrough: WalkthroughView
    first_go_waiting: int = Field(
        0,
        description="How many runs wait for the person's first go now, which is what Today's Start the assistant line "
        "holds; zero once it was pressed. The last screen says what Today shows from this.",
    )
    first_go_given: bool = Field(
        False,
        description="The person's first go was given (Turn Reginald on, in the AI step, or Start the "
        "assistant), or the "
        "workspace asks for none: no first run is held for it.",
    )
    reading: ReadingView = Field(
        ReadingView(state="none"),
        description="Reginald's first reading after Mail and calendar: what the waiting screen shows.",
    )
    people_by_hand: bool = Field(
        False,
        description="The People step offers adding by hand only: mail was left out or there is no AI account, so "
        "Reginald has no one to suggest.",
    )
    company_words: list[str] = Field(
        default_factory=list,
        description="The words that can name a company (`ui.walkthrough.not_people_names`, in lower case): a name "
        "typed on the People step that holds one gets a hint, and is taken all the same.",
    )
    sides_later: bool = Field(
        False,
        description="The person confirmed \"I'll say later\" on the Mail step's account question, so the accounts stay "
        "not assigned and the step goes on without asking, whenever they come back to it.",
    )


class TemplateAdds(BaseModel):
    name: str = Field(description="What the list it adds is called, such as Requests.")
    fields: list[str] = Field(description="What each entry in it holds, by label.")
    stages: list[str] = Field(description="The steps an entry goes through, in order.")


class TemplateView(BaseModel):
    id: str
    name: str
    description: str
    adds: list[TemplateAdds] = Field(default_factory=list, description="What applying it sets up.")
    set_up: bool = Field(False, description="This workspace already has everything it adds.")
    audience: Literal["personal", "work", "any"] = Field(
        "work",
        description="Who it is for: a person's own life, running work for others, or either. A person with nothing "
        "beside their own life is offered the first and the last.",
    )


class TemplateApply(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str


class TemplateApplied(BaseModel):
    plugins: list[str]
    needs_restart: bool = Field(description="The template's add-ons start after a restart the person chooses.")


class RestartAsked(BaseModel):
    restarting: bool = Field(description="The app is restarting now; it is back in a few seconds.")


class FolderCheckView(BaseModel):
    path: str
    ok: bool
    problem: ScreenText | None = None
    free_mb: float | None = None
    same_disk: bool = Field(
        False,
        description="The folder is on the same disk as the workspace and in no cloud drive's folder the app found: a "
        "copy there is lost with the disk.",
    )


class FolderStepView(BaseModel):
    """One step of the way down to the folder being looked at."""

    name: str
    path: str
    home: bool = Field(False, description="This step is the person's home folder, which the screen names in words.")


class FolderMake(BaseModel):
    """POST /api/setup/folders/new: a new folder inside the one being looked at."""

    model_config = ConfigDict(extra="forbid")

    inside: str = Field(description="The folder to make it in, as the chooser lists it.")
    name: str = Field(description="The new folder's name: one plain name.")


class FolderMade(BaseModel):
    path: str = Field(description="Where the new folder is.")


class FolderListView(BaseModel):
    path: str
    parent: str | None = None
    folders: list[str]
    files: list[str] = Field(default_factory=list, description="With a file ending asked for: the files that match.")
    home: bool = Field(False, description="The folder is the person's home folder, which the screen names in words.")
    trail: list[FolderStepView] = Field(
        default_factory=list,
        description="The folders from where the person can start down to this one, for the breadcrumb: never a folder "
        "the computer keeps for itself.",
    )
    top: bool = Field(False, description="The level above every way down (asked with top=true): `places` lists it.")
    places: list[FolderStepView] = Field(
        default_factory=list,
        description="On the top level: the home folder and the other drives (a USB drive, a second disk, a network "
        "share).",
    )


class CloudFolderView(BaseModel):
    name: str = Field(description="The cloud drive's name, as the person knows it.")
    recommended: bool = Field(
        description="The first one found that is not a work account's, which the guide recommends; none when every "
        "drive found is a work account's."
    )
    account: str = Field(
        "", description="The account the folder is named after, when its name has one (empty for a plain folder)."
    )
    work: bool = Field(
        False, description="The folder belongs to an account that is not one of the drive's personal ones."
    )


class CloudFoldersView(BaseModel):
    """The cloud drives found on this computer, by name; never where they are."""

    folders: list[CloudFolderView]
    names: list[str] = Field(
        default_factory=list,
        description="The names of every cloud drive the app looks for, found or not, in order, for a hint that says "
        "where to pick a folder.",
    )
    shown: ScreenText = Field(
        description='The folder made inside a drive, as plain names joined with arrows ("Backups › App").'
    )


class CloudFolderChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="A drive from GET /api/setup/backup-folders.")
    account: str = Field("", description="The folder's account, as GET /api/setup/backup-folders gives it.")
    fingerprint: str


class BackupFolderSaved(SettingsSaved):
    """POST /api/setup/backup-folder and /api/setup/backup-folder/cloud. Choosing where backups go with no backup key
    set makes the key, saves it with the folder and returns it once in `made`: no copy is written there until the
    person has it and POST /api/setup/backup-first is called. With a key already set, `made` is null and the first
    copy is made at once."""

    made: str | None = Field(
        None,
        description="The key that was just made, for the person to copy. It is in this one answer and nowhere else: "
        "never in a later answer, the settings, the ledger or a log. Null when a key was already set.",
    )


class BackupKeyMade(BaseModel):
    """POST /api/setup/backup-key/show: the key made at setup, shown again while it waits to be saved."""

    made: str = Field(
        description="The key, for the person to copy. Only while it waits to be saved; never in a later answer."
    )


class BackupKeyReplace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fingerprint: str


class FirstBackupStarted(BaseModel):
    """POST /api/setup/backup-first: the person has the backup key, so the first copy is made now."""

    started: bool = Field(description="A first copy is being made (false when one already succeeded).")


class BackupFolderAdd(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    label: str = ""
    fingerprint: str


class BackupFolderRemove(BaseModel):
    """DELETE /api/setup/backup-folder: take one place out of where backups go. Copies already made stay."""

    model_config = ConfigDict(extra="forbid")

    path: str = Field(description="The place to take out, as the settings list it.")
    fingerprint: str


class EndpointView(BaseModel):
    id: str
    name: str = Field(description="The service's name, as the person knows it.")
    adapter: str = Field(description="The adapter to send when adding an account of this kind.")
    base_url: str = Field(description="Its address; empty when the person enters it.")
    key_url: str = Field("", description="Where the person makes a key, to open in a new tab; empty when none.")
    signup_url: str | None = Field(None, description="Where the person makes an account with the service, if anywhere.")
    credit_url: str | None = Field(None, description="Where the person adds credit to the account, if anywhere.")
    install_url: str | None = Field(
        None, description="For a server that runs on this computer: where the person gets it, if anywhere."
    )
    needs_key: bool = False
    local: bool = Field(
        False, description="A server meant to run on this computer; where its data goes is `data_path`."
    )
    data_path: Literal["local", "remote", "unknown"] | None = Field(
        None,
        description="Where what it reads goes: local (the model runs on this computer), remote (another computer) or "
        "unknown (no address and no declaration of where its model runs).",
    )
    data_path_detail: Literal["network", "service", "program", "address"] | None = Field(
        None,
        description="For remote: the person's own network or a service. For unknown: a program whose model isn't "
        "declared, or an address not given yet.",
    )
    data_path_host: str | None = Field(None, description="The address's host, for a remote path; none otherwise.")
    recommended: bool | None = Field(
        None, description="True for the one service the setup guide offers first, with a Recommended tag."
    )
    alternative: bool | None = Field(None, description="True for the one other service the guide offers beside it.")
    allowed_data: list[Literal["open", "internal", "restricted"]] = Field(
        default_factory=lambda: ["open"], description="The data levels offered by default for an account of this kind."
    )
    settings: dict[str, Any] = Field(
        default_factory=dict, description="Provider settings a new account of this kind starts with."
    )
    program: str = Field("", description="For a command-line agent: the program it runs.")
    installed: bool | None = Field(
        None, description="Whether that program is on this computer (None when it can't be told: a hosted app)."
    )
    model_examples: list[str] = Field(default_factory=list, description="Model names the program accepts.")
    model_roles: dict[str, Literal["recommended", "stronger", "strongest", "faster"]] = Field(
        default_factory=dict,
        description="What each example model is for, by name: the one chosen first, a stronger one, the strongest or a "
        "faster one.",
    )
    model_labels: dict[str, str] = Field(
        default_factory=dict,
        description="The display name of each example model, by name, for the screen to show beside what it is for.",
    )
    model_deep: str | None = Field(
        None,
        description="The example model the kind's preset names for harder work (learning, checks), so setup starts "
        "the harder model there; none when the kind has no such preset.",
    )
    model_optional: bool = Field(False, description="The program picks its own model when none is named.")
    note: str = Field("", description="What the service or program is, in a line or more; shown once it is chosen.")
    summary: str | None = Field(
        None, description="One short line for its card; the card shows the note when there is none."
    )
    free_way: str | None = Field(
        None,
        description="For a kind that costs nothing: one line with its limits, offered over the choice of a service to "
        "a person with no key; empty for the rest.",
    )


class BackupLimitView(BaseModel):
    """Why an account set as a backup does not cover one kind of work. Nothing here changes what it may see."""

    tier: str = Field(description="The kind of work it is set to take over and does not cover.")
    why: Literal["data", "unchecked", "content", "pictures", "voice"] = Field(
        description="data: it cannot see ordinary work (mail, notes and the like). unchecked: it has not passed its "
        "check for that work and was not accepted without one, or the last check failed. content: it does not take "
        "every kind of material. pictures: it cannot read a picture. voice: it cannot turn a voice note into text."
    )


class AiUseRateView(BaseModel):
    """The price of one kind of work (or several that share a rate) on an account, per million text units."""

    tiers: list[str] = Field(description="The kinds of work this rate is for; empty for an account nothing uses yet.")
    input_per_million: float
    output_per_million: float


class AiAccountPriceView(BaseModel):
    """The one statement of an account's price: a verified price with its unit, included, or unknown."""

    kind: Literal["priced", "included", "unknown"]
    uses: list[AiUseRateView] = Field(
        default_factory=list, description="The rates by kind of work, equal rates merged; empty unless priced."
    )
    varies: bool = Field(False, description="The account's kinds of work have different rates.")


class AiAccountView(BaseModel):
    """An AI account in the settings, for the screens: never its key."""

    name: str = Field(description="Its short name in ai.yaml; an identifier, never shown to the person.")
    label: str = Field(
        "", description="The name the person gave it; empty when they gave none (the screen says the service's name)."
    )
    kind: str | None = Field(None, description="The kind of account it was made from (GET /api/ai/endpoints).")
    adapter: str
    base_url: str | None = None
    data_path: Literal["local", "remote", "unknown"] | None = Field(
        None,
        description="Where what it reads goes: local (the model runs on this computer), remote (another computer) or "
        "unknown (no address and no declaration of where its model runs).",
    )
    data_path_detail: Literal["network", "service", "program", "address"] | None = Field(
        None,
        description="For remote: the person's own network or a service. For unknown: a program whose model isn't "
        "declared, or an address not given yet.",
    )
    data_path_host: str | None = Field(None, description="The address's host, for a remote path; none otherwise.")
    unprotected: Literal["network", "service"] | None = Field(
        None,
        description="Set while what it sends isn't encrypted (an http:// address): on the person's own network, which "
        "they haven't accepted (`ai.providers.<name>.accepted_unencrypted`), or to a service on the internet. The "
        "account keeps working.",
    )
    models: dict[str, str]
    used_for: list[str] = Field(description="The tiers whose main account it is.")
    backup_for: list[str] = Field(default_factory=list, description="The tiers it stands in for as a backup.")
    backup_limits: list[BackupLimitView] = Field(
        default_factory=list,
        description="Why this account does not cover a kind of work it is set to take over. Empty when every kind it "
        "backs up is covered, or when it backs up none. A configured account can still be listed in `backup_for`.",
    )
    splits_work: bool | None = Field(
        None,
        description="Its quick, everyday jobs and its harder jobs (learning from corrections) are on "
        "different models of this account, so its summary says the harder ones have a stronger model.",
    )
    removal_deletes_sign_in: bool | None = Field(
        None,
        description="Removing it would delete a saved key from this computer at once, because its kept secrets have "
        "no grace period for Undo (`storage.kept_secrets.undo_grace_minutes` is 0). The screen asks first and says "
        "so; with False or none it removes at once with Undo.",
    )
    has_key: bool = Field(description="A key or a reference to one is set.")
    key_state: Literal["saved", "missing", "none"] = Field(
        "none",
        description="saved: its key is there to use. missing: it refers to a key that isn't there (an environment "
        "variable not set, a file not found). none: no key is set.",
    )
    key_where: ScreenText | None = Field(
        None, description="Where a missing key is looked for, in plain words; never a key."
    )
    credential_expires: date | None = Field(
        None, description="The day its key stops working, when one was entered; Today says so ahead of it."
    )
    key_ending: bool = Field(
        False, description="Its key stops working within the days Today warns ahead (`ai.credential_warn_days`)."
    )
    wait_seconds: int | None = Field(
        None,
        description="How long, in seconds, a call waits with nothing coming from it (`ai.providers.<name>."
        "timeout_seconds`); for a command-line agent, how long its whole run may take.",
    )
    answered_at: datetime | None = Field(
        None, description="When it last answered a call, on the person's own clock; none before the first."
    )
    spent_today_usd: float = Field(
        0.0, description="What its calls cost today, in the person's day: money actually charged."
    )
    equivalent_today_usd: float = Field(
        0.0,
        description="On a flat plan (`subscription`), what today's calls would have cost on a pay-per-use key: an "
        "estimate, shown as one and never counted toward a spending limit.",
    )
    checked_for: list[str] = Field(
        default_factory=list,
        description="The kinds of work (tiers) it passed the connection check for, with their exact settings.",
    )
    check_failed_for: list[str] = Field(
        default_factory=list, description="The kinds of work (tiers) whose last check of it failed."
    )
    checked_at: datetime | None = Field(
        None, description="When it was last checked as it is set up now; none when it never was."
    )
    paused_until: datetime | None = Field(
        None, description="When the usage limit holding it resets, on the person's own clock; none when not paused."
    )
    hold_cause: Literal["auth", "signed_out", "no_key", "unsupported", "too_long", "unsafe"] | None = Field(
        None,
        description="Why the account is held when it isn't a usage limit: it refused its key (auth), its sign-in ended "
        "(signed_out), its key wasn't found (no_key), the service no longer lets the program run with this kind of "
        "account (unsupported), its model holds less than one read takes (too_long), or its check hasn't shown its "
        "tools are off (unsafe). The work waiting on it goes on once a check of the account passes or the accounts "
        "change. Left out for a usage limit.",
    )
    subscription: bool | None = Field(
        None,
        description="A subscription account (a command-line agent, or one marked flat-rate): with no reset given, its "
        "plan's allowance is used up rather than its credit. Left out for a pay-per-use account.",
    )
    readiness: AccountReadinessView | None = Field(
        None, description="Whether it can be counted on now; the row's state comes from it."
    )
    runs_as: str | None = Field(
        None,
        description="For a command-line agent: the account it runs as, as its own program said when it was last read "
        "(by the connection check or a run); none when never read or not an agent.",
    )
    runs_as_how: str | None = Field(
        None, description="For `runs_as`: which command and which part of its answer it was read from, in plain words."
    )
    identity_unknown: str | None = Field(
        None,
        description="For a command-line agent whose last reading couldn't tell which sign-in it uses: why, in plain "
        "words. None when it could tell or was never read.",
    )
    identity_changed_to: str | None = Field(
        None,
        description="A different account than `runs_as` that the agent runs as now, waiting for Keep it or Sign in "
        "again on Today (POST /api/ai/accounts/{name}/identity/keep).",
    )
    identity_level: list[Literal["open", "internal", "restricted"]] | None = Field(
        None,
        description="The data levels the sign-in it runs as may see; none: no limit beyond what the account may see.",
    )
    accepted_unchecked: bool = Field(
        False,
        description='The person accepted it as a backup without its connection check passing ("Use it anyway"); the '
        "choice is set with POST /api/settings on `ai.providers.<name>.accepted_unchecked`.",
    )
    content_levels: list[str] | None = Field(
        None,
        description="The content levels this account takes (those defined for AI); none means it takes every level.",
    )
    price: AiAccountPriceView | None = Field(
        None,
        description="What the account costs, from the price sources only (never from a passing check or a sign-in).",
    )
    flat_rate: bool | None = Field(
        None,
        description="The person's answer to whether the account is on a subscription (true) or a pay-per-use key "
        "(false); none until answered. A command-line agent is asked once, and counts as money until it is answered.",
    )
    check_usd: float | None = Field(
        None,
        description="About what one connection check of it costs, from the prices in the settings or kept from earlier "
        "runs; none when its price isn't known.",
    )
    cost_report_offered: bool | None = Field(
        None,
        description="Its adapter can read what its service charged (a billing key and hours turn it on); false for an "
        "account that shows the app's own figure only.",
    )
    billing_key_state: Literal["saved", "missing", "none"] | None = Field(
        None, description="The billing key, as `key_state` says it for the account's own key; never a key."
    )
    billing_key_id: str | None = Field(
        None, description="The key picked from the service's list as the one this account runs with; none: all of it."
    )
    cost_report_hours: int | None = Field(None, description="How many hours apart the report is read; 0 or none: off.")


SettingLayer = Literal["default", "file", "env", "flag"]


class AiKindFit(BaseModel):
    """What the measurements hold for the model one tier uses, over the skills a kind of work needs (design 6.16)."""

    tier: str
    skills: int = Field(description="How many skills the kind of work needs, as the cases that run it name them.")
    measured: int = Field(description="Of those, how many have at least one run.")
    stale: int = Field(description="Of the measured, how many are out of date: unknown, never a pass.")
    below: int = Field(description="Of the measured, how many are under the minimum score (`ai.skills.min_score`).")
    runs: int = Field(description="All runs of those skills, out-of-date ones included.")
    passes: int
    cost_per_pass_usd: float | None = Field(None, description="What a passing run cost on average; none without one.")
    status: Literal["ok", "below_min", "stale", "not_measured"] = Field(
        description="ok: every skill measured, fresh and above the minimum. Anything else is not a pass."
    )


class AiWorkKindView(BaseModel):
    """One kind of AI work and the tier it uses now (design 7.9, which model does what)."""

    name: str = Field(description="The kind of work's name, as `ai.tasks.<name>` and the routing rules name it.")
    label: str = Field(description="The kind of work in plain words; the screen's own wording sheet may say it better.")
    tier: str = Field(description="The tier it uses now: the workspace's choice, else its role's, else its own.")
    default_tier: str = Field(description="The tier it uses when the workspace has made no choice for it.")
    custom: bool = Field(description="The workspace chose this kind of work's tier (`ai.tasks.<name>.tier` is set).")
    source: SettingLayer = Field(
        description="The layer that set `ai.tasks.<name>.tier`; env and flag can't be changed here."
    )
    fits: list[AiKindFit] = Field(description="What was measured for it, for the model each tier uses.")
    suggested_tier: str | None = Field(
        None,
        description="The cheapest tier whose model passed every skill this kind of work needs; none when none did.",
    )
    suggestion_why_not: Literal["no_accounts", "no_cases", "not_measured", "stale", "none_passes"] | None = Field(
        None, description="Why there is no suggestion: nothing to run it on, no case that measures it, or the results."
    )


class AiTierView(BaseModel):
    """One tier: the account it uses and the stronger tier it tries once more on."""

    name: str = Field(description="The tier's name in the settings; the screen words it.")
    account: str | None = Field(None, description="The short name of the account that does its work; none when unset.")
    escalate_to: str | None = Field(
        None, description="The stronger tier tried once more when the answer keeps failing the app's checks."
    )
    escalate_source: SettingLayer = Field(description="The layer that set `ai.tiers.<name>.escalate_to`.")


class AiKindCost(BaseModel):
    """What one kind of work cost on one tier."""

    name: str = Field(description="The kind of work; the screen words the core's own.")
    label: str = Field(description="What an add-on calls it, or its name made readable.")
    runs: int = Field(description="Calls made for it.")
    unpriced_runs: int = Field(description="Of those, calls whose cost isn't known, so the cost is the least it was.")
    cost_per_day_usd: float = Field(description="What those calls cost, per day there was any work.")


class AiTierCost(BaseModel):
    """What the calls on one tier cost a day, and the kinds of work they did, the dearest first."""

    name: str = Field(description="The tier's name in the settings; the screen words it.")
    label: str | None = Field(None, description="What an add-on calls its own tier.")
    runs: int
    unpriced_runs: int = Field(description="Of those, calls whose cost isn't known, so the cost is the least it was.")
    cost_per_day_usd: float | None = Field(None, description="None when the tier had no calls.")
    kinds: list[AiKindCost] = Field(default_factory=list)


class AiWorkCosts(BaseModel):
    """What each kind of work costs a day, from the recorded calls of the last `window_days` days."""

    window_days: int = Field(description="How many days back the calls are read (`ai.models.use_days`).")
    days: int = Field(description="The days of them on which there was any work: what a day's cost is worked out over.")
    tiers: list[AiTierCost]


class PackTierPick(BaseModel):
    """An account and one of its models, by short name."""

    account: str
    model: str


class PackTierView(BaseModel):
    """A tier an add-on declares for its own work (design 3.3, 4.8), and where it stands: mapped to an account and model
    by the person, or running on the core tier it falls back to."""

    id: str = Field(description="The tier's id, `<add-on>/<name>`: the key of `ai.tiers.<id>`.")
    plugin: str = Field(description="The add-on that declares it.")
    label: str = Field(description="What the add-on calls the tier, in its own words.")
    description: str = Field(description="What the work needs from a model, in the add-on's words.")
    falls_back_to: str = Field(description="The core tier its work runs on until it is mapped.")
    mapped: bool = Field(description="The person gave it an account; otherwise its work runs on `falls_back_to`.")
    account: str | None = Field(None, description="The short name of the account it is mapped to.")
    model: str | None = Field(None, description="The model of that account, by short name.")
    used_by: list[str] = Field(description="The add-on's kinds of work that name this tier, by their labels.")
    recommended: PackTierPick | None = Field(
        None,
        description="The account and model the capability measurements back for this work: the cheapest that passed "
        "every skill its kinds of work need. Offered only, never applied.",
    )
    recommended_why_not: Literal["no_accounts", "no_cases", "not_measured", "stale", "none_passes"] | None = Field(
        None, description="Why nothing is recommended."
    )


class PackTiersView(BaseModel):
    """The tiers the running add-ons declare, to map to an account and model under each add-on."""

    tiers: list[PackTierView]


class AiRouteRuleView(BaseModel):
    """One routing rule: all the parts given must match, and then the request goes to the tier."""

    task: str | None = None
    input_chars_over: int | None = None
    quoted_messages_over: int | None = None
    data_level: Literal["open", "internal", "restricted"] | None = None
    tier: str


class AiRuleSuggestion(BaseModel):
    """A routing rule the measurements back, offered only; nothing is added until the person says so."""

    rule: AiRouteRuleView
    skills: list[str] = Field(description="The labels of the skills the tier in use is measured under the minimum on.")


class AiRoutingView(BaseModel):
    """Which model does what: every kind of work with its tier, the tiers with their second tries, the routing rules in
    the order they are checked, and the spending limits that apply to a stronger model."""

    kinds: list[AiWorkKindView]
    tiers: list[AiTierView]
    costs: AiWorkCosts
    rules: list[AiRouteRuleView]
    rules_source: SettingLayer = Field(
        description="The layer that set `ai.routing`; env and flag can't be changed here."
    )
    rule_suggestions: list[AiRuleSuggestion] = Field(
        description="Rules the measurements back, at most one for each kind of work."
    )
    min_score: float = Field(description="`ai.skills.min_score`: the pass rate a skill needs to count.")
    confirm_above_usd: float = Field(
        description="`ai.budgets.confirm_above_usd`: work estimated above it waits for a go."
    )
    per_run_usd: float = Field(description="`ai.budgets.per_run_usd`: no single run is started above it.")


class AiSkillView(BaseModel):
    """What the measurements hold for one model and one skill (design 6.16): a skill is one kind of thing a run can get
    right or wrong. A skill nobody measured has no runs."""

    id: str
    label: ScreenText = Field(description="The skill in plain words.")
    description: ScreenText = Field(description="What the skill covers, in plain words.")
    measured: bool = Field(description="At least one run of a case that proves this skill was counted.")
    runs: int = 0
    passes: int = 0
    pass_rate: float | None = Field(None, description="Share of runs that passed, 0 to 1; none when never measured.")
    age_days: int | None = Field(None, description="Days since the last run counted; none when never measured.")
    cost_per_pass_usd: float | None = Field(
        None, description="What a passing run cost on average; none when no run passed."
    )
    stale: Literal["program", "age", "cases"] | None = Field(
        None,
        description="Why the measurement can't be trusted any more: the agent program changed, it is older than the "
        "configured number of days, or the cases that measured it changed. It counts as unknown for routing.",
    )
    below_min: bool = Field(False, description="The pass rate is under the configured minimum score.")


class AiModelSkills(BaseModel):
    model: str = Field(description="The short name the person gave the model, never its id.")
    measure: Literal["waiting", "measuring", "failed"] | None = Field(
        None,
        description="Where a measuring the person asked for stands: waiting its turn, running, or failed (then "
        "`measure_why` says why). None when none is asked for.",
    )
    measure_why: ScreenText | None = Field(None, description="Why the last measuring failed, in plain words.")
    measure_done: int = Field(0, description="How many of the asked-for measuring's runs are finished and kept.")
    measure_total: int = Field(0, description="How many runs it makes in all; 0 when that isn't kept.")
    measure_spent_usd: float | None = Field(
        None,
        description="What it has cost so far; none for an account that costs nothing by the call, and while its cost "
        "isn't known.",
    )
    measure_cost_unknown: bool = Field(
        False, description="Its model has no known price, so what it costs can't be said."
    )
    skills: list[AiSkillView]


class AiAccountSkills(BaseModel):
    name: str = Field(description="The account's short name in ai.yaml.")
    models: list[AiModelSkills]


class AiSkillsView(BaseModel):
    """Every account's models against every skill, for the grid in Settings."""

    min_score: float = Field(description="ai.skills.min_score: the pass rate a skill needs to count as able.")
    stale_days: int = Field(description="ai.skills.stale_days: how long a measurement is trusted.")
    accounts: list[AiAccountSkills]


class AiMeasureIn(BaseModel):
    """What to measure: one of the account's models, or all of them."""

    model_config = ConfigDict(extra="forbid")

    model: str | None = Field(
        None, description="The short name of the model to measure; left out, every model of the account is measured."
    )
    confirmed: bool = Field(
        False,
        description="The person's go for a cost above the amount they asked to be asked about; without it such a "
        "measuring is refused.",
    )


class AiMeasureEstimate(BaseModel):
    """What measuring an account would run and cost, shown before anything is spent."""

    models: list[str] = Field(description="The short names of the models that would be measured, each on its own.")
    level: Literal["open", "internal", "restricted"] | None = Field(
        None, description="The most private material the account is allowed to see; none when it is allowed none."
    )
    cases: int = Field(description="How many cases and pairs each model runs: only those the account may see.")
    skipped: int = Field(description="How many are left out because their material is more private than allowed.")
    state: Literal["no-resources", "none-eligible", "eligible", "measured"] = Field(
        description="Which of the skill check's states this is: the evaluation resources aren't there, none of the "
        "cases may be seen by the account, cases are eligible and nothing is authorized yet, or measured."
    )
    state_text: str = Field(description="The state in plain words, with the case count and the estimate.")
    runs: int = Field(description="How many times each runs.")
    done: int = Field(
        0, description="How many of all the runs an earlier test finished and kept; they aren't made or paid for again."
    )
    usd: float | None = Field(
        None, description="About what the runs still to be made cost; none when a model has no known price."
    )
    confirm_above_usd: float = Field(description="The amount above which the person is asked first.")
    per_day_usd: float = Field(
        description="The most the assistant's work may spend in a day (`ai.budgets.per_day_usd`). A measuring is "
        "counted in it, like any other work; the screen says so beside the price.",
    )
    left_today_usd: float = Field(
        description="What may still be spent today: the day's limit or the month's, whichever is nearer, less what "
        "every recorded run (a measuring's too) has cost, never below nothing."
    )
    passes_limit: bool = Field(
        description="The estimate is more than `left_today_usd`: the measuring would stop when the limit is reached, "
        "keeping what it measured, so starting it needs `confirmed`."
    )
    needs_go: bool = Field(
        description="Starting it needs `confirmed`: the estimate is above the amount to be asked about, or more than "
        "is left today."
    )


class AiMeasureStarted(BaseModel):
    started: list[str] = Field(description="The models whose measuring was started, by short name.")
    already: list[str] = Field(description="The models already waiting or running, left as they were.")
    estimate: AiMeasureEstimate


class AiMeasureStopped(BaseModel):
    stopped: list[str] = Field(description="The models whose measuring was stopped, by short name.")


class AiSwitchProgress(BaseModel):
    """The check that came with a switch of a kind of work's account or model, told beside the accounts while it runs,
    and for some days when it stopped before the end."""

    tier: str = Field(description="The kind of work that was switched.")
    account: str = Field(description="The account it was switched to.")
    model: str = Field(description="The short name of the model it was switched to.")
    checking: bool = Field(description="It waits its turn or runs now; false when it stopped before the end.")
    why: ScreenText | None = Field(None, description="Why it stopped before the end, in plain words.")
    done: int = Field(description="How many of its cases are finished.")
    total: int = Field(description="How many it has in all; 0 before it starts.")
    spent_usd: float | None = Field(
        None,
        description="What it has cost so far; none for an account that costs nothing by the call, and while its cost "
        "isn't known.",
    )
    cost_unknown: bool = Field(False, description="Its model has no known price, so what it costs can't be said.")


class AiAccountChange(BaseModel):
    """A change to an existing account: a new key, other models, or the work it does."""

    model_config = ConfigDict(extra="forbid")

    confirmed: bool | None = Field(
        None,
        description="The person's go for the check that comes with a switch, when it costs more than the amount they "
        "asked to be asked about, its cost isn't known or it is more than is left today; without it such a switch and "
        "check is refused and nothing is changed.",
    )

    key: str | None = Field(None, description="A new pasted key; kept on this computer.")
    key_ref: str | None = Field(None, description="Or where the key is now: env:NAME or file:/path.")
    credential_expires: date | None = Field(
        None, description="The day its key stops working, when the service gives one."
    )
    clear_credential_expires: bool | None = Field(
        None, description="Forget the end date of its key (it has none, or is renewed)."
    )
    label: str | None = Field(None, description="The name the person gives it; empty clears it.")
    wait_seconds: int | None = Field(
        None, ge=5, le=3600, description="How long, in seconds, a call waits with nothing coming from it."
    )
    models: dict[str, str] | None = Field(None, description="Its models, replacing the ones it has.")
    use: dict[str, str] = Field(default_factory=dict, description="Tiers to one of its models by short name.")
    backup: dict[str, str] = Field(
        default_factory=dict,
        description="Tiers to one of its models by short name, added to each tier's backups: the accounts tried in "
        "order when the main one can't answer. An account already a backup there with another model has that entry "
        "moved to this one. Only a checked account, or one accepted unchecked, may be one.",
    )
    accept_unchecked: bool | None = Field(
        None,
        description="Use the account although its check didn't pass, saved with the work it is given here, so one Undo "
        "takes back both.",
    )
    stop_backup: bool | None = Field(None, description="Take the account out of every kind of work's backups.")
    fingerprint: str


class AiAccountRemove(BaseModel):
    """Remove an account, saying which backup takes over the work it did."""

    model_config = ConfigDict(extra="forbid")

    fingerprint: str
    take_over: str | None = Field(
        None,
        description="The name of a backup account that does the removed account's work in its place, for each kind of "
        "work it stands in for; left out, that work has no account until one is chosen.",
    )
    delete_sign_in: bool = Field(
        False,
        description="The person said yes to deleting the saved sign-in this removal deletes at once.",
    )


class AiCheckSize(BaseModel):
    """What one account's connection check involves, for pricing it with a model's price per million tokens."""

    calls: int = Field(description="How many small calls the check makes.")
    input_tokens: int = Field(description="About how many tokens they read together.")
    output_tokens: int = Field(description="About how many tokens they write together.")


class AiCostDay(BaseModel):
    """One UTC day of an account: what its service charged beside what the app worked out."""

    day: date = Field(description="The UTC day (the screen draws it in the person's time zone, marked as a UTC day).")
    reported: bool = Field(description="The service has reported this day; false shows 'not reported yet', never 0.")
    amount: float | None = Field(None, description="What the service charged, in `currency`'s whole units.")
    currency: str | None = None
    read_at: datetime | None = Field(None, description="When the figure was read.")
    open: bool = Field(description="The service may still revise it (today, or a month it hasn't settled).")
    app_usd: float = Field(description="What the app worked out for the same UTC day, in US dollars.")
    by_task: dict[str, float] = Field(
        default_factory=dict, description="The app's figure split by kind of work; the service's has no such split."
    )
    gap: bool = Field(False, description="Today's line about a gap counts this day.")


class AiCostAccount(BaseModel):
    """One account whose service's report is read."""

    name: str
    label: str = ""
    scope: Literal["key", "organization"] | None = Field(
        None, description="key: narrowed to the key it runs with. organization: includes use outside this app."
    )
    read_at: datetime | None = Field(None, description="When the report was last read; none before the first read.")
    partial: bool = Field(False, description="The last read stopped at its page limit: the days may be incomplete.")
    failing: str | None = Field(None, description="The kind of failure when the last reads failed, else none.")
    days: list[AiCostDay] = Field(default_factory=list, description="Newest first.")


class AiCostsView(BaseModel):
    """What each account's service charged beside the app's own figure, per UTC day."""

    accounts: list[AiCostAccount]


class BillingKeyChoice(BaseModel):
    id: str
    name: str
    hint: str = Field(description="The part of the key the service shows, to tell keys apart.")


class BillingKeysRequest(BaseModel):
    """The billing key to list the organization's keys with: pasted or by reference; left out, the saved one."""

    model_config = ConfigDict(extra="forbid")

    key: str | None = None
    key_ref: str | None = None


class BillingKeysView(BaseModel):
    keys: list[BillingKeyChoice] = Field(default_factory=list)
    problem: str | None = Field(None, description="Why the list couldn't be read, in plain words.")


class BillingChange(BaseModel):
    """Add or change what an account's billing report needs. One small report is read first; nothing is saved when it
    fails."""

    model_config = ConfigDict(extra="forbid")

    key: str | None = Field(None, description="A pasted billing key; kept on this computer.")
    key_ref: str | None = Field(None, description="Or where it is: env:NAME or file:/path.")
    key_id: str | None = Field(None, description="The picked key of the service's list; empty: the whole organization.")
    hours: int | None = Field(None, ge=0, le=24, description="How many hours apart it is read; 0 turns it off.")
    fingerprint: str


class AiSwitchEstimate(BaseModel):
    """What the check that comes with a change of account or model would cost, and whether one is offered."""

    offered: bool = Field(
        description="Whether the change switches a tier's account or model while checks on a switch are on."
    )
    usd: float | None = Field(
        None, description="About what the check would cost; none when the new choice has no known price."
    )
    needs_go: bool = Field(
        False,
        description="Making the switch with its check needs `confirmed`: the estimate is above the amount to be asked "
        "about, isn't known, or is more than is left today.",
    )
    confirm_above_usd: float = Field(0, description="The amount above which the person is asked first.")
    left_today_usd: float = Field(0, description="What may still be spent today, by the day's limit or the month's.")
    cases: int = Field(0, description="How many cases the check runs, each `runs` times.")
    runs: int = Field(0, description="How many times each case runs.")


class AiSwitched(BaseModel):
    saved: SettingsSaved = Field(description="What changed in the settings, for the read-back and Undo.")
    checking: bool = Field(
        description="A check of the new choice is running in the background; a failure comes to Today."
    )


class AiMoveReadback(BaseModel):
    """What a saved account's move to its service's own connection would sign in as, from what is known without a
    call, so the person sees it before saying yes."""

    account: str = Field(description="The account's name as the person knows it; it doesn't change.")
    service: str = Field(description="The service's name.")
    key_ending: str = Field(
        description="The last four characters of the key the new connection would use; empty when it can't be read or "
        "is too short to show any."
    )
    key_known: bool = Field(description="Whether the key could be read now.")
    key_differs: bool = Field(description="The new connection would use another key than the account does now.")
    address: str = Field(description="The new connection's host.")
    address_was: str = Field(description="The host the account uses now.")
    address_differs: bool = Field(description="The new connection's host isn't the one used now.")


class AiMoved(BaseModel):
    moved: bool = Field(description="The account now uses its service's own connection.")
    detail: str | None = Field(
        None, description="When it didn't move: why, from the check's own words. The account is as it was."
    )
    saved: SettingsSaved | None = Field(None, description="What changed in the settings, for the read-back and Undo.")


class AiBorrowAnswer(BaseModel):
    """The person's answer to the question of using another kind of work's account while the work's own are paused."""

    model_config = ConfigDict(extra="forbid")

    tier: str = Field(description="The tier whose work waits (the line's `tier`).")
    account: str = Field(description="The account the question offered (the line's `account`).")
    model: str = Field(description="Its model's short name (the line's `model`).")
    use: bool = Field(description="True: use it until the paused account's limit resets. False: keep the work waiting.")


class AiBorrowed(BaseModel):
    released: int = Field(description="How many waiting requests were let go to run on the account at once.")


class AiModelsAsk(BaseModel):
    """Ask a service for its models before the account is saved, with the key the person just pasted."""

    model_config = ConfigDict(extra="forbid")

    endpoint: str = Field(description="The kind of account, from GET /api/ai/endpoints.")
    base_url: str | None = Field(None, description="Its address, for a kind whose address the person enters.")
    accept_unencrypted: bool | None = Field(
        None,
        description="The person accepted that nothing protects what is sent to this http:// address on their own "
        "network. An address on the internet has to be https:// all the same.",
    )
    key: str | None = Field(None, description="A pasted key; used for this request only and never kept.")
    key_ref: str | None = Field(None, description="Or where the key is: env:NAME or file:/path.")
    account: str | None = Field(
        None,
        description="Or an account already saved: its own kind, address and saved key are used, and none of the "
        "other fields are read.",
    )


class AiAccountCheck(BaseModel):
    """Check a new account before it is saved: with the key the person just pasted, every kind of work is tried with the
    exact settings it will use. Nothing is kept."""

    model_config = ConfigDict(extra="forbid")

    endpoint: str = Field(description="The kind of account, from GET /api/ai/endpoints.")
    base_url: str | None = Field(None, description="Its address, for a kind whose address the person enters.")
    accept_unencrypted: bool | None = Field(
        None,
        description="The person accepted that nothing protects what is sent to this http:// address on their own "
        "network. An address on the internet has to be https:// all the same.",
    )
    key: str | None = Field(None, description="A pasted key; used for this request only and never kept.")
    key_ref: str | None = Field(None, description="Or where the key is: env:NAME or file:/path.")
    models: dict[str, str] = Field(description="Short names for the account's models, to their ids.")
    use: dict[str, str] = Field(
        default_factory=dict,
        description="The model each tier would use, by its short name; a tier left out uses the first.",
    )
    agent: dict[str, Any] | None = Field(None, description="For a command-line agent: its `agent` settings.")


class AiAccountChecked(BaseModel):
    """How a new account's check went, in words that fit the kind of account."""

    ok: bool
    reason: Literal[
        "works",
        "key_missing",
        "key_refused",
        "no_credit",
        "unreachable",
        "wait",
        "not_signed_in",
        "model_retired",
        "own_network",
        "failed",
    ]
    message: ScreenText = Field(description="What to do about it, in plain words; empty when it works.")
    model: str | None = Field(None, description="When the service no longer offers a model: its id.")
    next_model: str | None = Field(
        None, description="When the service no longer offers a model: the next model that fits, if the listing has one."
    )
    identity: str | None = Field(None, description="The sign-in the account runs as, when the check found it.")
    identity_unknown: ScreenText | None = Field(
        None, description="Why that can't be told, in plain words, when the account works but it can't."
    )
    program_note: ScreenText | None = Field(
        None,
        description="When an agent program is older than the versions the catalog says were tested: one line naming "
        "its version and how to update it. Advice only; the account still works.",
    )


class AiModelView(BaseModel):
    id: str
    context_tokens: int | None = None
    input_per_million: float | None = Field(None, description="Its price per million tokens read, when listed.")
    output_per_million: float | None = Field(None, description="Its price per million tokens written, when listed.")


class AiModelsView(BaseModel):
    models: list[AiModelView] = Field(
        default_factory=list,
        description="The models the app may use: those listed as retired, or as not answering in text, are left out.",
    )
    suggested: str | None = Field(None, description="The model to offer first for everyday work.")
    suggested_harder: str | None = Field(None, description="The model to offer first for harder work.")
    problem: ScreenText | None = Field(None, description="Why the list couldn't be read, in plain words.")
    problem_kind: str | None = Field(
        None,
        description="The kind of failure behind the problem, when the app knows it (auth, no_key, quota, "
        "provider_down, timeout, offline and the like), so the screen can mark the key only when the key is at fault. "
        "own_network: the address is http:// on the person's own network, which they have to accept first "
        "(`accept_unencrypted`).",
    )
    examples_only: bool | None = Field(
        None,
        description="True when the program doesn't list its own models (a command-line agent): the list holds the "
        "models it is known to take, from the catalog, and the person may type another.",
    )


class LocalServerView(BaseModel):
    """A model server found running on this computer."""

    endpoint: str = Field(description="Its kind of account, from GET /api/ai/endpoints.")
    name: str
    models: list[str]


class AiPriceIn(BaseModel):
    """What a model costs, in US dollars per million tokens, as the person gave it."""

    model_config = ConfigDict(extra="forbid")

    input_per_million: float = Field(ge=0, description="Per million input tokens, in US dollars.")
    output_per_million: float = Field(ge=0, description="Per million output tokens, in US dollars.")


class AiPricesAsk(BaseModel):
    """Which of these models has no price the app knows."""

    model_config = ConfigDict(extra="forbid")

    endpoint: str = Field(description="The kind of account chosen, from GET /api/ai/endpoints.")
    models: list[str] = Field(description="Model ids the person picked.")
    base_url: str | None = Field(
        None, description="The address the person typed, for a kind of account that asks for one."
    )


class AiPricesMissing(BaseModel):
    unpriced: list[str] = Field(
        description="The asked models that have no price in the app's own table, so the form asks the person for it. "
        "Empty for a service on this computer or a program that is not paid by the token."
    )


class AiAccountAdd(BaseModel):
    """A new AI account from the Add account screen. A pasted key is kept on this computer, never in ai.yaml."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="The account's short name in ai.yaml: lowercase letters, digits and dashes.")
    label: str | None = Field(
        None, description='The name the person gives it, shown in lists; left out: the service\'s name and "account".'
    )
    adapter: str = Field(description="The adapter of the kind of account chosen, from GET /api/ai/endpoints.")
    endpoint: str | None = Field(
        None, description="The kind of account chosen; its starting provider settings are added to the account's."
    )
    base_url: str | None = None
    accept_unencrypted: bool | None = Field(
        None,
        description="The person accepted that nothing protects what is sent to this http:// address on their own "
        "network. An address on the internet has to be https:// all the same.",
    )
    key: str | None = Field(None, description="A key pasted on the screen; kept in this computer's private folder.")
    key_ref: str | None = Field(None, description="Or a reference: env:NAME or file:/path.")
    credential_expires: date | None = Field(
        None, description="The day its key stops working, when the service gives one."
    )
    models: dict[str, str] = Field(description="Short names for the account's models, to their ids.")
    allowed_data: list[Literal["open", "internal", "restricted"]] = Field(default_factory=lambda: ["open"])
    work_data: Literal["", "not_now"] | None = Field(
        None,
        description="not_now when the person was asked whether this account may read their work mail and notes and "
        "chose Not now: Today then offers Allow until they do. Left out when they allowed it or were not asked.",
    )
    agent: dict[str, Any] | None = Field(None, description="For a command-line agent: its `agent` settings.")
    use_for: list[str] = Field(
        default_factory=list, description='Tiers this account\'s first model should do ("routine", "deep").'
    )
    use: dict[str, str] = Field(
        default_factory=dict,
        description="Tiers to one of this account's models by its short name, such as an everyday model for "
        "routine and a stronger one for deep; it wins over use_for for the tiers it names.",
    )
    prices: dict[str, AiPriceIn] = Field(
        default_factory=dict,
        description="What the person said a model costs when neither the service's list nor the app's own table has a "
        "price for it, by the model's short name from `models`: each is kept as a price in the settings "
        "(`ai.prices`, under the account and the short name), where the estimates and the spending limits read it.",
    )
    flat_rate: bool | None = Field(
        None,
        description="The person's answer to whether the account costs nothing more per run (a subscription): kept as "
        "`ai.providers.<name>.flat_rate`. True lets a run on a model with no known price go without waiting for the "
        "person's go; left out, the account's kind decides (a server on this computer is flat, a command-line agent "
        "counts as money until answered, any other account is not).",
    )
    fingerprint: str


class AiAccountAdded(SettingsSaved):
    """The settings saved for a new account, and what filling its tiers on its own could not do."""

    unmatched_tiers: list[str] = Field(
        default_factory=list,
        description="Tiers the service's recommended setup names but none of the account's models matched: each is "
        "left as it would be with no recommendation (a tier made for the recommendation is not made).",
    )
    price_filled_tiers: list[str] = Field(
        default_factory=list,
        description="Tiers filled by price because the service has no recommended setup: they are not checked until "
        "the connection test passes, like any account the person has not accepted unchecked.",
    )


class AiTestResult(BaseModel):
    """One kind of work's account, tested: whether it answered, in plain words."""

    tier: str = Field(description='The kind of work: "routine" (everyday) or "deep" (harder), or another tier.')
    account: str = Field(description="The account's short name, as the person named it.")
    main: bool = Field(description="It is the tier's main account; otherwise a fallback.")
    ok: bool
    detail: ScreenText = Field(
        description='"answered", followed by any setting that was left out and why, or what went wrong in plain words.'
    )
    reason: Literal["model_retired"] | None = Field(
        None,
        description="When the test stopped because the service no longer offers the model it used for that work: "
        "model_retired. The account remembers the refusal.",
    )
    work: str | None = Field(
        None, description="With model_retired: the kind of work (a tier) whose model the service refused."
    )
    model_short: str | None = Field(
        None, description="With model_retired: the short name, under the account's models, of the model refused."
    )
    next_model: str | None = Field(
        None,
        description="With model_retired: the id of the next model the service's own listing says fits that kind of "
        "work, never the one refused or one it refused before; none when the listing has no other. Never shown.",
    )
    program_note: ScreenText | None = Field(
        None,
        description="When the account's agent program is older than the versions the catalog says were tested: one "
        "line naming its version and how to update it. Advice only; the result is still its own.",
    )


# ---- asking the assistant --------------------------------------------------------------------------------------------


class PointedPick(BaseModel):
    model_config = ConfigDict(extra="forbid")

    words: str = Field(min_length=1, max_length=300, description="The reference, as the person wrote it.")
    file: str = Field(
        pattern=r"^(FILE|SRC)-[1-9][0-9]*$",
        description="The id of the file they picked, or of the saved item that holds it when it has no record.",
    )


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=2000)
    side: str | None = Field(
        None,
        description="The side (the id of its top project) the person chose to ask about. The answer then draws only on "
        "that side's items and may draft for it; with none, it spans every side and only says what it would write.",
    )
    again: str | None = Field(
        None,
        description="The ask this one asks again: it ended with nothing to read, or more than one file had the name "
        "the person wrote and they picked one.",
    )
    thread: str | None = Field(
        None,
        description="The first ask of a thread the person chose to continue in Ask (Continue in a conversation): this "
        "ask is the person's reply in it. It is on the thread's side, whatever `side` says.",
    )
    opened_from: RecordRef | None = Field(
        None,
        description="The record page or search result Ask was opened from, so that Continue in a conversation can open "
        "the thread on that record. It does not change what the answer reads.",
    )
    picked: list[PointedPick] = Field(
        default_factory=list,
        description="With `again`: the file the person picked for each reference, by the file's id. The id is checked "
        "again against what the ask may read when it runs.",
    )


class AnswerCorrectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str = Field(min_length=1, max_length=2000, description="What the answer got wrong, in the person's words.")


class AnswerVerdictIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    helpful: bool = Field(description="True for Helpful, false for Not helpful.")


class CiteView(BaseModel):
    quote: str = Field(description="The exact words from the cited material; the input's own text, never checked.")
    source: str | None = None
    record: SaidRecordView | None = Field(None, description="The record the words stand in, for its link.")
    place: Literal["guide", "settings"] | None = Field(
        None, description="Where the words stand when that is no record; empty with no record when it isn't known."
    )


class AnswerView(BaseModel):
    text: ScreenText
    cites: list[CiteView]
    asks: ScreenText | None = Field(
        None,
        description="The question the assistant put to the person, when it needs their reply before it can answer; "
        "shown apart from the text. The reply is the next message of the same conversation.",
    )
    part_unbacked: bool | None = Field(
        None, description="Part of the answer rests on words that were found nowhere, so the screen says so."
    )


class SettingProposalView(BaseModel):
    id: str
    version: int
    key: str
    value: Any = None
    why: ScreenText
    status: Literal["open", "applied", "dismissed"]


class ReportView(BaseModel):
    id: str
    version: int
    title: str
    text: str
    status: Literal["draft", "sent", "dismissed"]


class AskView(BaseModel):
    """One question the PM asked and what came of it."""

    id: str
    version: int = Field(1, description="The request's version, sent back with the go when it waits for one.")
    question: str
    state: Literal["queued", "running", "review", "done", "needs_you", "failed"]
    waiting: ScreenText | None = None
    created_at: str
    changeset: str | None = None
    answer: AnswerView | None = None
    unanswered: Literal["not_backed", "taken_back", "changed", "nothing"] | None = Field(
        None,
        description="Why a question that has ended has no answer to read: the words the answer quoted stood nowhere in "
        "what is saved, something was changed with no answer written, or nothing came of it. None when it has one, or "
        "is still being worked on.",
    )
    verdict: Literal["helpful", "not_helpful"] | None = Field(
        None, description="What the person said about the answer, when they did (and haven't taken back)."
    )
    verdict_signal: str | None = Field(None, description="The signal behind the verdict, which Undo takes back.")
    proposals: list[SettingProposalView] = Field(default_factory=list)
    reports: list[ReportView] = Field(default_factory=list)
    about: RecordRef | None = Field(
        None, description="For a message in a conversation on a record: the record it is about."
    )
    opened_from: RecordRef | None = Field(
        None, description="For an ask opened from a record or a search result: that record."
    )
    thread: str | None = Field(
        None,
        description="For the first ask of a thread kept in Ask: its own id. The later asks of the thread are in "
        "`follow_ups`, so Ask lists the thread as one row.",
    )
    follow_ups: list[AskView] = Field(
        default_factory=list,
        description="For a thread kept in Ask: the person's later messages and what came of each, oldest first.",
    )
    earlier_tries: list[AskView] = Field(
        default_factory=list,
        description="The same question asked before this try, and what came of each, newest first. Ask lists the "
        "question once, under its latest try.",
    )
    waiting_for_go: bool = Field(
        False, description="The work is estimated and waits for the person's go (Today has its line)."
    )
    estimate_usd: float | None = Field(None, description="What the work was estimated to cost, when it waits for a go.")
    reviewed: bool = Field(False, description="What the assistant changed was shown to the person.")
    side: str | None = Field(
        None, description="For an ask scoped to one side: that side (the id of its top project); none spans every side."
    )
    attachments: list[AttachmentView] = Field(
        default_factory=list,
        description="For a message that came with files or pictures: each, and whether it went with the message.",
    )
    pointed: PointedView | None = Field(
        None,
        description="The saved links and files the question pointed at: what was read (each opens in the reader), what "
        "couldn't be read and why, and where Paste it goes. None when it pointed at nothing.",
    )
    ops: list[OpView] = Field(
        default_factory=list,
        description="The changes the assistant proposed with its answer, other than the answer itself, a suggested "
        "setting and a drafted report, each kept or dropped by the person: an applied one is dropped with POST "
        "/api/changesets/{id}/undo naming its index; one held for the person is kept with POST "
        "/api/changesets/{id}/ops/{index}/release or dropped with .../decline.",
    )


class ContinuedView(BaseModel):
    """Where an ask went when the person chose Continue in a conversation."""

    about: RecordRef | None = Field(
        None,
        description="The record whose conversation now holds the ask as its first turn; none when the thread stays in "
        "Ask, as one row.",
    )
    thread: str | None = Field(None, description="The thread's id (the first ask) when it stays in Ask.")


class DisclosureView(BaseModel):
    """What is shown before something is sent to the assistant, worked out without calling any AI account."""

    kind: Literal["ask", "conversation", "hand_in", "task"]
    task: str | None = Field(None, description="For an add-on's kind of work: its namespaced name.")
    side: str | None = Field(None, description="The side the work is bound to (the id of its top project).")
    side_name: str | None = Field(None, description="The side's name.")
    spans_every_side: bool = Field(False, description="No side was chosen and the workspace has more than one.")
    record: RecordRef | None = Field(
        None, description="For a conversation or an add-on's work: the record whose text is sent with it."
    )
    account: str | None = Field(
        None,
        description="The account that would answer, by its short name in ai.yaml (the screen shows its name in "
        "Settings, never a model's); none when no account is set up for this work.",
    )
    data_path: Literal["local", "remote", "unknown"] | None = Field(
        None, description="Where the account's data goes; none without an account."
    )
    price_state: Literal["priced", "flat", "unknown"] | None = Field(
        None, description="Whether a run is priced per use, on a flat plan, or not known; none without an account."
    )
    confirm_above_usd: float = Field(
        description="ai.budgets.confirm_above_usd: the amount above which the person is asked."
    )
    go_needed: bool = Field(
        False, description="A run in this price state waits for the person's go for want of a price."
    )
    level: Literal["open", "internal", "restricted"] = Field(
        "internal",
        description="The level of privacy the work would carry, which decides the accounts that may read it.",
    )
    blocked_accounts: list[str] = Field(
        default_factory=list,
        description="When no account takes the work only because none that would may see its level: those accounts, "
        "by their short names. Empty when an account takes it or when none is set up at all.",
    )
    history_results: int = Field(0, description="For a question or a conversation: how many older items may be added.")
    level_because: Literal["side", "chosen", "record"] | None = Field(
        None,
        description="Why the work counts as that level: it is on a side that carries it, the person gave it that "
        "level, or the record it is about does. None when none of those is the reason.",
    )
    level_side_name: str | None = Field(None, description="For level_because side: the side's name.")
    parts: int = Field(
        0,
        description="For an ask or a conversation: how many saved parts (a link or a file by name) the words typed so "
        "far point at that the work may read, worked out by the same rule that reads them when the work runs.",
    )


class UnusedAttachmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=300)
    reason: str = Field(max_length=500)


class ConversationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=4000, description="What the person says about the record.")
    attached: list[str] = Field(
        default_factory=list,
        description="The saved inputs made from the files sent with the message, by id (from the attach call).",
    )
    pictures: list[str] = Field(
        default_factory=list,
        description="The kept pictures sent with the message, by file id: their reading is the message's first work.",
    )
    unused: list[UnusedAttachmentIn] = Field(
        default_factory=list, description="The files that couldn't be used, named under the message."
    )


class AttachedView(BaseModel):
    """What became of one file or picture the person sent with a message."""

    name: str
    status: Literal["read", "picture", "kept"] = Field(
        description="read: its words were saved as an input. picture: kept, read once the message is sent. kept: kept "
        "in the person's files and not used."
    )
    source: str | None = None
    file: str | None = None
    reason: str | None = None


class AttachmentView(BaseModel):
    """One file or picture under a message: whether it went with the message."""

    name: str
    state: Literal["used", "reading", "not_used"]
    reason: str | None = None
    source: str | None = Field(None, description="The saved input it became, when it did.")


class ConversationSourceView(BaseModel):
    """One saved input a conversation drew on."""

    source: str
    title: str
    origin: Literal["pasted", "file", "picture", "link", "saved"]
    side: str | None = None
    side_name: str | None = None
    outside: bool = Field(description="Its words came from outside: not the person's own, and not words they pasted.")


class ConversationSourcesView(BaseModel):
    sources: list[ConversationSourceView]


class ConversationView(BaseModel):
    """The conversation kept on one record: each message and what came of it, oldest first."""

    kind: str
    id: str
    turns: list[AskView]


class ScopedOriginalView(BaseModel):
    """A saved input a conversation drew on that may go with scoped work, to tick."""

    source: str
    title: str
    origin: Literal["pasted", "file", "picture", "link", "saved"] = Field(
        description="How it came into the conversation: pasted words, a file, a picture, a link, or an input saved."
    )
    outside: bool = Field(description="Its words came from outside: not the person's own, and not words they pasted.")


class ScopedStayingOutView(BaseModel):
    """An original on another side, which stays out of the work."""

    title: str | None = Field(None, description="Its title, only when the person may see it there; otherwise none.")


class ScopedStepView(BaseModel):
    """What is shown before private discussion becomes work on one side."""

    side: str
    side_name: str
    instruction: str = Field(
        description="The person's own latest message, to edit and confirm; never the assistant's words."
    )
    goes: list[ScopedOriginalView]
    stays_out: list[ScopedStayingOutView]
    messages: int = Field(description="How many of the person's messages stay private.")
    answers: int = Field(description="How many answers stay private.")


class ScopedWorkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    side: str = Field(description="The side the work is for, by its id.")
    instruction: str = Field(
        min_length=1, max_length=INSTRUCTION_CHARS, description="The instruction the person confirmed."
    )
    originals: list[str] = Field(
        default_factory=list, description="The saved inputs the person ticked, by id; the server checks each again."
    )


class ScopedWorkMade(BaseModel):
    request: str
    side: str
    side_name: str


class ProposalApply(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fingerprint: str
    read_version: int


class WatchRunView(BaseModel):
    started_at: str
    outcome: Literal["ok", "baseline", "failed", "offline", "throttled"]
    retry_at: str | None = Field(None, description="For a throttled read: not read again before this time.")
    error_kind: str | None = None
    error: ScreenText | None = None
    error_own: bool | None = Field(
        None,
        description="The error is in the app's own words and may be the sentence; otherwise it is a service's reply, "
        "shown only behind a button and never as the sentence.",
    )
    error_advice: str | None = Field(
        None,
        description="For a failed read: the wording key of what to do about it, when the connector named one. The "
        "screen words it from its sheet; without one the kind's usual advice applies.",
    )
    older_copy: bool | None = Field(
        None,
        description="True when the source served a copy older than the newest one it has served: nothing was "
        'compared, so the screen says so instead of "nothing new".',
    )
    new: int = 0
    changed: int = 0
    removed: int = 0
    unsorted: ScreenText | None = Field(
        None,
        description="When some of the read's mail wasn't sorted by the assistant: why, in plain words. That mail was "
        "handed in as work. None when all of it was sorted or placed by the rules.",
    )
    skipped: dict[str, int] = Field(
        default_factory=dict,
        description="How many things this read skipped, by kind (`too_large`, `other`). A kind with none is left out.",
    )


class SourceSecretView(BaseModel):
    """Where one of a source's secret settings (a password, a private address) is read from, never its value."""

    field: str = Field(description="The setting's dotted name, as in the kind's form items.")
    where: Literal["kept", "env", "file", "other"] = Field(
        description="kept: typed on this screen and kept by the app on this computer; env: read from a named "
        "environment variable; file: read from a file of the person's own; other: another way of keeping it."
    )
    name: str | None = Field(None, description="The variable's name, or the file's path; empty when it is kept.")


class WatchSourceView(BaseModel):
    """One place the assistant keeps reading, from watch.yaml, with its last read."""

    id: str
    label: str
    connector: str
    connector_label: str = Field(description="What kind of place it is, in words; empty when no connector runs it.")
    reads: list[Literal["mail", "calendar"]] = Field(
        default_factory=list, description="Whether the place is mail, a calendar, or neither (empty)."
    )
    enabled: bool
    every_minutes: int = Field(
        description="How often it is read: its own interval when one was set by hand, else the mail or calendar "
        "interval in Settings (watch.mail_read_minutes, watch.calendar_read_minutes)."
    )
    every_minutes_set: bool | None = Field(None, description="Whether the interval was set by hand for this source.")
    stance: Literal["follow", "understand"] | None = Field(
        None,
        description="follow (Mine to track) or understand (Only to understand: another group's work, read and kept "
        "as facts, with nothing chased from it). Always given by the app.",
    )
    holds: Literal["meetings", "absence"] | None = Field(
        None,
        description="For a calendar: meetings (Meetings) or absence (Who is away: its entries are read into the days "
        "the people they name are away). Always given by the app.",
    )
    unmatched_names: list[str] = Field(
        default_factory=list,
        description="For a calendar that holds who is away: the names its last read gave that no known person has, "
        'each offered with "Add as a person" (POST /api/people, then read it again).',
    )
    role: Literal["sent", "deleted"] | None = Field(
        None, description="What a mail source the app started beside a mailbox holds: sent mail, or mail they deleted."
    )
    author: str | None = Field(None, description="The person or team whose work all it holds is, as an id.")
    author_name: str | None = Field(None, description="Their name, for showing; empty when none is set or it is gone.")
    account: str | None = Field(
        None, description="For a source of an add-on that signs in as you: the account it reads, by its address."
    )
    mailbox: str | None = Field(
        None,
        description="For a part of a mailbox (its sent mail): the id of the mailbox's source. It has that source's "
        "sides, privacy and sign-in, and is turned off and removed with it.",
    )
    removal_deletes_sign_in: bool | None = Field(
        None,
        description="Removing it would delete a saved password or key from this computer at once, because its kept "
        "secrets have no grace period for Undo (`storage.kept_secrets.undo_grace_minutes` is 0). The screen "
        "asks first and says so; with False or none it removes at once with Undo.",
    )
    account_state: Literal["signed_in", "expired", "signed_out"] | None = Field(
        None,
        description="For a source that reads through a sign-in: where that sign-in stands for the account it reads "
        "(signed in; expired, which includes the service having refused it at the last read; or signed out). None "
        "for a source that signs in to nothing. Only a source whose account is signed in is being read: the screens "
        "never say Read for another.",
    )
    sign_in: str | None = Field(
        None,
        description="The name of the sign-in it reads through, which signing in again opens; none when it has none.",
    )
    sides: list[str] = Field(
        default_factory=list,
        description="The sides (top projects) it serves, in the order they are kept; empty when it names none.",
    )
    color: CalendarColor | None = Field(
        None, description="For a calendar: the color of its mark on the schedule, from a short named list."
    )
    shown_color: CalendarColor | None = Field(
        None,
        description="For a calendar: the color its mark has on the schedule: the one the person picked, else one the "
        "app gave it by its place among the calendars, so no two of the first eight share one. None for a source "
        "that isn't a calendar.",
    )
    capture: bool | None = Field(
        None,
        description="For a mail source: whether everything it reads is mail the person sent themselves to keep track "
        "of; the mail in it from their own address is handed in as their own words.",
    )
    capture_address: str | None = Field(
        None,
        description="For a mail source: an address such as an alias of their own, mail to which from their own address "
        "is handed in as their own words.",
    )
    items: int = Field(description="Items it held at the last read.")
    reading_now: bool | None = Field(
        None,
        description="Given only by POST /api/watch/{id}/read, and true when another read of this source was already "
        "under way, so the press read nothing and the rest of this answer is the source as it stands. The screen says "
        "so, and says what that read found when the list shows it ended.",
    )
    data_level: Literal["open", "internal", "restricted"] | None = Field(
        None, description="How sensitive what it holds is: its items go only to AI accounts allowed this level."
    )
    data_level_from: Literal["source", "side", "kind", "default"] | None = Field(
        None,
        description="Where that level comes from: the source's own setting, the sides it serves, its kind of source, "
        "or the default for all sources.",
    )
    data_level_sides: list[str] = Field(
        default_factory=list,
        description="When the level comes from the sides it serves: the names of the sides that give it.",
    )
    data_level_own: Literal["open", "internal", "restricted"] | None = Field(
        None, description="The level the source itself sets, when it sets one."
    )
    data_level_side_level: Literal["open", "internal", "restricted"] | None = Field(
        None,
        description="The level the sides it serves give it, whether or not the source sets its own; none when it "
        "serves no side.",
    )
    last: WatchRunView | None = None
    skipped: dict[str, int] = Field(
        default_factory=dict,
        description="How many things the source's latest read skipped, with what its older-mail and header reads "
        "skipped, by kind (`too_large`, `other`). A kind with none is left out, so empty says nothing was skipped.",
    )
    read_at: str | None = Field(
        None, description="When it was last actually read; a try that found no network or failed doesn't count."
    )
    old_data_days: int | None = Field(
        None,
        description="Whole days old the source's own data is, when its latest read served data older than its "
        "`data_fresh_hours`; none when it is fresh or the source says no time. Its last read is never worded as "
        '"nothing new" while this is set.',
    )
    stale: bool | None = Field(
        None,
        description="On, read before, and not read successfully within `watch.stale_after_hours`: Today names it "
        "instead of saying nothing needs the person.",
    )
    quiet_since: str | None = Field(
        None,
        description="For a watched folder: when its newest file was changed, when that is longer ago than its read "
        "interval times `watch.unread_gap_factor` and it can't say its data is fresh. The screen says there is no "
        'new file since then and that whether it is still syncing can\'t be seen from here, never "nothing new", '
        "and never counts it as verified coverage. None otherwise.",
    )
    serving_older_copy: OlderCopyView | None = Field(
        None,
        description="Set while the source's latest read served an older copy that nothing was compared with and the "
        "person hasn't chosen to use that copy from now on. Never counted as good coverage.",
    )
    failures: int = Field(0, description="Failed reads in a row.")
    problem: ScreenText | None = Field(None, description="Why it can't be read, and what to do, while it fails.")
    looked_back_to: date | None = Field(
        None,
        description="For a source whose first read took it in quietly: the day before which its mail wasn't looked "
        "at. None for a source with no mail or another kind of first read.",
    )
    older_waits: bool | None = Field(
        None,
        description="True while the source's older mail, its first window included, waits for the person's answer to "
        'how far back to read (no answer, or "not now"): none of it is read until they choose. None otherwise.',
    )
    from_now_on: date | None = Field(
        None,
        description="For a mail source of an account the person set to From now on: the day their choice began for "
        "it. Mail before that day was left out by their choice, so the screen says that instead of saying it has not "
        "been read yet. None when the person made no such choice, and when part of the source's first window had "
        "already started when they made it.",
    )
    look_back_choices: list[int] = Field(
        default_factory=list,
        description="When `looked_back_to` is set and the source can be asked for older mail: how many more days the "
        "person can ask to look, to pick from. Empty when the source can't be asked, so none is offered.",
    )
    full_read_open: bool | None = Field(
        None,
        description="True while the source's first sign-in still has its question open: how far back to read its "
        'mail in full. It stays true until the person answers, "not now" included. The question is open from the '
        "moment the source exists, before its first read.",
    )
    full_read_later: bool | None = Field(
        None,
        description='True when the person answered "not now" and older mail still waits: the same choice stands in the '
        "source's settings, and nothing asks about it.",
    )
    full_read_choices: list[int] = Field(
        default_factory=list,
        description="The reaches in days the workspace offers for that question, in the order offered.",
    )
    full_read_chosen: int | None = Field(
        None,
        description='The answer given to that question before the source\'s first read, in days (0 for "not now"), '
        "kept until the read lands and the answer takes effect. None when no answer waits.",
    )
    older_read: OlderReadView | None = Field(
        None, description="Set while a read of older mail that stopped partway waits to carry on."
    )
    reading: SourceReadingView | None = Field(
        None, description="Where this source's reading stands: the phase every screen tells for it."
    )
    secrets: list[SourceSecretView] = Field(
        default_factory=list, description="Where each secret setting it has set is read from."
    )


class AccountHealthRun(BaseModel):
    """A source's latest try, as far as an account's standing is told from it."""

    outcome: Literal["ok", "baseline", "failed", "offline", "throttled"]
    error_kind: str | None = None
    started_at: str
    retry_at: str | None = Field(None, description="For a throttled read: not read again before this time.")


class AccountHealthSource(BaseModel):
    """What Today needs of one source to tell which accounts are not being read: the source list's own answers for the
    same fields, read together instead of building each source's whole view."""

    id: str
    label: str
    connector: str
    connector_label: str = Field(description="What kind of place it is, in words; empty when no connector runs it.")
    reads: list[Literal["mail", "calendar"]] = Field(default_factory=list)
    enabled: bool
    account: str | None = None
    account_state: Literal["signed_in", "expired", "signed_out"] | None = Field(
        None,
        description="Where the sign-in the source reads through stands for its account, as the source list says it; "
        "none for a source that signs in to nothing.",
    )
    sign_in: str | None = Field(
        None,
        description="The name of the sign-in it reads through, which signing in again opens; none when it has none.",
    )
    sides: list[str] = Field(default_factory=list)
    last: AccountHealthRun | None = Field(None, description="Its latest try; none before the first.")
    read_at: str | None = Field(
        None, description="When it was last actually read; a try that found no network or failed doesn't count."
    )


class MailFoldersView(BaseModel):
    """The folders of a mail source to pick from (design 6.33): every folder that can be read, `sent` the one the mail
    server marks as the sent mail (none when it marks none, so the person picks), and `taken` the folders already read
    by a source of the same mailbox, the source's own included."""

    folders: list[str]
    sent: str | None = None
    taken: list[str] = Field(default_factory=list)
    listed: bool = Field(
        True,
        description="Whether `folders` is the mailbox's own list. False for an add-on's mail, which can't be asked for "
        "its folders: `folders` is then the usual names for sent mail, the likeliest first, and the person may name "
        "another.",
    )
    spelled: dict[str, str] = Field(
        default_factory=dict,
        description="The real spelling of each folder this source's settings hold in the encoded form mail servers "
        "use, by the form held: saved before names were shown as they are spelled, and still working.",
    )
    reason: Literal["unavailable"] | None = Field(
        None,
        description="Why `folders` is empty when the mailbox could not be asked (its settings are incomplete); the "
        "screen words it.",
    )


class SentFolderDismissIn(BaseModel):
    """The sources whose Sent-folder line the person dismisses (or takes the dismissal back of) in one call."""

    model_config = ConfigDict(extra="forbid")

    sources: list[str] = Field(min_length=1, description="The watched sources' ids, one for each mailbox.")


class SentFolderIn(BaseModel):
    """Read a mailbox source's sent folder as a source of its own: the `folder`, picked from GET
    /api/watch/{source}/folders, and the `label` the new source is shown by."""

    model_config = ConfigDict(extra="forbid")

    folder: str | None = Field(
        None, description="The folder to read; left out, the one the mail server itself marks as sent mail."
    )
    label: str | None = Field(None, description="What the new source is shown as; left out, the account and folder.")
    fingerprint: str


class WatchAuthorOption(BaseModel):
    """Someone a source can be credited to: the person themselves, a colleague or a team."""

    id: str
    name: str
    kind: Literal["you", "person", "team"]


ItemKind = Literal["mail", "calendar", "file", "page", "action", "question", "other"]


class AutoClosedView(BaseModel):
    """A watched change a triage rule closed before the assistant read it."""

    id: str
    version: int
    title: str
    source: str = Field(description="The watched source's label.")
    change: Literal["new", "changed", "removed"]
    rule: str
    reason: str
    created_at: str


class SilentCloseView(BaseModel):
    """Something closed, dropped, set aside or answered that the person neither made nor saw: what, when, by which rule
    or run, and why."""

    ref: str = Field(description="Names the close, for marking it seen.")
    kind: Literal["rule", "set_aside", "assistant"] = Field(
        description="rule: a triage rule closed a change before it was read. set_aside: mail set aside as not work by "
        "a rule or the assistant's sorting. assistant: an action or question the assistant closed as data."
    )
    how: Literal["closed", "set_aside", "dropped", "answered"]
    title: str = Field(description="What was closed: the change's or mail's title, the action's or question's words.")
    when: str
    why: str = Field(description="The rule's reason, the assistant's reason or the words it cited.")
    rule: str | None = Field(None, description="The rule's name, for a close a rule made.")
    run: str | None = Field(None, description="The assistant's run that made the close, if one did.")
    request: str | None = None
    changeset: str | None = None
    snapshot: str | None = Field(None, description="The mail item, for one set aside.")
    record: RecordRef | None = Field(None, description="The record that was closed.")
    item: ItemKind = Field("other", description="What kind of item was closed (mail, a file, a page, an action...).")
    source: str | None = Field(None, description="The saved input the close rests on (a mail, a file), to open it.")
    source_title: str | None = Field(None, description="That input's title, as the row names it.")
    side: str | None = Field(None, description="The side of the record that was closed; none when it is on no side.")


class CloseKindCountView(BaseModel):
    kind: Literal["rule", "set_aside", "assistant"]
    total: int = Field(description="Closes of this kind in the period.")
    silent: int = Field(description="Of those, the ones nobody has seen.")


class CloseMeasureView(BaseModel):
    """Silent closes out of all closes in the period, with the counts behind the rate."""

    days: int = Field(description="How many days back the period looks (the quality window).")
    since: str
    until: str
    total: int = Field(description="All closes in the period, the person's own and approved ones included.")
    silent: int
    by_person: int = Field(description="Closes the person made themselves.")
    approved: int = Field(description="Closes the assistant or a rule made that the person then saw and approved.")
    rate: float | None = Field(None, description="Silent over total; empty when nothing was closed.")
    kinds: list[CloseKindCountView]


class SilentClosesView(BaseModel):
    count: int = Field(description="How many closes nobody has seen, in the period.")
    closes: list[SilentCloseView] = Field(description="Those closes, newest first.")
    measure: CloseMeasureView


class SilentCloseSeen(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ref: str = Field(description="The close's `ref`, from the list.")


class SinceEntryView(BaseModel):
    """One thing the assistant or a rule did since yesterday (design 6.32, 6.35), the newest thing done to its record.
    The screen words it from `act`, `title` and `because`: `quote` is the exact words it rested on, said by `said_by`
    (a person's id when they are a known person) under `said_by_name`, their name or the sender as written; `by_you`
    when it was the person themselves), `reason` the rule's own words (or the assistant's, for a
    drop), `day` the date a move or a reply carries and `detail` what was heard (news, a delivered part, an answer).
    `seen` follows the silent-close rule for closes and is whether the person looked the change over for the rest.
    `changed_since` says the item no longer holds what was done then: `you` changed it, or something `other` did.
    `undo` says how to put it back: `changeset` (POST /api/changesets/{changeset}/undo with `ops: [op]`),
    `closer_look` (POST /api/requests/{request}/closer-look with `version`) or `set_aside` (POST
    /api/set-aside/{snapshot}/work with `version`); none when it can no longer be put back."""

    ref: str
    act: Literal["added", "closed", "moved", "merged", "dropped", "set_aside", "news"]
    title: str
    when: str
    because: Literal["said", "rule", "sorting", "replied", "meeting"]
    seen: bool
    undo: Literal["changeset", "closer_look", "set_aside"] | None = None
    quote: str | None = None
    said_by: str | None = None
    said_by_name: str | None = None
    by_you: bool = False
    reason: str | None = None
    day: date | None = None
    detail: str | None = None
    record: RecordRef | None = Field(None, description="The action or question it is about, which the screen opens.")
    filed: FiledView | None = Field(
        None, description="For a new item filed by words or the sender's domain: why, and where it can move."
    )
    changed_since: Literal["you", "other"] | None = Field(
        None, description="Who changed the item since, when it is no longer as this line says."
    )
    changeset: str | None = None
    op: int | None = None
    request: str | None = None
    snapshot: str | None = None
    version: int | None = Field(None, description="The version of the request or mail item read, for its undo.")


class SinceYesterdayView(BaseModel):
    """What changed since yesterday as drawn at `as_of`, newest first, from `since` (the start of the previous day on
    the person's clock, or when they last opened this list, if later). `unseen` counts the entries not yet seen.
    Opening the list is POST /api/since-yesterday/seen with `as_of`, which marks everything made up to then as seen."""

    as_of: datetime
    since: datetime
    unseen: int
    entries: list[SinceEntryView]


TAB_WORDS = (
    "For Handled for you: the list that holds the first of what is counted (Set aside, then Read), where the screen "
    "opens when followed from its count; empty for every other screen and when nothing is counted."
)
TABS_WORDS = (
    "For Handled for you: how many of the counted rows are on each list (Set aside, Read), so each tab can say how "
    "many new rows it holds; the numbers add up to the count, and a list with none is left out. Empty for every "
    "other screen."
)


class SideCount(BaseModel):
    side: str = Field(description="The id of the side's top project.")
    count: int = Field(
        description="How many wait on that side, counting what is on no side too (it shows on every side)."
    )
    tab: str | None = Field(None, description=TAB_WORDS)
    tabs: dict[str, int] = Field(default_factory=dict, description=TABS_WORDS)


class ViewCount(BaseModel):
    view: str = Field(description="The id of the view.")
    count: int = Field(
        description="How many wait in that view: those in its projects, those on no project at all in its side and "
        "those on no side."
    )
    tab: str | None = Field(None, description=TAB_WORDS)
    tabs: dict[str, int] = Field(default_factory=dict, description=TABS_WORDS)


class WaitingCount(BaseModel):
    """How many things wait on one screen: all of them, and for each side the ones that show under its tab."""

    total: int
    tab: str | None = Field(None, description=TAB_WORDS)
    tabs: dict[str, int] = Field(default_factory=dict, description=TABS_WORDS)
    sides: list[SideCount] = Field(
        default_factory=list,
        description="One entry for each side the person has, Personal first; empty with no side beside Personal.",
    )
    views: list[ViewCount] = Field(
        default_factory=list,
        description="One entry for each view the person has, in the views' order; empty with no views.",
    )


class WaitingCounts(BaseModel):
    """What waits for the person on each screen that lists it, for the side menu and the side tabs."""

    changed: WaitingCount = Field(description="What changed: finished work the person has not been shown yet.")
    followups: WaitingCount = Field(description="Follow-ups: what is ready to send.")
    open: WaitingCount = Field(description="To-dos and questions: what waits on the person themselves.")
    handled: WaitingCount = Field(description="Handled for you: what was handled since the person last opened it.")
    people: WaitingCount | None = Field(
        None, description="People: who the assistant added and the person has not opened or changed yet."
    )


class LookedAt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    screen: Literal["handled", "changed"] = Field(
        description="The screen the person opened; what came before now is no longer new."
    )


class SinceSeen(BaseModel):
    model_config = ConfigDict(extra="forbid")

    until: datetime = Field(description="The `as_of` of the list the person opened.")


class SetAsideView(BaseModel):
    """A mail item in the Set aside folder: left with the person, never read by the assistant."""

    id: str = Field(description="The mail item's snapshot.")
    version: int
    section: Literal["personal", "sales", "notices"]
    title: str
    sender: str | None = None
    source: str = Field(description="The watched source's label.")
    received: str | None = Field(None, description="ISO 8601 date-time with its offset, as the service gave it.")
    reason: str = Field(description="Why it was set aside, in plain words.")
    link: str | None = Field(None, description="Where the message opens in the person's mail service, when it has one.")
    address: str = Field("", description="The sender's address, when the mail holds one.")
    domain: str | None = Field(
        None,
        description="The sender's domain, when a rule for the whole domain may be offered: empty when the mail has no "
        "address or the domain is a public mail domain.",
    )


class SetAsideFolder(BaseModel):
    items: list[SetAsideView]
    deleted: int = Field(0, description="Messages whose content the person had deleted from the app after confirming.")


class SetAsideMark(BaseModel):
    """What a message was set aside with: where, by which rule or by the person, why and when. Kept by Undo of a
    Bring it in so the message goes back as it was and not as a new set-aside by hand."""

    model_config = ConfigDict(extra="forbid")

    section: Literal["personal", "sales", "notices"]
    rule: str | None = None
    reason: str
    by: str | None = None
    at: str | None = None


class SetAsideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    restore: SetAsideMark | None = Field(
        None,
        description="The mark the message had before it was brought in: with it the message goes back exactly as it "
        "was, with its original group and reason.",
    )

    section: Literal["personal", "sales", "notices"] = Field(
        description="Where the message is set aside. The screens offer sales and notices; personal is accepted so Undo "
        "of Treat as work puts back a message an earlier version set aside as personal."
    )


class SetAsideDone(BaseModel):
    """A mail item set aside by hand, with its sender so the screen can offer a sorting rule."""

    was: SetAsideMark | None = Field(
        None, description="For a Bring it in: the mark the message left the folder with, for Undo."
    )
    id: str
    version: int
    section: Literal["personal", "sales", "notices"]
    address: str = Field("", description="The sender's address, when the mail holds one.")
    domain: str | None = Field(
        None,
        description="The sender's domain, when a rule for the whole domain may be offered: empty when the mail has no "
        "address or the domain is a public mail domain.",
    )


class HandledMessage(BaseModel):
    """A mail item whole, from the copy kept on this computer, for Show the message on Handled for you."""

    id: str = Field(description="The mail item's snapshot.")
    title: str
    sender: str | None = None
    received: str | None = Field(None, description="ISO 8601 date-time with its offset, as the service gave it.")
    text: str = Field(description="The message as kept: plain text from outside, never markup.")
    empty: bool = Field(
        False, description="True when the kept copy holds no words beyond its header lines, so the screen says so."
    )
    link: str | None = Field(
        None,
        description="The link the source gave for the message, unchanged, when it has one the app opens (an http or "
        "https address with a host); any other is left out.",
    )


class HandledRow(BaseModel):
    """One item on the Handled for you screen: mail set aside before the assistant read it, a change a rule closed, or
    mail read with nothing to do."""

    id: str = Field(
        description="The mail item's snapshot, which every choice on mail names; for a change a rule closed, its "
        "request."
    )
    version: int
    tab: Literal["set_aside", "closed", "read"] = Field(
        description="How it was handled: mail set aside, a change a rule closed, or mail read with nothing to do. Set "
        "aside and closed rows are both listed on the Set aside tab; this decides the choices the row offers."
    )
    item: ItemKind = Field(description="What kind of item it is (mail, a file, a page...); the screen words it.")
    rule: str | None = Field(None, description="For a change a rule closed: the rule's name.")
    change: Literal["new", "changed", "removed"] | None = Field(
        None, description="For a change a rule closed: whether the item was new, changed or removed."
    )
    kind: Literal["bills", "orders", "deliveries", "personal", "sales", "notices", "other"] = Field(
        description="What the mail is, for grouping and the search. The screen words it."
    )
    title: str
    sender: str | None = None
    sender_known: bool | None = Field(
        None, description="A person on file has the sender's address; the screen shows the address of anyone else."
    )
    source: str = Field(description="The watched source's label.")
    side: str | None = Field(
        None,
        description="The side (a top-level project) of the one source it came from serves; `unassigned` when that "
        "source serves none and there is more than one side, so it counts once as not assigned; empty when that source "
        "serves several (the side filter shows it under each of them, never another).",
    )
    received: str | None = Field(None, description="ISO 8601 date-time with its offset, as the service gave it.")
    reason: str | None = Field(
        None,
        description="Why it was set aside or closed, in plain words; empty for mail the assistant read.",
    )
    read_part: str | None = Field(
        None,
        description="For mail the assistant read only in part (longer than the largest input): the line that says how "
        "much was read and that the rest wasn't, from the wording sheet; empty when all of it was read.",
    )
    sent_to: str | None = Field(
        None,
        description="For mail the person sent, who it went to (empty when that can't be read): shown in place of its "
        "sender, who is them. None for everything else.",
    )
    sent_to_others: int | None = Field(None, description="How many more it went to than the one named.")
    link: str | None = Field(
        None,
        description="Where the message opens in the person's mail service, when it has one: the link the source gave "
        "for it, unchanged.",
    )
    preview: list[str] = Field(
        default_factory=list,
        description="The first lines of the message, from the copy kept on this computer (plain text, untrusted); "
        "empty when none is kept, the item is not mail, or it is a set-aside mail past the group's first rows.",
    )
    saved: str | None = Field(None, description="The saved source record of the message, whose page opens it.")
    address: str = Field("", description="The sender's address, when the mail holds one.")
    domain: str | None = Field(
        None,
        description="The sender's domain, when a rule for the whole domain may be offered: empty when the mail has no "
        "address or the domain is a public mail domain.",
    )
    sender_group: str = Field(
        "",
        description="The place the mail comes from, which groups it under one row of its kind: the sender's domain "
        "with its sending subdomains folded in, senders under one display name joined, and an address at a public "
        "mail service (`watch.public_mail_domains_extra` adds to the shipped list) kept on its own. Empty when none "
        "is known "
        "and for what is not mail.",
    )
    sender_name: str = Field(
        "",
        description="The name the mail gives for that place (the display name most of its mail carries), else the "
        "place itself; empty with `sender_group`.",
    )
    section: Literal["sales", "notices"] = Field(
        description="The section Always set aside mail like this files it in: its own for set-aside mail (the "
        "configured one, `watch.handled_rule_section`, for a message an earlier version set aside as personal), the "
        "configured one for mail the assistant read."
    )
    request: str | None = Field(None, description="For mail the assistant read: the request that read it.")
    older_version: bool = Field(
        False,
        description="A change a rule closed because the file is an older version of another copy: Not the same "
        "document is offered on it, and hands it in after all.",
    )


class HandledGroup(BaseModel):
    key: str = Field(
        description="By kind: `kind:` and the mail's kind, or `item:` and the kind of item for anything but mail. By "
        "reason: the reason (`kind:` and the mail's kind for mail read with nothing to do). By sender: the sender's "
        "address. Empty for none known. Unique within a list."
    )
    label: str | None = Field(
        None,
        description="By reason: the reason in words. By sender: the sender's name or address. Empty when the screen "
        "words it (a kind, or no known reason or sender).",
    )
    count: int = Field(description="Every row of the group, those not in `items` included.")
    items: list[HandledRow] = Field(
        description="Newest first: the group's first rows (`rows` of the request, one page of `ui.list_rows` when it "
        "names none), and every set-aside mail of it, which the screen lists by sender."
    )


class HandledCounts(BaseModel):
    set_aside: int = Field(
        description="Mail set aside and changes a rule closed, both before they were read, whatever the search."
    )
    read: int = Field(description="Mail read with nothing to do, whatever the search.")
    work: int = Field(
        0, description="Results of work taken care of (the first list), whatever the search, under the side choice."
    )


class HandledCountsToday(HandledCounts):
    """The counts of both lists with how many of their mail came in on the person's own day, for a line that counts."""

    today: int = Field(description="How many of the mail in either list came in on the person's own day.")


class HandledKindCount(BaseModel):
    item: ItemKind
    count: int = Field(description="Rows of this kind in the chosen list, whatever the search.")


class HandledView(BaseModel):
    """What the app handled for the person (design 7.20): the chosen list in groups, groups ordered by their newest
    row."""

    tab: Literal["set_aside", "read"]
    group: Literal["kind", "reason", "sender", "account"] = Field(description="How the groups were made.")
    query: str = Field(description="The search the rows match; empty for all.")
    item: ItemKind | None = Field(None, description="The kind of item the rows are narrowed to; empty for all.")
    kept_days: int = Field(description="How many days an item stays listed before it leaves the list.")
    counts: HandledCounts
    kinds: list[HandledKindCount] = Field(description="The kinds of item the chosen list holds, most first.")
    groups: list[HandledGroup] = Field(
        description="The first groups of the list (`groups` of the request, as many as a page has rows when it names "
        "none)."
    )
    more_groups: int = Field(0, description="How many groups after these the list holds.")


# ---- Handled: work taken care of (B5a, design 7.20) --------------------------------------------------------------


HandledStanding = Literal["done", "asks", "part_undone", "undone", "not_done"]
_STANDING = (
    "How it stands: done; asks (a step waits for the person's answer); part_undone or undone (they took some or all of "
    "it back); not_done (nothing in it could be recorded)."
)


class HandledWorkRow(BaseModel):
    """One thing the assistant did: its finished work on something that came in or that the person asked for."""

    id: str = Field(description="The request, which View result, View source and Ask to reconsider name.")
    changeset: str = Field(description="The change it made, for See in What changed.")
    title: str = Field(description="What the input was, in its own words.")
    sentence: str = Field(description="What was taken care of, in one sentence.")
    named: list[SaidRecordView] = Field(
        default_factory=list, description="The records the sentence names, for their links."
    )
    source: str = Field(description="The watched source's label; empty when the input came from no watched source.")
    source_id: str | None = None
    side: str | None = Field(
        None,
        description="The one side the source serves; `unassigned` when it serves none and there is more than one side; "
        "empty when it serves several.",
    )
    at: str = Field(description="When it was taken care of (ISO 8601 date-time with its offset).")
    steps: int = Field(description="How many steps it opens into, whatever became of each.")
    standing: HandledStanding = Field(description=_STANDING)
    came: Literal["in", "asked", "own"] = Field(
        description="in: it came in. asked: the person asked for it or handed it over. own: the app settled what was "
        "learned."
    )
    done_at: str = Field(description="When the work was done (ISO 8601 date-time with its offset).")


class HandledWorkDay(BaseModel):
    day: str = Field(description="The person's own day, yyyy-mm-dd.")
    count: int
    items: list[HandledWorkRow] = Field(description="Newest first.")


class HandledFiledRow(BaseModel):
    """An item that left the "which side" question: where it is now, and how it got there (`filed` by the assistant or a
    rule, `moved` by the person, `kept` where it was by the person), or that was filed with no question because of
    whose it is (`known`, with `by` and `word` as in `FiledView`)."""

    kind: Literal["note", "action", "question", "fact"]
    id: str
    version: int
    title: str
    how: Literal["filed", "moved", "kept", "known"]
    by: Literal["people", "sender", "thread"] | None = None
    word: str | None = None
    again: bool = Field(
        False,
        description="It rests on the person's own answer: That's wrong (POST /api/whose/wrong) takes that back and "
        "asks again.",
    )
    at: str
    where: str = Field(description="The name of the project or side it is under now.")
    side: str | None = Field(None, description="The side it is on now.")
    others: list[FiledMove] = Field(description="The sides it can be moved to.")


class HandledFiledView(BaseModel):
    items: list[HandledFiledRow]


class HandledUnreadRow(BaseModel):
    """An item of a source's first read that is not read yet."""

    id: str
    title: str
    source: str
    source_id: str | None = None
    side: str | None = None
    at: str
    reading: Literal["not_read"] = "not_read"


class HandledWorkView(BaseModel):
    """The list of work taken care of: results under the day they were taken care of, newest day first, and the items of
    a source's first read that are not read yet."""

    query: str = Field(description="The search the rows match; empty for all.")
    kept_days: int
    counts: HandledCounts
    days: list[HandledWorkDay]
    unread: list[HandledUnreadRow]


class HandledWorkItem(BaseModel):
    index: int
    title: str
    kind: str | None = Field(None, description="The kind of record it made.")
    record: str | None = Field(None, description="The record it made, which the person opens.")
    quote: str | None = Field(None, description="The exact words of the input it rests on.")
    status: Literal["applied", "held", "refused", "undone"]
    learned: bool = Field(False, description="Something the assistant learned: That's wrong takes it out of use.")
    version: int | None = Field(
        None, description="The version of what was learned, to send back with That's wrong or Use again."
    )
    ended: Literal["waiting", "yes", "no", "answered", "dropped", "taken_out", "not_used"] | None = Field(
        None,
        description="How it ended when it is not simply done: a held step waits, or the person said yes or no; a "
        "question waits, was answered or dropped; something learned was taken_out, or "
        "was never in use (not_used).",
    )
    answer: str | None = Field(None, description="The answer a question got.")


class HandledWorkDetail(BaseModel):
    """A result opened: what was done in one sentence, every step of it, and what View source opens. Each step in full,
    with its Undo, is the same `index` of the change (GET /api/changes/{id})."""

    id: str
    changeset: str
    title: str
    sentence: str
    at: str
    standing: HandledStanding = Field(description=_STANDING)
    came: Literal["in", "asked", "own"]
    items: list[HandledWorkItem]
    source: str | None = Field(None, description="The saved input the result cites, which View source opens read-only.")
    quote: str | None = Field(None, description="Its first exact quote, where View source opens the input.")
    reconsidering: str | None = Field(
        None, description="The rerun already asked for and not finished, if any: asking again queues nothing more."
    )
    can_reconsider: bool = Field(True, description="Whether there is work of the assistant's to do again.")


class HandledWorkNew(BaseModel):
    """What the home screen's way to what the assistant did says."""

    new: int = Field(description="How many things were done since the person last opened the list.")


class HandledReconsidered(BaseModel):
    """The receipt of Ask to reconsider: the rerun, the work it names and whether it was already there."""

    request: str = Field(description="The one rerun, to take back with Undo while it has not started.")
    title: str = Field(description="The work it names.")
    already: bool = Field(description="True when a rerun was already asked for, so nothing more was queued.")


class HandledDone(BaseModel):
    """What a choice on a mail did: the mail, its version now, and the request made for it, if one was."""

    was: SetAsideMark | None = Field(
        None, description="For a Bring it in: the mark the message left the folder with, for Undo."
    )
    id: str
    version: int
    section: Literal["personal", "sales", "notices"]
    request: str | None = Field(None, description="The request now waiting for the assistant, if the choice made one.")
    address: str = Field("", description="The sender's address, when the mail holds one.")
    domain: str | None = Field(
        None, description="The sender's domain, when a rule for the whole domain may be offered."
    )


class VersionFile(BaseModel):
    key: str = Field(description="The file's path inside the watched folder.")
    title: str = Field(description="The file's name.")


class VersionsView(BaseModel):
    """What the person can say about a file in a watched folder (design 6.2): which other files of its top folder it
    can be linked to as one document, and whether it can be split from the copies its name puts it with."""

    applicable: bool = Field(description="False when the saved copy isn't a file in a watched folder.")
    file: str = Field("", description="The file's name.")
    others: list[VersionFile] = Field(
        default_factory=list, description="The other files in its top folder, to pick from for Same document as."
    )
    can_split: bool = Field(False, description="It is grouped with other copies, so Not the same document applies.")
    family: list[VersionFile] = Field(default_factory=list, description="The other copies it is grouped with now.")


class VersionLinkIn(BaseModel):
    other: str = Field(description="The key of the file it is the same document as.")


class VersionApartIn(BaseModel):
    request: str | None = Field(
        None, description="The change a rule closed as an older version, to hand in after all (Handled for you)."
    )
    read_version: int | None = Field(None, ge=1, description="The version of that request as listed.")


class VersionChosen(BaseModel):
    """A choice about versions, as saved: the settings it changed (sent back to Undo it) and the change handed in
    after all, if there was one."""

    changes: list[SettingChangeView]
    request: str | None = None
    asked: str | None = Field(None, description="The question the choice answered.")
    signal: str | None = Field(None, description="The correction the choice recorded, taken back by its Undo.")


class DocumentAnswered(BaseModel):
    """The person's answer about who wrote a document, or several, as kept."""

    question: str = Field(description="The question it answers, to undo the answer with.")
    let_in: int = Field(description="How many held changes went in because the person wrote the documents.")


class DocumentAuthorView(BaseModel):
    """One answer of the person's about whose words documents hold, as Knowledge lists it: the files, or a name in
    files' own fields that is somebody else's."""

    id: str
    name: str = Field(description="The name the files give, cleaned for showing; empty for an answer about files.")
    files: list[str] = Field(description="The files the answer is about; empty for a name.")
    mine: bool = Field(description="Whether the person said they wrote them.")
    answered_at: str


class VersionAnswerIn(BaseModel):
    file: str = Field(description="The key of the copy that is the current one.")


class VersionUndoIn(BaseModel):
    changes: list[SettingChangeView]
    request: str | None = Field(None, description="A change handed in after all by the choice, to set aside again.")
    asked: str | None = Field(None, description="A question the choice answered, to open again.")
    signal: str | None = Field(None, description="The correction the choice recorded, to take back.")


class SortingRuleIn(BaseModel):
    """Always set aside mail from these senders and domains in a section, or never set it aside (work)."""

    model_config = ConfigDict(extra="forbid")

    fingerprint: str
    choice: Literal["sales", "notices", "never"]
    mail: str | None = Field(
        None, description="The set-aside message the choice was made on, so the choice is kept as a correction."
    )
    senders: list[str] = Field(default_factory=list)
    domains: list[str] = Field(default_factory=list)


class FolderRenameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fingerprint: str = Field(
        "", description="The settings fingerprint the screen read, for the backup folder's rename."
    )


class FolderRenamed(BaseModel):
    state: str = Field(description="Which folder: backups or workspace.")
    renamed: int = Field(
        description="How many folders were renamed now; the workspace folder is renamed at the next start."
    )
    saved: SettingsSaved | None = Field(
        None, description="The backup targets that followed the rename, with Undo; none when none pointed there."
    )


class FingerprintIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fingerprint: str


class RemoveIn(FingerprintIn):
    delete_sign_in: bool = Field(
        False,
        description="The person said yes to deleting the saved sign-in this removal deletes at once.",
    )


class SignInAccount(BaseModel):
    """One account signed in to a sign-in."""

    key: str = Field(description="Its short key, for DELETE /api/sign-ins/{name}?account={key}.")
    address: str | None = Field(None, description="The account's address, when the add-on can name it.")
    status: Literal["signed_in", "expired"] = Field(
        description="Expired: it can't be renewed, so the person signs in again."
    )
    missing: list[str] = Field(
        default_factory=list, description="Scopes asked for that the person didn't allow for this account."
    )
    acting: bool = Field(
        False, description="The person switched acting on for this account (the `watch.acting` setting)."
    )
    acting_id: str | None = Field(None, description="The account's id as `watch.acting` and an act name it.")
    acting_missing: list[str] = Field(
        default_factory=list,
        description="With acting on: the acting scopes the service didn't grant, so the person signs in again with "
        "acting to give them.",
    )


class SignInView(BaseModel):
    name: str
    can_act: bool = Field(False, description="The add-on declares acting scopes, so an account can be let act.")
    label: str = Field(description="What to call the service's sign-in on screen.")
    status: Literal["signed_in", "expired", "signed_out"]
    ready: bool = Field(description="The add-on's app registration (its client id) is set, so signing in can start.")
    callback: str = Field(description="The address the service's app registration must allow to send people back to.")
    allows: list[ScreenText] = Field(
        default_factory=list, description="What the person is asked to allow, in plain words."
    )
    account: str | None = Field(None, description="The first signed-in account, when the add-on can name it.")
    accounts: list[SignInAccount] = Field(
        default_factory=list,
        description="Every account signed in (or needing to sign in again), the first signed in first. Signing out "
        "one is DELETE /api/sign-ins/{name}?account={key}; adding another is starting the sign-in again.",
    )
    several: bool = Field(
        False,
        description="The add-on names its accounts, so the person can sign in to several at once; otherwise a new "
        "sign-in replaces the old one.",
    )
    missing: list[str] = Field(
        default_factory=list, description="Scopes asked for that the person didn't allow, while signed in."
    )
    app: Literal["workspace", "pasted", "add-on", "none"] = Field(
        "none",
        description="Where its app registration comes from: the workspace's settings, values pasted here, the "
        "add-on's own, or nowhere yet.",
    )
    app_note: ScreenText | None = Field(
        None, description="What using the add-on's own registration means, while in use."
    )
    can_paste: bool = Field(False, description="The person can paste their own registration here (on this computer).")
    needs_secret: bool = Field(False, description="The service issues a client secret along with the client id.")
    set_aside: bool = Field(False, description="A pasted registration was set aside and can be brought back.")
    default_unusable: bool = Field(
        False,
        description="The add-on has its own registration, but it doesn't allow this app's address (served under "
        "another path, or hosted), so the person's own is needed.",
    )
    own_app_steps: list[SignInStep] = Field(
        default_factory=list, description="How to make one's own registration with the service."
    )
    not_reading: list[ScreenText] = Field(
        default_factory=list,
        description="While signed in: what the add-on reads by default (the inbox, the calendar) that nothing reads "
        "yet; POST /api/sign-ins/{name}/sources starts them.",
    )


class SignInStep(BaseModel):
    text: str
    link: str | None = Field(None, description="The service's page for this step (https).")


class SignInApp(BaseModel):
    """A person's own app registration for a sign-in, pasted on the Sign-ins row."""

    model_config = ConfigDict(extra="forbid")

    client_id: str = Field(min_length=1, max_length=500)
    client_secret: str | None = Field(None, max_length=500)


class SignInStarted(BaseModel):
    url: str = Field(description="The service's sign-in page, to open in the person's browser.")
    ticket: str | None = Field(
        None,
        description="For a sign-in opened in the person's own browser from the app's window: what to ask for its "
        "outcome with (GET /api/sign-ins/outcome/{ticket}).",
    )


class SignInStopActing(BaseModel):
    """POST /api/sign-ins/{name}/stop-acting: acting was turned off for an account, so the wider access is dropped."""

    revoke: Literal["withdrawn", "failed", "unsupported", "reading_only"] = Field(
        description="`withdrawn`: the service accepted the request to drop the access. `failed`: it was asked and "
        "didn't accept (it is down, or refused), so it may still hold the wider access until the person removes it in "
        "the service's own settings. `unsupported`: the service has no way to be asked, so it keeps the wider access "
        "until the person removes it in the service's own settings. `reading_only`: the account never had the wider "
        "access, so nothing was changed."
    )
    url: str | None = Field(
        None,
        description="The service's sign-in page, asking for the reading access only; none for `reading_only`. Until "
        "the person finishes it, the account's sources wait and Today says to sign in again.",
    )
    ticket: str | None = Field(
        None, description="As `SignInStarted.ticket`, for a sign-in opened in the person's own browser."
    )


class SignInOutcome(BaseModel):
    """How a sign-in opened in the person's own browser went."""

    outcome: Literal["waiting", "done", "failed", "refused", "expired", "different"] = Field(
        description="`waiting` until the service sends the browser back; `expired` for a ticket no longer known."
    )
    name: str | None = Field(None, description="The sign-in's name.")
    error: str = Field("", description="For `refused`: the service's standard error code.")
    detail: str = Field("", description="For `refused`: the service's reason, shown as text.")
    address: str | None = Field(None, description="For `different`: the address the sign-in came back as.")
    expected: str | None = Field(None, description="For `different`: the address it was meant for.")
    again: str | None = Field(
        None, description="For an account already signed in: its address; its tokens were replaced."
    )
    acting: Literal["on", "off", "as_before"] | None = Field(
        None,
        description="For a sign-in started to switch acting on: `on`, `off` when the access wasn't given, or "
        "`as_before` for an account that was already signed in, which keeps the choice it had.",
    )
    lacks: list[str] = Field(
        default_factory=list, description="For `done`: the scopes asked for that the person didn't allow."
    )


class PackAdds(BaseModel):
    item_types: list[str] = Field(description="The kinds of items it adds, in words.")
    screens: int
    today: int = Field(description="How many kinds of lines it puts on Today.")
    ai_work: int = Field(description="How many kinds of AI work it adds.")
    actions: int
    setup_steps: int
    sources: int = Field(description="Places it can keep reading.")


class PackReaches(BaseModel):
    sign_ins: list[str] = Field(
        description="Services it signs in to as you, each by the label its add-on gives the sign-in; an entry is empty "
        "where the add-on isn't running, so its label can't be read."
    )
    hosts: list[str] = Field(description="Internet hosts it may reach.")
    programs: list[str] = Field(description="Programs it runs on this computer.")
    keys: int = Field(description="How many keys or passwords you provide it.")


class PackSummary(BaseModel):
    adds: PackAdds
    reaches: PackReaches
    keeps: Literal["open", "internal", "restricted"] = Field(description="The most private material it holds.")
    reads: list[Literal["mail", "calendar"]] = Field(
        default_factory=list, description="Whether the places it can keep reading are mail, a calendar, or both."
    )
    core_reads: list[Literal["coverage", "reading"]] = Field(
        default_factory=list,
        description="The app's own state it reads beyond the records it keeps: what the day's briefing rests on "
        "(coverage) and how each source's reading stands (reading).",
    )
    acts: int | None = Field(
        None,
        description="How many ways it can carry out an approved act (send a message, write an event, put a file in a "
        "folder); each only after the person's yes on that act, and only once acting is "
        "turned on. Empty when it has none.",
    )


class PackCost(BaseModel):
    label: str
    tokens: int = Field(description="The job's typical size, input and answer together.")
    usd: float | None = Field(description="Its price on this workspace's accounts, when the prices are known.")
    account: bool = Field(description="False when no AI account is set up for this kind of work.")


class PackPrice(BaseModel):
    model: Literal["free", "one_time", "subscription", "see_publisher"]
    amount: float | None
    currency: str
    period: Literal["month", "year"] | None
    note: str


class PackLibrary(BaseModel):
    """A library a pack's release lists, as a name and a version."""

    name: str
    version: str


class PackView(BaseModel):
    id: str
    name: str
    summary: str
    publisher: str
    maintainers: bool = Field(description="Made by the app's maintainers rather than a third party.")
    updated: str
    version: str
    price: PackPrice
    homepage: str | None
    homepage_domain: str | None = Field(description="The homepage's real domain, to show beside the link.")
    install: str = Field(description="How to install it, as the feed says (a command or a short instruction).")
    compatible: bool | None = Field(description="Works with this version of the app; None when the feed doesn't say.")
    installed_version: str | None
    update_ready: bool | None = Field(
        None, description="The catalog lists a newer version than the one on this computer, for this app's version."
    )
    waiting_version: str | None = Field(
        None,
        description="The version already on this computer that runs after the next restart, when another runs now.",
    )
    enabled: bool
    what: PackSummary
    costs: list[PackCost]
    feed: str = Field(description="The domain of the feed that lists it.")
    unsigned: bool | None = Field(
        None,
        description="Its feed is the person's own and carries no signature, so nothing vouches for what installs.",
    )
    installable: bool | None = Field(
        None, description="True when the app can install it from here (POST /api/packs/{id}/install)."
    )
    libraries: list[PackLibrary] = Field(
        default_factory=list,
        description="The libraries an install would add besides the add-on itself (the ones its release lists that fit "
        "this computer and aren't in place already), which the screen says before it installs.",
    )
    library_problem: ScreenText | None = Field(
        None,
        description="Why the app can't install it on this computer when a library it needs has no build for it.",
    )
    removable: bool = Field(False, description="The app installed it from this screen, so it can take it away again.")
    release_host: str | None = Field(
        None,
        description="The host its release file is read from, which a read token for it is sent to; empty when it has "
        "no release.",
    )
    file: str | None = Field(
        None,
        description="The checksum of its release file: entries with the same one come in one file, so the screen shows "
        "them as one row. Empty when it has no release.",
    )
    signed_in: bool | None = Field(
        None,
        description="Whether it is signed in, for an add-on that is running and signs in; empty when it doesn't or "
        "isn't running.",
    )


class InstalledPackView(BaseModel):
    name: str
    version: str | None
    description: str
    enabled: bool
    state: str
    reason: ScreenText | None
    what: PackSummary
    removable: bool = Field(
        False, description="The app installed it from the Add-ons screen, so it can take it away again."
    )
    file: str | None = Field(
        None,
        description="The checksum of the release file its catalog entry names, when a catalog lists it: add-ons with "
        "the same one come in one file, so the screen shows them as one row.",
    )
    signed_in: bool | None = Field(
        None,
        description="Whether it is signed in, for an add-on that is running and signs in; empty when it doesn't or "
        "isn't running.",
    )


class PackFeedView(BaseModel):
    domain: str
    error: ScreenText | None
    notes: list[ScreenText]
    read_at: str | None
    address: str | None = Field(None, description="The catalog's address, as the person gave it.")
    removable: bool | None = Field(
        None, description="The person added it (workspace.plugins.catalog.feeds), so it can be taken off again."
    )
    own: bool = Field(
        False,
        description="It is the app's own catalog (the one this build came with): the screen names it for the app, "
        "never by its address.",
    )
    signed: bool | None = Field(None, description="Its signature verified against a key the app trusts.")
    unsigned: bool | None = Field(
        None,
        description="The person marked it as their own and it carries no signature: anyone who can change the feed can "
        "change what installs, and the screen says so beside each of its add-ons.",
    )


class CatalogAddress(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address: str = Field(description="A catalog's address: https://, then where its list is kept.")
    fingerprint: str
    own: bool | None = Field(
        None,
        description="The catalog is the person's own and unsigned: it is used without a signature, with a warning "
        "beside each of its add-ons.",
    )


class PackTokenIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str | None = Field(
        None,
        description="A read token typed on the screen, for the host the add-on's release file is read from. A local "
        "app keeps it in its private folder and writes only where it is kept; a hosted app refuses it. Never stored "
        "in the settings or sent back.",
    )
    reference: str | None = Field(None, description="Where the token is kept instead: env:NAME or file:/path.")
    fingerprint: str


class AddonSecretView(BaseModel):
    """One secret an add-on says it needs, and where it is read from now, never its value."""

    secret: str = Field(description="The secret's name, as the add-on's manifest declares it.")
    where: Literal["none", "kept", "env", "file", "other"] = Field(
        description="none: not set; kept: typed on this screen and kept by the app on this computer; env: read from a "
        "named environment variable; file: read from a file of the person's own; other: another way of keeping it."
    )
    name: str | None = Field(None, description="The variable's name, or the file's path; empty otherwise.")


class AddonSecretsView(BaseModel):
    """The secrets one running add-on declares (`requires.secrets`)."""

    plugin: str
    secrets: list[AddonSecretView]


class AddonSecretIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str | None = Field(
        None,
        description="The secret typed on the screen. A local app keeps it in its private folder and writes only where "
        "it is kept into the settings; a hosted app refuses it. Never stored in the settings or sent back.",
    )
    reference: str | None = Field(None, description="Where the secret is kept instead: env:NAME or file:/path.")
    fingerprint: str


class NotifyWebhookView(BaseModel):
    """Where the person's own address for notices is read from, never the address."""

    where: Literal["none", "kept", "env", "file", "other"] = Field(
        description="none: no address yet; kept: typed on this screen and kept by the app on this computer; env: read "
        "from a named environment variable; file: read from a file of the person's own; other: another way of "
        "keeping it."
    )
    name: str | None = Field(None, description="The variable's name, or the file's path; empty otherwise.")


class NoticeAppView(BaseModel):
    """An app a notice can go to, for the pick list: its name and where to find its address."""

    id: str
    name: str
    where: str = Field(description="One line on where to find the address in that app.")


class NotificationsView(BaseModel):
    """What the notices (design 7.19) are set to, and what each way of getting them can do now."""

    enabled: bool = Field(description="Notices are on. They are off until the person turns them on.")
    browser: bool = Field(description="The browser target is on (it also needs the browser's own permission).")
    webhook: NotifyWebhookView
    app: str = Field(
        description="The id of the app notices go to: the one picked, else the one the older format means."
    )
    apps: list[NoticeAppView] = Field(description='The apps to pick from, by name; "Something else" is last.')
    quiet_now: bool = Field(description="The person's clock is inside quiet hours: nothing is sent until they end.")
    mail_ready: bool = Field(
        description="Mail to the person themselves can be used. False until the app can send mail: the screen says "
        "that mail comes with mail sending."
    )
    problem: str | None = Field(
        None,
        description="Why the last note to the address didn't arrive, in plain words; left out once one has arrived.",
    )


class NoticeMailAccountView(BaseModel):
    """An account that can send a notice by mail: acting is on for it and its channel can send a message."""

    id: str
    label: str


class NoticeMailYesView(BaseModel):
    """The person's standing yes for notices by mail as it stands. `stale` holds why it stopped approving, if it has
    (template, acting, address, person, channel)."""

    id: str
    account: str
    account_label: str | None = None
    address: str
    given_at: datetime
    template_version: str
    stale: list[str] = Field(default_factory=list)


class NoticeMailTextView(BaseModel):
    subject: str
    body: str


class NoticeMailView(BaseModel):
    """GET /api/notifications/mail: the card for mail to yourself (design 7.19). The choice is a pick list of accounts
    that can send mail with acting on, and a pick list of the person's own addresses; the standing yes records both.
    `example` is the exact notice as it would go (a count; the titles form when titles are allowed), `test` the test."""

    accounts: list[NoticeMailAccountView]
    addresses: list[str] = Field(description="The person's own email addresses, from their record; never typed.")
    standing: NoticeMailYesView | None = None
    template_version: str
    titles_level: Literal["none", "open", "internal"]
    count: NoticeMailTextView
    titles: NoticeMailTextView | None = Field(None, description="The titles form, shown when titles are allowed.")
    test: NoticeMailTextView


class NoticeMailYesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account: str = Field(description="An account from GET /api/notifications/mail.")
    address: str = Field(description="One of the person's own addresses from GET /api/notifications/mail.")
    template_version: str = Field(description="The template_version of the notice the person was shown.")


class NoticeMailTestResult(BaseModel):
    ok: bool
    problem: str | None = Field(None, description="Why the test was not sent, in plain words.")
    act: str | None = Field(None, description="The act that carried it, when one was made.")


class NotifyWaiting(BaseModel):
    """What the open screen shows a browser notice for."""

    browser: bool = Field(
        description="Show browser notices now: they are on, the browser target is on, and it is not quiet."
    )
    keys: list[str] = Field(description="One key for each item in Today's Decide group; a key not seen before is news.")
    message: str = Field(description="The notice for these items: a count and the action, never what they are about.")


class NotifyWebhookIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str | None = Field(
        None,
        description="The address typed on the screen. A local app keeps it in its private folder and writes only where "
        "it is kept; a hosted app refuses it. Never stored in the settings or sent back.",
    )
    reference: str | None = Field(None, description="Where the address is kept instead: env:NAME or file:/path.")
    fingerprint: str


class NotifyAppIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    app: str = Field(description="The id of an app from GET /api/notifications.")
    fingerprint: str


class NotifyTestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: Literal["browser", "webhook"] = Field(description="Which way of getting notices to try.")


class NotifyTestResult(BaseModel):
    ok: bool = Field(description="The note was sent (webhook) or is ready to show (browser).")
    message: str = Field(description="The test note's words; the browser shows them itself.")
    problem: str | None = Field(None, description="Why it was not sent, in plain words.")


class BackupKeyView(BaseModel):
    """Where the key that encrypts the backups is read from, never the key."""

    where: Literal["none", "kept", "env", "file", "other"] = Field(
        description="none: backups aren't encrypted; kept: typed or made on this screen and kept by the app on this "
        "computer; env: read from a named environment variable; file: read from a file of the person's own; other: "
        "another way of keeping it."
    )
    name: str | None = Field(None, description="The variable's name, or the file's path; empty otherwise.")


class BackupKeyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str | None = Field(
        None,
        description="The key typed on the screen. A local app keeps it in its private folder and writes only where it "
        "is kept; a hosted app refuses it. Never stored in the settings or sent back.",
    )
    reference: str | None = Field(None, description="Where the key is kept instead: env:NAME or file:/path.")
    make: bool | None = Field(
        None,
        description="Make a strong key, keep it as a typed one is kept, and show it once in this answer (`made`). A "
        "hosted app refuses.",
    )
    fingerprint: str


class BackupKeySaved(SettingsSaved):
    made: str | None = Field(
        None,
        description="The key that was just made, for the person to copy. It is in this one answer and nowhere else: "
        "never in a later answer, the settings, the ledger or a log.",
    )


class PacksView(BaseModel):
    enabled: bool = Field(description="The catalog is on in this workspace.")
    feeds: list[PackFeedView]
    available: list[PackView]
    installed: list[InstalledPackView]


class MeView(BaseModel):
    """The person the app is for: their own person record, the one place their name is kept."""

    person: str | None
    full_name: str


class MeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    full_name: str = Field(min_length=1, max_length=200)
    workspace_name: str | None = Field(
        None,
        max_length=200,
        description="What to name the workspace after the person's name is saved, used only while the workspace still "
        "has its default name; a name the person chose is left alone.",
    )


class BusinessIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200, description="What the person's business or job is called.")
    kind: Literal["job", "business"] | None = Field(
        None,
        description="What the side is: a job (the person works for someone) or a business of their own; empty means "
        "a business.",
    )
    summary: str | None = Field(
        None,
        max_length=2000,
        description="What the business or job is, in a sentence or two: kept as the side's description. It is never "
        "made into a project; the side's projects are named apart.",
    )


class BusinessView(BaseModel):
    """The side added by saying what it is called: its project, what it is, whether this call made it (a name a side
    already has is that side, made by no call), and the changeset Undo takes (none when nothing changed)."""

    project: str
    name: str
    kind: Literal["job", "business"] = "business"
    created: bool
    changeset: str | None


class SideView(BaseModel):
    """One side of the person's work beside their own life: the id of its top project, what it is and its name."""

    project: str
    version: int | None = Field(
        None,
        description="The version of the side's record as read; sent back with a change to its details.",
    )
    kind: Literal["job", "business"]
    name: str
    hours: Literal["working", "any"] | None = Field(
        None,
        description="The hours the side keeps for what the assistant adds to Today on its own: working hours, or any "
        "time outside quiet hours.",
    )
    summary: str | None = Field(None, description="The side's description, when it has one.")
    organization: str | None = Field(None, description="The id of the organization the side is, when it has one.")
    removable: bool = Field(
        False,
        description="Setup is not finished and nothing is filed under the side or its projects, so setup can take it "
        "back out.",
    )
    filed: int = Field(
        0,
        description="How many people, items and other records are filed under the side or the projects inside it, so "
        "the screen never says there is nothing under it while something is.",
    )
    drop_notes: DropNotesView | None = Field(
        None,
        description="When the side is removed with everything under it: who gets a note about a to-do they were told "
        "about, and who has no address on file. None when nobody was told about any of them.",
    )


class SideHoursIn(BaseModel):
    """The hours a side keeps for what the assistant adds to Today on its own."""

    model_config = ConfigDict(extra="forbid")
    hours: Literal["working", "any"] = Field(
        description="Working hours (outside quiet hours), or any time outside quiet hours."
    )


class SideRestoreIn(BaseModel):
    """What Undo of a removed side needs: what it was and where it stood among the sides."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["job", "business"] = Field(description="What the side was: a job or a business.")
    position: int = Field(ge=0, description="Its place in the sides' list, from 0; the end when there are fewer.")
    hours: Literal["working", "any"] | None = Field(
        None, description="The hours the side kept for what the assistant adds to Today; none when it had none set."
    )


class BusinessState(BaseModel):
    """The sides of the person's work, for the side filter on Today and Follow-ups: `business` is false until a side
    beside the personal one is set (or once its project is undone), `name` is the first such side's project name,
    rendered, `sides` lists them in order and `personal` is the personal project's id."""

    business: bool
    name: str | None = None
    personal: str | None = Field(None, description="The id of the personal project, when there is one.")
    personal_name: str | None = Field(None, description="The personal project's name, rendered, when there is one.")
    personal_hours: Literal["working", "any"] | None = Field(
        None, description="The hours Personal keeps for what the assistant adds to Today on its own."
    )
    sides: list[SideView] = Field(default_factory=list, description="The sides beside the personal one, in order.")
    unassigned: bool = Field(
        False,
        description="Whether a connection that is on serves no side, so what comes from it counts once as not "
        "assigned and the side filter offers that choice. Always false while there is no side beside Personal.",
    )
    chosen: Literal["me", "work"] | None = Field(
        None,
        description="What the person said about their work at setup: Just me (`me`) or Me and my work (`work`); "
        "`work` whenever a work side exists; none while the question is unanswered.",
    )


class WorkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    choice: Literal["me", "work"] = Field(description="Just me, or Me and my work.")
    name: str | None = Field(
        None,
        max_length=200,
        description="What the work is called (an employer or a business); needed for `work`, ignored for `me`.",
    )
    kind: Literal["job", "business"] | None = Field(
        None, description="With `work`: whether it is a job or a business of their own; empty means a business."
    )
    summary: str | None = Field(
        None,
        max_length=2000,
        description="With `work`: what the work is, kept as the side's description and never made into a project.",
    )


# ---- data-file forms -------------------------------------------------------------------------------------------------


class DataFormView(BaseModel):
    """A kind of data file an add-on lets the person edit through a form."""

    name: str
    plugin: str
    label: str
    description: str = ""
    pattern: str = Field("*.yaml", description="Which files are of this kind, relative to its folder.")
    single: bool = Field(False, description="The kind is one file, named by the pattern; no other can be made.")
    has_preview: bool = Field(False, description="The add-on shows a preview beside the form (a picture or a page).")


class DataFile(BaseModel):
    """One file of a kind, across the data layers."""

    file: str
    layers: list[Literal["shipped", "workspace", "project"]] = Field(description="The layers that hold a copy.")
    layer: Literal["shipped", "workspace", "project"] | None = Field(
        description="The copy in effect; none for a single-file kind not made yet."
    )
    problem: ScreenText | None = Field(None, description="Why the copy in effect doesn't fit the form, if it doesn't.")


class DataFileView(BaseModel):
    """One file as a form: the schema's fields with the values in effect."""

    file: str
    layer: Literal["shipped", "workspace", "project"] | None = Field(
        description="The copy in effect; None for a new file, shown with the defaults."
    )
    layers: list[Literal["shipped", "workspace", "project"]]
    problem: ScreenText | None = None
    items: list[SettingItem]


class DataFormPreview(BaseModel):
    """A form's preview, as run for the person now. `state` says how it went: `ok` (a picture, text or document is
    given), `failed` (the add-on's preview raised or gave something it may not) or `timeout` (it ran past
    `workspace.plugins.preview_seconds`). The reason is the add-on's own, in `message` (plain text, never a screen
    phrase). A preview never holds up or undoes a save."""

    state: Literal["ok", "failed", "timeout"]
    message: str = ""
    preview: ActionPreviewItem | None = Field(None, description="The picture or text, when the state is ok.")
    document: list[DocumentBlock] | None = Field(
        None, description="For a short document (text/markdown): its blocks, drawn as elements and never as markup."
    )


class DataFileChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file: str = Field(description="The file's name, like classic.yaml (or folder/item.yaml for such a kind).")
    layer: Literal["workspace", "project"] = Field(description="Which copy to write or remove; never the shipped one.")
    project: str | None = Field(None, description="The project, for its layer.")
    changes: dict[str, Any] = Field(default_factory=dict, description="New values by field (dotted for groups).")
    start_from: str | None = Field(None, description="For a new file: another file of the kind to start from.")


class DataFileRestore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file: str
    layer: Literal["workspace", "project"]
    project: str | None = None
    before: str | None = Field(description="The copy's text from before, or None to remove it.")


class DataFileSaved(BaseModel):
    before: str | None = Field(description="The layer's copy before this change, for Undo; None when there was none.")


# ---- adding watched sources ------------------------------------------------------------------------------------------


class MailServiceView(BaseModel):
    """A mail service offered by name for connecting a mailbox with an app password: what to show, and the steps."""

    id: str
    name: str
    user_hint: str = Field(description="One line on what to type as the user name.")
    app_password_steps: list[str] = Field(description="Plain lines, in order, on making an app password.")
    app_password_page: str = Field(description="The service's own page for making one; empty when it has none.")
    calendar_steps: list[str] = Field(
        description="Plain lines on finding the private address of the service's calendar; empty when it has none."
    )


class WatchKindView(BaseModel):
    """A kind of source the assistant can keep reading, with the form its settings take."""

    name: str
    label: str
    plugin: str | None = Field(None, description="The add-on it comes from; None for the app's own.")
    accounts: list[str] | None = Field(
        None,
        description="For a kind from an add-on that signs in as you: the addresses of the accounts signed in, to pick "
        "from (a source says which it reads); None for a kind with no account to choose.",
    )
    first_run: Literal["intake", "baseline", "recent", "all"] = Field(
        "intake",
        description="What the first read of a source of this kind added here does: intake takes it in quietly (one "
        "summary and one list to look over), baseline only notes what is there, recent also hands in the last day's, "
        "all hands everything in.",
    )
    reads: list[str] = Field(
        default_factory=list,
        description='What the kind reads, for the words a form uses: "mail" or "calendar"; empty for any other kind.',
    )
    default_stance: Literal["follow", "understand"] | None = Field(
        None,
        description="What a source of this kind added now starts as: understand (Another group's, with the question "
        "'Whose work is on it?') for a page, feed or tracker; follow (Mine to track) for mail, a calendar, a capture "
        "mailbox or a folder.",
    )
    items: list[SettingItem]


class WatchSourceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connector: str = Field(description="The kind of source, from GET /api/watch/kinds.")
    label: str = ""
    every_minutes: int | None = Field(
        None, ge=5, description="Left out, it follows the mail or calendar interval in Settings."
    )
    project: str | None = None
    stance: Literal["follow", "understand"] | None = Field(
        None,
        description="Whose work the source holds: follow (Mine to track) or understand (Only to understand: another "
        "group's, read and kept as facts, nothing chased from it). Left out, a page, feed or tracker starts as "
        "understand and mail, a calendar, a capture mailbox or a folder as follow (see WatchKindView.default_stance).",
    )
    holds: Literal["meetings", "absence"] | None = Field(
        None,
        description="For a calendar: meetings (Meetings) or absence (Who is away: vacations and days off, read into "
        "the days the people they name are away, never meetings). Refused for a source that isn't a calendar.",
    )
    author: str | None = Field(None, description="A person's or team's id, from GET /api/watch/authors.")
    account: str | None = Field(
        None,
        description="For a kind with accounts (GET /api/watch/kinds): the address of the signed-in account it reads. "
        "Required when several are signed in; the only one is used when it is left out.",
    )
    color: CalendarColor | None = Field(None, description="For a calendar: the color of its mark on the schedule.")
    capture: bool | None = Field(
        None, description="For a mail source: whether everything it reads is the person's own capture."
    )
    capture_address: str | None = Field(
        None, description="For a mail source: an address mail to which from the person's own address is their capture."
    )
    service: str | None = Field(
        None,
        description="For a mailbox: a mail service from GET /api/watch/mail-services. Its server, port and sent folder "
        "are filled in, so only the address and the app password are given; the sign-in is tried before anything is "
        "saved, and a refusal is said in words that name the service's steps. Not given together with a host or port.",
    )
    settings: dict[str, Any] = Field(default_factory=dict, description="Its settings, by field (nested as objects).")
    secrets: dict[str, str] = Field(
        default_factory=dict,
        description="Passwords, keys and private addresses typed on the screen, by the setting's dotted name. A "
        "local app keeps each in its private folder and writes only where it is kept into the settings; a hosted app "
        "refuses them. Never stored in the settings, the ledger or any answer.",
    )
    fingerprint: str


class WatchSourceChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str | None = None
    every_minutes: int | None = Field(None, ge=5)
    enabled: bool | None = None
    stance: Literal["follow", "understand"] | None = Field(
        None,
        description="Whose work the source holds: follow (Mine to track) or understand (Only to understand: another "
        "group's, read and kept as facts, nothing chased from it). Left out, a page, feed or tracker starts as "
        "understand and mail, a calendar, a capture mailbox or a folder as follow (see WatchKindView.default_stance).",
    )
    holds: Literal["meetings", "absence"] | None = Field(
        None,
        description="For a calendar: meetings (Meetings) or absence (Who is away: vacations and days off, read into "
        "the days the people they name are away, never meetings). Refused for a source that isn't a calendar.",
    )
    author: str | None = Field(
        None, description="A person's or team's id, from GET /api/watch/authors; empty, when sent, clears it."
    )
    account: str | None = Field(
        None,
        description="The address of the signed-in account it reads (GET /api/watch/kinds); empty, when sent, goes "
        "back to the only account, and is refused while several are signed in.",
    )
    color: CalendarColor | None = Field(
        None, description="For a calendar: the color of its mark on the schedule; null, when sent, clears it."
    )
    sides: list[str] | None = Field(
        None,
        description="The sides (top projects, from GET /api/business) the source serves; sent, it replaces the list, "
        "and an empty list says none is named. A side that isn't one is refused.",
    )
    capture: bool | None = Field(
        None,
        description="For a mail source: whether everything it reads is the person's own capture (mail in a folder or "
        "label they move mail to); sent, it is set or cleared.",
    )
    capture_address: str | None = Field(
        None,
        description="For a mail source: an address mail to which from the person's own address is their capture, such "
        "as name+capture@example.com; empty, when sent, clears it.",
    )
    data_level: Literal["open", "internal", "restricted"] | None = Field(
        None,
        description="How sensitive what the source holds is, as the person sets it; null, when sent, goes back to "
        "following the sides it serves (else its kind of source, else the default).",
    )
    settings: dict[str, Any] | None = None
    secrets: dict[str, str] = Field(
        default_factory=dict,
        description="Secret settings typed on the screen, by dotted name; see the same field when adding a source. "
        "A field not named keeps what it holds.",
    )
    fingerprint: str


class PackStarted(BaseModel):
    """What starting an add-on again did."""

    name: str
    running: bool = Field(description="It runs again now.")
    needs_restart: bool = Field(
        description="It was turned off as the app started (its files or what it declares), so only a restart retries "
        "it; False when it runs again now or the app is already replacing itself in place (`applying`)."
    )
    applying: bool | None = Field(
        None,
        description="The app is replacing itself in place, between requests, to start it again: nothing for the "
        "person to choose.",
    )
    reason: ScreenText | None = Field(None, description="Why it is still off, when it is.")


class PackInstalled(BaseModel):
    name: str = Field(description="The installed package's name.")
    version: str
    needs_restart: bool = Field(
        description="It is used after a restart the person chooses; turning it on is separate. False when the app is "
        "already swapping itself in place (`applying`)."
    )
    applying: bool | None = Field(
        None,
        description="The app is replacing itself in place, between requests, to use this add-on change: nothing for "
        "the person to choose. Only when this copy can do so.",
    )
    file_kept: bool = Field(
        False,
        description="Only this add-on was removed: other installed add-ons come in the same file, so the file stays.",
    )
    still_used_by: list[str] = Field(
        default_factory=list,
        description="The add-ons that still use the file when it was kept, by the name they run under.",
    )
    libraries: list[PackLibrary] = Field(
        default_factory=list, description="The libraries the install added or shared (none after a removal)."
    )


class KnowledgeUse(BaseModel):
    """How much the runs used a piece of knowledge, from their knowledge logs (design 6.22): `given` runs listed it,
    `used` runs applied it, and `last_used` is when the latest of those began. All zero for one no run was given."""

    used: int = Field(0, description="How many runs applied it.")
    given: int = Field(0, description="How many runs were given it.")
    last_used: datetime | None = Field(None, description="When the latest run that applied it began.")


class KnowledgeView(KnowledgeUse):
    """One piece of what the assistant learned: a lesson, glossary entry, routing entry or style note. `learned_from`
    says whose words it is (person, input, assistant, pack, seed or import); `origin` is the link to where it came from,
    decided on the server like an action's. The fields after `applies_to` are those of its kind and are empty for
    the others."""

    id: str
    kind: Literal["lesson", "glossary_entry", "routing_entry", "style_note"]
    version: int
    text: str = Field(description="The entry in plain words.")
    status: Literal["proposed", "active", "discarded", "expired", "retired"]
    learned_from: Literal["person", "input", "assistant", "pack", "seed", "import"]
    pack: str | None = None
    trust: Literal["trusted", "untrusted"]
    words: WhoseWords | None = Field(None, description="For one learned from an input: whose words that input holds.")
    learned_at: datetime
    kept_by: str | None = Field(None, description="The person who kept it, and so the author of its wording.")
    kept_at: datetime | None = None
    discard_reason: str | None = None
    applies_to: Scope
    evidence: KnowledgeEvidence | None = Field(None, description="The words and records it was learned from.")
    quotes_you: bool = Field(False, description="Whether the words it was learned from are ones the person typed.")
    origin: Origin | None = Field(None, description="Where it came from, for its link.")
    guard: str | None = None
    signal: str | None = None
    term: str | None = None
    meaning: str | None = None
    confidence: Literal["confirmed", "assumed", "unknown"] | None = None
    project: str | None = None
    id_patterns: list[str] = Field(default_factory=list)
    topic: str | None = None
    person: str | None = None
    team: str | None = None
    negative: bool | None = None
    look_up: str | None = None
    audience: str | None = None
    observation: str | None = None
    activated: Literal["person_note", "correction", "input", "agreement"] | None = Field(
        None,
        description="How it came into use: from the person's own typed words, from one of their corrections, or from "
        "something that came in (`agreement` for several messages, in an earlier version). Empty for one the person "
        "chose to use.",
    )
    messages: int = Field(0, description="How many different messages it was seen in (its evidence, merged).")
    reach_side: str | None = Field(
        None,
        description="The one side it reaches because it was learned there; the person can choose every side "
        "(POST /api/knowledge/{id}/narrow with `every_side`).",
    )
    reach_side_name: str | None = Field(None, description="The name of `reach_side`.")
    handling: bool = Field(
        False,
        description="For a lesson: it says what to do with things (which mail is work, what to make of it), so it "
        "stands with how things are handled, not under the facts.",
    )
    only_mail_from: str | None = Field(
        None, description="The sender whose mail it is only for, by the name on file or the address."
    )
    only_conversation: bool | None = Field(
        None, description="It is only for the conversation it was learned in, whose sender isn't known."
    )


class KnowledgeRight(BaseModel):
    """What is right instead of an entry the person took out with "That's wrong", in their own words."""

    model_config = ConfigDict(extra="forbid")

    words: str = Field(min_length=1, max_length=500, description="The person's words, kept as they are.")
    confirmed: bool = Field(False, description="The person read them back, with where they apply, and said yes.")


class KnowledgeRightAnswer(BaseModel):
    """What came of it: the entry their words made and its change (one Undo), or, for words that would give power, why
    they are read back first. `applies_to` and the mail fields say where they apply either way."""

    changeset: str | None = None
    entry: KnowledgeView | None = None
    why: str | None = Field(None, description="Why the words wait for a yes; empty once they are in use.")
    applies_to: Scope
    only_mail_from: str | None = None
    only_conversation: bool | None = None


class RuleView(KnowledgeUse):
    """One standing rule, as the Knowledge screen lists it: its wording, what it applies to and constrains, where it
    came from and how much the runs used it."""

    id: str
    version: int
    name: str = Field(description="The rule's own name.")
    text: str = Field(description="The rule in the person's wording.")
    status: Literal["proposed", "active", "discarded", "expired", "retired"]
    learned_from: Literal["person", "input", "assistant", "pack", "seed", "import"]
    trust: Literal["trusted", "untrusted"]
    learned_at: datetime | None = None
    kept_by: str | None = Field(None, description="The person who made it active.")
    kept_at: datetime | None = None
    discard_reason: str | None = None
    applies_to: Scope
    constrains: list[str] = Field(
        default_factory=list,
        description="What it is about: op kinds or op fields. Empty means nothing is checked, so it is only present.",
    )
    enforced: bool = Field(
        False, description="A code check enforces it, so it holds whether or not anything triggers it."
    )
    evidence: KnowledgeEvidence | None = Field(None, description="The words and records it was learned from.")
    origin: Origin | None = Field(None, description="Where it came from, for its link.")


class KnowledgeTermAdd(BaseModel):
    """A word of the person's own and what it means here: kept as an active glossary entry in their words."""

    model_config = ConfigDict(extra="forbid")

    term: str = Field(min_length=1, description="The word, acronym or name as the person writes it.")
    meaning: str = Field(min_length=1, description="What it means here.")


class KnowledgeNarrow(BaseModel):
    """Narrow what a rule or entry applies to: the person's own change to its scope."""

    model_config = ConfigDict(extra="forbid")

    read_version: int = Field(ge=1, description="The entry's version that was read.")
    applies_to: Scope = Field(description="What it applies to from now on.")
    every_side: bool | None = Field(
        None, description="The person's choice that an entry learned on one side reaches every side."
    )


class RuleReviewRule(BaseModel):
    """A standing rule offered for review: given to runs and never shown to apply."""

    id: str
    version: int = Field(description="The rule's version, to send back with Narrow or Stop using.")
    name: str
    text: str = Field(description="The rule in the person's wording.")
    applies_to: Scope
    present: int = Field(description="How many runs in the window were given it without it showing as applied.")
    applied: int = Field(description="How many runs in the window showed it applied.")


class RuleReviewView(BaseModel):
    """The weekly review of standing rules (design 6.22): the rules to look over, most present first, and how large the
    always-sent section is against its budget."""

    days: int = Field(description="The window the counts cover, in days.")
    flagged: list[RuleReviewRule]
    stable_chars: int = Field(description="The size of what every run is sent, in characters, on the latest run.")
    stable_budget: int = Field(description="The size that section may be before rules move out of it.")
    moved: int = Field(description="How many rules the latest run had moved out of the always-sent part.")
    due: bool = Field(description="Whether Today offers the review now.")


class RuleReviewPutOff(BaseModel):
    """The answer to "Not now" on the rules review line: the review is off Today until this moment."""

    until: datetime = Field(description="When the review is offered again, if it still has something to show.")
    signal: str = Field(description="The id of what was recorded, which Undo takes back.")


class KnowledgeGuesses(BaseModel):
    """GET /api/knowledge/{entry_id}/guesses: how many open to-dos still carry a guess the entry made, so discarding it
    can offer to take them all back at once."""

    entry: str = Field(description="The entry's id.")
    count: int = Field(ge=0, description="The open to-dos still marked with its guess.")


class LearnedLine(BaseModel):
    """What the assistant learned from one correction, for the line under that correction's card (design 7.18).
    `learning`: the assistant is still working on it (`waiting` says why and until when). `learned`: the `entry` it
    made is in use, and "That's wrong" takes it out. `nothing`: the run ended with nothing learned from a to-do, so its
    row says there was nothing in it for future to-dos."""

    signal: str = Field(description="The id of the correction.")
    kind: str = Field(description="What the person did (sent_back, answered_assistant, change_requested and so on).")
    changeset: str | None = Field(None, description="The change the correction was about, when it was about one.")
    refs: list[str] = Field(default_factory=list, description="The records the correction was about.")
    state: Literal["learning", "learned", "nothing"]
    waiting: ScreenText | None = Field(None, description="While learning: why it waits, in plain words.")
    entry: KnowledgeView | None = Field(None, description="What was learned, when something was.")
    at: str | None = Field(None, description="When the correction was made.")
    under: str | None = Field(
        None, description="The correction (`CorrectionTold.id`) the line stands under, when that one is shown."
    )
    earlier: bool = Field(False, description="A later correction was made about the same item.")
    still_changed: bool = Field(
        False, description="With `nothing`: the correction changed the item itself all the same."
    )


class CorrectionAsk(BaseModel):
    """An open question to the person that a correction ended in."""

    id: str
    title: str


class CorrectionTold(BaseModel):
    """What came of one correction the person typed on an item (design 7.18). `working`: it is being worked on
    (`waiting` says what holds it up, and until when). `stopped`: it stopped for the person, and `waiting` says why.
    `asks`: it ended in `asks`, or in a step that waits for the person's yes. `changed`: `ops` say what it changed.
    `undone`: all it changed was taken back. `nothing`: it changed nothing, and `why` says why."""

    id: str = Field(description="The request the correction started.")
    about: RecordRef = Field(description="The item it is about.")
    said: str = Field(description="The words typed, or the title of what was pasted.")
    pasted: bool = Field(False, description="Nothing was typed: what was pasted is the whole of it.")
    at: str
    request: str = Field(description="The request that stands now: the same one, or the try that took its place.")
    state: Literal["working", "stopped", "asks", "changed", "undone", "nothing"]
    waiting: ScreenText | None = None
    why: ScreenText | None = Field(None, description="With `nothing`: the assistant's own account of it.")
    changeset: str | None = Field(None, description="The change it made, to undo.")
    ops: list[OpView] = Field(default_factory=list, description="What the change did, step by step.")
    asks: list[CorrectionAsk] = Field(default_factory=list)


class LearnedView(BaseModel):
    """The corrections that have something to show: what came of each (`corrections`, newest first), and what is being
    learned from them or was learned and is in use (`lines`)."""

    lines: list[LearnedLine]
    corrections: list[CorrectionTold] = Field(default_factory=list)


class PersonHoldRef(BaseModel):
    """Where a held add of a person waits: the change and the step in it. Its first copy is answered with the held
    answers (POST /api/changesets/{id}/ops/{index}/release or /decline); every other copy of the same person is settled
    with it."""

    changeset: str
    op: int


class PersonOfferView(BaseModel):
    """Someone offered for the people on file (design 6.22, 7.7), one row for each person: whether the weekly look
    offered them (`offered`, kept with POST /api/knowledge/people/{id}/keep, or left out with `not-this-one`), or only
    messages name them (`hold`, answered as the held add, whose other copies are settled with it). `copies` is how many
    held adds name them and `messages` the titles of the messages; `group` the group offer that holds their mail;
    `business` that their name is an organization on file, so the answer is that it is a business."""

    id: str
    version: int
    name: str
    address: str | None = Field(None, description="Their address, when the mail shows one.")
    why: str = Field(description="In a sentence, why they are someone the person deals with; empty when not said.")
    relation: str | None = Field(None, description="How they relate to the person, when the offer says.")
    sides: list[str] = Field(
        default_factory=list, description="The names of the sides they would be added on; none when not known."
    )
    count: int = Field(description="How many messages there are between them and the person.")
    offered: bool = Field(True, description="The weekly look offered them (the offer record is `id`).")
    hold: PersonHoldRef | None = Field(None, description="The first held add that names them, when messages do.")
    copies: int = Field(0, description="How many held adds name them, one for each message that did.")
    messages: list[str] = Field(default_factory=list, description="The titles of the messages that name them.")
    group: str | None = Field(None, description="The name of the group offer that holds their mail, when one does.")
    business: bool = Field(False, description="Their name is an organization on file: a business, not a person.")


class PeopleOffersView(BaseModel):
    """The people the assistant offers to add, the ones with most messages first."""

    people: list[PersonOfferView] = Field(default_factory=list)


class LearnedTodayView(BaseModel):
    """What the assistant learned on its own today, for the Learned today line on Handled for you: entries in use since
    today (from the person's words, a correction or something that came in), newest first, each with what it means and
    where it was seen. Each can be said to be wrong."""

    count: int
    items: list[KnowledgeView]


class QualityKnowledgeUsed(BaseModel):
    """How often one kind of work used what it was given (design 6.20): the runs whose answer listed an entry it had
    been given, over the runs given at least one."""

    task: str = Field(description="The kind of work.")
    runs_given: int = Field(description="Runs in the window that were given at least one lesson, rule or fact.")
    runs_applied: int = Field(description="Of those, the runs whose answer listed at least one entry it was given.")
    dropped: int = Field(description="Entries answers named as applied that the run had not been given; left out.")
    rate: float | None = Field(None, description="Applied over given; none when no run was given anything.")


class QualityRepeatWeek(BaseModel):
    """One kind of work in one week: how many corrections repeated a mistake the assistant had been taught about."""

    task: str = Field(description="The kind of work that was corrected.")
    week: date = Field(description="The Monday of the week, in the person's time zone.")
    corrections: int = Field(description="Corrections of that work in the week.")
    repeats: int = Field(description="Of those, the ones whose run had been given a lesson or rule for the same item.")
    enough: bool = Field(description="Whether the week had enough corrections to say anything.")
    rate: float | None = Field(None, description="Repeats over corrections; none for a week without enough.")


class QualityMissingGroup(BaseModel):
    """What several answers said no op could do, in one wording."""

    wording: str = Field(description="What was needed, in the most recent wording.")
    count: int = Field(description="How many answers said it.")
    tasks: list[str] = Field(description="The kinds of work that said it.")
    changesets: list[str] = Field(description="The answers that said it, newest first.")
    last_seen: datetime | None = Field(None, description="When the newest answer was made.")


class QualityMissingWeek(BaseModel):
    """The missing-op list for one week, most said first."""

    week: date = Field(description="The Monday of the week, in the person's time zone.")
    groups: list[QualityMissingGroup]


class QualityMissedWeek(BaseModel):
    """ "Missed one" for one person in one week (design 6.32): how often they said the assistant missed something."""

    person: str = Field(description="The id of the person.")
    person_name: str = Field(description="The person's name, as shown.")
    week: date = Field(description="The Monday of the week, in the person's time zone.")
    week_end: date = Field(description="The Sunday of the week, or today when the week is still under way.")
    count: int = Field(description="How many times they said the assistant missed something that week.")


class QualityApartWeek(BaseModel):
    """Missed, declined and dropped for one week, each counted on its own (design 6.20, 6.22)."""

    week: date = Field(description="The Monday of the week, in the person's time zone.")
    week_end: date = Field(description="The Sunday of the week, or today when the week is still under way.")
    missed: int = Field(description="Times the person said the assistant failed to find something.")
    declined: int = Field(description="Held changes the person declined: not theirs, or not a promise.")
    dropped: int = Field(description="Questions and actions the person dropped as no longer needed.")


class QualityApart(BaseModel):
    """The three signals the person gives, never added together: missed, declined and dropped. A drop is not a
    correction of the assistant, so it is in no correction count and not in the repeat-correction rate."""

    missed: int = Field(description="Times in the window the person said the assistant failed to find something.")
    declined: int = Field(description="Held changes declined in the window: not the person's, or not a promise.")
    dropped: int = Field(description="Questions and actions dropped in the window as no longer needed.")
    weeks: list[QualityApartWeek] = Field(description="The same for each week of the window, oldest first.")


class QualityAnswerWeek(BaseModel):
    """Helpful and not helpful answers for one week, each counted on its own (design 6.20)."""

    week: date = Field(description="The Monday of the week, in the person's time zone.")
    week_end: date = Field(description="The Sunday of the week, or today when the week is still under way.")
    helpful: int = Field(description="Answers from Ask the person marked helpful.")
    not_helpful: int = Field(description="Answers from Ask the person marked not helpful.")


class QualityAnswers(BaseModel):
    """What the person said about the answers from Ask, a measure counted beside the corrections and never added to
    them: a verdict they took back isn't counted."""

    helpful: int = Field(description="Answers marked helpful in the window.")
    not_helpful: int = Field(description="Answers marked not helpful in the window.")
    weeks: list[QualityAnswerWeek] = Field(description="The same for each week of the window, oldest first.")


class QualityCloseDay(BaseModel):
    day: date = Field(description="The day, on the person's own clock.")
    total: int = Field(description="Closes made that day.")
    silent: int = Field(description="Of those, the ones the person hasn't seen.")


class QualityCloses(BaseModel):
    """Silent closes out of all closes in the window (design 6.32)."""

    total: int = Field(description="Every close made in the window: by a rule, set aside, or by the assistant.")
    silent: int = Field(description="Of those, the ones the person hasn't made, seen or approved.")
    days: list[QualityCloseDay] = Field(description="Each day with a close, oldest first.")


class QualityEndingDay(BaseModel):
    day: date = Field(description="The day the endings were made, on the person's own clock.")
    made: int = Field(description="Endings the assistant made that day.")
    wrong: int = Field(description="Of those, the wrong ones.")


class QualityEndings(BaseModel):
    """Wrong endings out of endings made in the window (design 6.32): an ending is a close, drop, move, part or unhold
    the assistant made; it is wrong when the person declined it, undid it, or reopened an action a nudge had recorded
    as done. One still waiting for the person's Keep is not counted yet."""

    made: int = Field(description="Endings made in the window that applied or that the person decided about.")
    wrong: int = Field(description="Of those, the wrong ones: declined, undone or reopened.")
    declined: int = Field(description="Wrong because the person kept things as they were.")
    undone: int = Field(description="Wrong because the person undid it.")
    reopened: int = Field(description="Wrong because a nudge was recorded as done and the person reopened it.")
    days: list[QualityEndingDay] = Field(description="Each day with an ending made, oldest first.")


class QualityCountDay(BaseModel):
    day: date = Field(description="The day counted.")
    present: int = Field(description="Promises the person counted on their own list that day.")
    missed: int = Field(description="Of those, how many the app didn't have.")


class QualityCounts(BaseModel):
    """Missed out of present in the window (design 6.32): the person's own daily entries, summed. The app never works
    these out."""

    person: str | None = Field(None, description="The id of the person whose entries these are.")
    present: int = Field(description="Promises counted over the days entered.")
    missed: int = Field(description="Of those, how many the app didn't have.")
    entered: int = Field(description="How many days have an entry.")
    days: list[QualityCountDay] = Field(description="Each day with an entry, oldest first.")
    limit: int = Field(description="The most promises one count can hold; a bigger number is refused.")


class QualityReplays(BaseModel):
    """The replay set (design 6.32): the misses kept as cases."""

    count: int = Field(description="How many replay files the workspace has.")
    last_run: datetime | None = Field(
        None, description="When they last ran; none, because nothing records it apart from other runs."
    )


class QualityCountIn(BaseModel):
    present: int = Field(ge=0, description="How many promises the person counted on their own list that day.")
    missed: int = Field(ge=0, description="Of those, how many the app didn't have.")


class QualityCountBefore(BaseModel):
    """What a day's count held before a save, which Undo puts back."""

    present: int
    missed: int


class QualityCountSaved(BaseModel):
    id: str = Field(description="The id of the day's count.")
    day: date
    present: int
    missed: int
    previous: QualityCountBefore | None = Field(
        None, description="What the day held before this save; none when it had nothing. Undo takes it back."
    )


class QualityCountUndo(BaseModel):
    previous: QualityCountBefore | None = Field(None, description="What `previous` was in the save to undo.")


class QualityOutcomeWeek(BaseModel):
    """What the assistant's work came to in one week (design 6.20, 6.32 "Measured"). Each figure is its own count."""

    week: date = Field(description="The Monday of the week, in the person's time zone.")
    week_end: date = Field(description="The Sunday of the week, or today when the week is still under way.")
    promises_found: int = Field(description="Promises of the person's the assistant found this week.")
    promises_kept: int = Field(
        description="Promises the assistant had found, from any week, that the person closed as done this week."
    )
    dismissed: int = Field(description="Suggestions the person left or kept as they were this week: false alerts.")
    corrected: int = Field(
        description="Work the person declined, undid, pulled back, edited or said needed no reply this week: false "
        "alerts."
    )
    review_seconds: int = Field(
        description="Seconds the screens that look over the assistant's work were open and in view this week."
    )
    review_visits: int = Field(description="How many visits those seconds were spread over.")
    follow_ups_completed: int = Field(
        description="Things the person chased that were settled this week: a promise someone owed that was followed "
        "up and then done, a question that was followed up and then answered."
    )


class QualityOutcome(BaseModel):
    """The outcome measures over the window and for each week, readable for the gate week's exit. The totals are the
    weeks added up, each measure on its own."""

    promises_found: int
    promises_kept: int
    dismissed: int
    corrected: int
    review_seconds: int
    review_visits: int
    follow_ups_completed: int
    weeks: list[QualityOutcomeWeek] = Field(description="Each week of the window, oldest first.")


class ReviewTimeIn(BaseModel):
    screen: Literal["review", "changes", "since", "today", "handled", "followups", "open", "knowledge"] = Field(
        description="The screen that looks over the assistant's work: review (the review mode), changes (what "
        "changed), since (since yesterday), today (the review pane opened on Today), handled (what was handled for "
        "the person), followups (the follow-ups), open (the to-dos and questions) or knowledge (what the assistant "
        "knows)."
    )
    seconds: int = Field(ge=0, le=86400, description="How long the screen was open and in view on this visit.")


class ReviewTimeSaved(BaseModel):
    seconds: int = Field(description="The seconds recorded, held to the configured most for one visit; 0 when none.")


class QualityReviewDay(BaseModel):
    day: date = Field(description="The day, on the person's own clock.")
    seconds: int = Field(description="Seconds the screens that look over the assistant's work were open and in view.")
    visits: int = Field(description="How many visits those seconds were spread over.")


class QualityReview(BaseModel):
    """Review time a day over the window (design 6.32; the pass bar's median): each day with any review, and the median
    of those days' totals. A day with none is not a day of review, so it is left out."""

    median_seconds: int | None = Field(
        None, description="The median of a day's review seconds over the days with any; none when no day has any."
    )
    days_reviewed: int = Field(description="How many days have any review time.")
    total_seconds: int = Field(description="All the review seconds in the window.")
    visits: int = Field(description="All the visits in the window.")
    days: list[QualityReviewDay] = Field(description="Each day with review time, newest first.")


class QualityLostItem(BaseModel):
    id: str = Field(description="The promise's id.")
    text: str = Field(description="The promise in its own words.")
    day: date = Field(description="The day it vanished, on the person's own clock.")


class QualityLostDay(BaseModel):
    day: date
    existed: int = Field(description="Promises that existed in the window, the same on every day.")
    lost: int = Field(description="Promises that vanished that day with no ending anyone saw.")


class QualityLost(BaseModel):
    """Lost promises in the window (design 6.32): promises that existed and then vanished with no ending op, no person
    action and no undo trail. `existed` is the denominator."""

    existed: int = Field(description="Promises that were open at some time in the window.")
    lost: int = Field(description="Of those, how many vanished with no ending anyone saw in the window.")
    days: list[QualityLostDay] = Field(description="Each day a promise was lost, oldest first.")
    items: list[QualityLostItem] = Field(description="The lost promises, newest first, at most twenty.")


class QualitySourceDay(BaseModel):
    day: date
    checked: int = Field(description="Connected sources checked at the end of that day.")
    over_a_day: int = Field(description="Of those, how many were unread for more than a day.")
    silent: int = Field(description="Of those, how many Today had no line about.")


class QualitySources(BaseModel):
    """Sources not read (design 6.32): for each day, the connected sources checked, how many were unread for more than
    a day and how many of those Today said nothing about. Counted in source-days."""

    checked: int
    over_a_day: int
    silent: int
    days: list[QualitySourceDay] = Field(description="Each day with a source connected, oldest first.")


class QualitySampleItem(BaseModel):
    source: str = Field(description="The message's id.")
    title: str = Field(description="Its subject, for the person to find it in their own mail.")
    received_at: datetime = Field(description="When it arrived.")
    present: int | None = Field(None, description="The promises the person found in it; none until read.")
    missed: int | None = Field(None, description="Of those, how many the app didn't have; none until read.")


class QualitySample(BaseModel):
    """The sample drawn for the person's own reading (design 6.32): the messages chosen and what was found in those
    read so far. `size` is how many messages it holds, `candidates` how many the window had to draw from."""

    id: str
    drawn_at: datetime
    since: date
    until: date
    candidates: int
    size: int
    read: int = Field(description="How many of its messages have been read.")
    present: int = Field(description="Promises found in the messages read.")
    missed: int = Field(description="Of those, how many the app didn't have.")
    items: list[QualitySampleItem] = Field(description="The messages, oldest first.")


class QualityMissedTotal(BaseModel):
    """Missed out of present as the pass bar counts it: the person's daily counts and the messages they read from the
    sample, added."""

    present: int
    missed: int
    days: int = Field(description="Days with a daily count.")
    messages: int = Field(description="Messages of the sample that were read.")


class QualitySampleReadIn(BaseModel):
    present: int = Field(ge=0, description="How many promises the person found in the message.")
    missed: int = Field(ge=0, description="Of those, how many the app didn't have.")


class QualitySampleReadSaved(BaseModel):
    source: str
    present: int
    missed: int
    previous: QualityCountBefore | None = Field(
        None, description="What the message held before this save; none when it was not read. Undo takes it back."
    )


class QualityView(BaseModel):
    """The quality view (design 6.20, 6.13): the knowledge-used rate, the repeat-correction rate by week, the weekly
    missing-op list and "Missed one" for each person and week, over the configured window."""

    days: int = Field(description="The window the figures cover, in days.")
    min_corrections_per_week: int = Field(description="The fewest corrections a week needs for its rate to show.")
    min_promises: int = Field(
        description="The fewest promises found in the window before the figures show; with fewer, it is too early."
    )
    knowledge_used: list[QualityKnowledgeUsed]
    repeat_corrections: list[QualityRepeatWeek]
    missing: list[QualityMissingWeek]
    missed: list[QualityMissedWeek] = Field(
        default_factory=list,
        description='"Missed one" for each person and week, oldest week first; a person with any in the window has a '
        "row for every week, so a week with none is zero. It should fall from week to week.",
    )
    apart: QualityApart = Field(
        description="Missed, declined and dropped, each counted on its own, over the window and for each week."
    )
    answers: QualityAnswers = Field(
        description="Answers from Ask marked helpful and not helpful, over the window and for each week."
    )
    since: date = Field(description="The first day of the window the gate-week measures cover.")
    until: date = Field(description="The last day of the window: today, on the person's own clock.")
    closes: QualityCloses
    endings: QualityEndings
    counts: QualityCounts
    replays: QualityReplays
    outcome: QualityOutcome
    review: QualityReview
    lost: QualityLost
    sources: QualitySources
    sample: QualitySample | None = Field(
        None, description="The latest sample drawn in the window, with what was found in it; none before one is drawn."
    )
    sample_allowed: bool = Field(False, description="`dispatch.knowledge.sample_consent`: a sample may be drawn.")
    missed_total: QualityMissedTotal


class OwnerNameView(BaseModel):
    person: str = Field(description="The owner's person id.")
    name: str = Field(
        description="The owner as the workspace writes one: the full name, with the team when it has one."
    )
    team: str | None = Field(
        None, description="The id of the team they act for here, if any; kept when another owner changes."
    )


class AlikeView(BaseModel):
    """The open action another nearly repeats, for the row's "Merge with ..." choice."""

    id: str
    text: str
    version: int = Field(description="Its version as read; sent back with the merge.")


class GuessView(BaseModel):
    """A guess from what was learned on a to-do's row: its owners were decided only because it is of the same kind of
    work as an item the person corrected. The row says who and the day of that correction, with one click to take it
    back (POST /api/actions/{id}/take-back-guess)."""

    kind_of_work: str = Field(description="The kind of work the lesson stands for, as it says it.")
    learned_on: date = Field(description="The day of the person's correction.")
    can_take_back: bool = Field(
        description="The owners it would have had are known, so the guess can be taken back in one click."
    )


class OpenActionView(BaseModel):
    """One open action for the screen that lists them all (GET /api/open-items). `state` is exactly one of: no_owner
    (waiting for an owner), on_hold, overdue, stale (the person's own to-do with no date that nothing has changed for
    `stale_days`) or open."""

    id: str
    version: int
    text: str
    state: Literal["no_owner", "on_hold", "overdue", "stale", "open"]
    owners: list[OwnerNameView]
    due: date | None = None
    project: str | None = None
    project_name: str = ""
    side_name: str | None = Field(
        None,
        description="The side it is filed on directly, when it is in a side and in no project of it; its project "
        "name is then empty.",
    )
    side: str | None = Field(
        None,
        description="The id of the side's top project it is on, whether it is filed on the side itself or in a project "
        "of it; none for neither. The screen's side filter shows an item with none under every choice.",
    )
    views: list[str] = Field(
        default_factory=list,
        description="The ids of the views its project is in (design 6.32); empty when its project is in none. A view "
        "only changes what a screen shows.",
    )
    parent_name: str | None = Field(None, description="The name of the project its project is part of, if any.")
    notes: str | None = Field(None, description="Its notes, which the screen shows on hover.")
    since: str = Field("", description="The day it was made, as an ISO date.")
    on_hold: str | None = Field(None, description="What it waits for, while it is on hold.")
    blocker: BlockerView | None = None
    duplicate: AlikeView | None = Field(
        None, description="The open action of the same project and owners it nearly repeats."
    )
    origin: Origin | None = Field(None, description="Where it came from, for its link.")
    untouched_days: int | None = Field(None, description="For a stale one, the days nothing has changed on it.")
    needs_date: bool | None = Field(
        None,
        description="It is open with no date, or one still to be checked, and the person's own or one they told "
        'someone about: the screen\'s "Needs a date" group at the top, where a date picker sets its day as the '
        "person's own change.",
    )
    followed_up: str | None = Field(
        None,
        description="The latest day a follow-up to its owners was recorded; the to-do stays open (a nudge is never "
        "completion).",
    )
    needs_you: bool | None = Field(
        None,
        description="It waits on the person: theirs, or with no owner yet, and not on hold. The count the side menu "
        "shows is of these, so the screen's own count is worked out from the same rows.",
    )
    to_send: bool = Field(
        False, description="An owner other than the person hasn't been told about it yet (design 6.10)."
    )
    drop_notes: DropNotesView | None = Field(
        None,
        description="The people it reached (told or chased): who gets a note when it is dropped and who has no "
        "address on file. None when nobody.",
    )
    due_check: bool | None = Field(
        None,
        description="Its date is one the rules couldn't read for certain: the row says to check it, and it is never "
        "overdue or a deadline until the person confirms it.",
    )
    owner_question: str | None = Field(
        None,
        description="For one with no owner, the open question asking who owns it (answered with POST "
        "/api/questions/{id}/answer).",
    )
    asked_who: AskedWho | None = Field(
        None,
        description="Set while the app asks who a name in this to-do is: the name as it is written, the question to "
        "answer, and the part that waits for it.",
    )
    repeat: RepeatView | None = Field(None, description="How it repeats, when it does, said back from data.")
    effort_minutes: int | None = Field(None, description="About how long it takes, in minutes, when it says.")
    remind_at: datetime | None = Field(
        None, description="When the person asked to be reminded of it, on their own clock (their time zone)."
    )
    guess: GuessView | None = Field(
        None,
        description="Set when what was learned decided its owners only because it is of the same kind of work as an "
        "item the person corrected: the row says so, with the day, and offers to take it back.",
    )


class MeetingIn(BaseModel):
    what: str = Field(description="What the meeting is, in a few words.")
    day: str = Field(description="The day, as 2026-10-16.")
    time: str | None = Field(
        None, description="The time of day, as 15:00, in the person's time zone; none for all day."
    )
    until: str | None = Field(
        None,
        description="The time of day it ends, as 16:00, on the same day; needs a start time. None for no end.",
    )
    side: str | None = Field(
        None,
        description="The id of the side it belongs to (a side's top project, as GET /api/setup/business lists them); "
        "none when it is on no side in particular.",
    )
    where: str | None = Field(None, description="Where it happens, in a few words; none for no place.")
    repeat: Literal["day", "week", "two_weeks", "month"] | None = Field(
        None, description="How often it happens again: every day, week, two weeks or month; none for once."
    )
    repeat_until: str | None = Field(
        None,
        description="With `repeat`: the last day it can happen, as 2026-12-31 (that day included); none for no end.",
    )
    role: Literal["run", "attend", "brief_only"] | None = Field(
        None,
        description="What the person does at it: run it (a notes outline for after), attend it (what to raise, ask and "
        "listen for) or brief only (a line in the brief, no prep page, as for a daily stand-up). None is no part "
        "chosen: no preparation unless other people are on it, which reads as attend.",
    )


class EventEditIn(BaseModel):
    """POST /api/events/{id}/edit: change the place, the repeat or the role of an entry the app keeps itself. What is
    the same as before is left alone; an empty place or no `repeat` clears it, and a new repeat starts with no moved
    or called-off dates."""

    read_version: int = Field(ge=1, description="The version of the entry that was read; the change waits on it.")
    where: str | None = Field(None, description="Where it happens, in a few words; none for no place.")
    repeat: Literal["day", "week", "two_weeks", "month"] | None = Field(
        None, description="How often it happens again; none for once."
    )
    repeat_until: str | None = Field(None, description="With `repeat`: the last day, as 2026-12-31; none for no end.")
    role: Literal["run", "attend", "brief_only"] | None = Field(None, description="What the person does at it.")


class MeetingAdded(BaseModel):
    """What adding a meeting in one line did. `merged`: it was already there, so nothing was added: `where` says in the
    person's own entries (`own`, and `entry` is that entry) or in a connected calendar (`calendar`); `merged_with` is
    its title. Otherwise `entry` is the new entry and `changeset` undoes it (POST /api/changesets/{id}/undo)."""

    entry: str | None = None
    changeset: str | None = None
    merged: bool
    merged_with: str | None = None
    where: Literal["own", "calendar"] | None = None


class HandOverIn(BaseModel):
    note: str | None = Field(None, description="What the person wants from the work, in their own words.")


class HandedOver(BaseModel):
    request: str = Field(description="The id of the request that was queued; it waits like any other for the go.")


class HandedActionView(BaseModel):
    """An action the assistant has in hand (GET /api/actions/handed). `state`: working (queued or running), needs_go
    (held for the person's go, `estimate_usd` is about what it costs) or draft (a draft of the action's work waits for
    review: `draft` is its version, opened with GET /api/text-versions/{id}/review)."""

    action: str
    request: str
    state: Literal["working", "needs_go", "draft"]
    draft: str | None = None
    estimate_usd: float | None = None


class OpenQuestionView(BaseModel):
    """One open question for the same screen. `state` is exactly one of: yours (waiting for the person), waiting (sent,
    no answer yet), not_sent, later (held for a meeting or a day, `held_until`), reading (the person answered and the
    run on the answer hasn't judged it), or answer_waiting (that run can't go, `answer_why` says why)."""

    id: str
    version: int
    title: str
    text: str
    kind: Literal["question", "decision", "action-notice", "routing", "impact"]
    state: Literal["yours", "reading", "answer_waiting", "waiting", "not_sent", "later"]
    may_change: list[Literal["reword", "reroute", "drop"]] | None = Field(
        None, description="What the person may do to it besides answering it; none when nothing limits it."
    )
    answer_why: str | None = Field(
        None, description="For answer_waiting: why the run on the answer can't go, and until when where it is known."
    )
    to: str = Field(description="The person it waits on, as an id.")
    to_name: str
    project_name: str = ""
    side_name: str | None = Field(
        None,
        description="The sides it is filed on directly, by name and joined with commas, apart from its projects.",
    )
    side: str | None = Field(
        None,
        description="The id of the side's top project it is on; none for neither. The screen's side filter shows an "
        "item with none under every choice.",
    )
    views: list[str] = Field(
        default_factory=list,
        description="The ids of the views its project is in (design 6.32); empty when its project is in none. A view "
        "only changes what a screen shows.",
    )
    projects: list[str] = Field(default_factory=list, description="The ids of the projects it is about.")
    since: str = Field("", description="The day it was sent, else the day it was made, as an ISO date.")
    waiting_days: int | None = Field(None, description="For one that was sent, the days since the last word to them.")
    chases: int = Field(0, description="How many follow-ups it has had.")
    held_until: str | None = None
    yours: bool = Field(False, description="Whether it is put to the person themself, so a hold is theirs to read.")
    origin: Origin | None = None
    pointed: PointedView | None = Field(
        None,
        description="For a question that came back open because the person's answer points at something that wasn't "
        "read: the parts read and the references that couldn't be, each as the person wrote it.",
    )


class OpenItemsView(BaseModel):
    """Every open action and every open question (design 7.5): GET /api/open-items."""

    actions: list[OpenActionView]
    questions: list[OpenQuestionView]
    stale_days: int = Field(description="Days with no change before a person's own undated to-do is stale; 0 is off.")


class NotShownView(BaseModel):
    """A record a list couldn't show, so the list says so instead of failing (design 7.5): GET /api/left-out."""

    kind: str
    id: str
    title: str = Field(description="Its own words, or empty when they can't be read either.")
    can_remove: bool = Field(description="Whether it can be dropped from here: a to-do or a question.")


class DoneActionView(BaseModel):
    """One to-do finished in the last days, for the Done tab (design 7.13)."""

    id: str
    version: int
    text: str
    closed_at: datetime = Field(description="When it was closed.")
    day: date = Field(description="The day it was closed, on the person's own clock.")
    closed_by: Literal["you", "assistant"] = Field(
        description="`you` for the person's own close, `assistant` for one the assistant made on its own."
    )
    done_by: list[str] = Field(description="The people credited with the work, other than the person.")
    reported_by: str | None = Field(None, description="Who said it was done, when that is somebody else.")
    reason: str | None = Field(
        None,
        description="For the assistant's close, the exact words it quoted from the input. A screen shows them only "
        "when the person opens the row.",
    )
    source_kind: Literal["reply", "notice", "calendar", "note"] | None = Field(
        None,
        description="For the assistant's close, what kind of input its quoted words came from, as the app holds it; "
        "none when the evidence names no input the app can say more about.",
    )
    notice: str | None = Field(None, description="For a notice, which kind: bill, order or delivery.")
    source_by: str | None = Field(None, description="For a reply, the sender's name as the input gives it.")
    source_day: date | None = Field(None, description="The day the input arrived, on the person's own clock.")
    origin: Origin | None = Field(None, description='Where the input can be opened, for "Open the message".')
    project: str | None = None
    project_name: str = ""
    side_name: str | None = None
    side: str | None = None
    views: list[str] = Field(default_factory=list)


class DoneItemsView(BaseModel):
    """The to-dos finished in the last `days` days, newest first: GET /api/open-items/done."""

    actions: list[DoneActionView]
    days: int = Field(description="How far back the list goes (`ui.done_days`).")


class PriorityThingView(BaseModel):
    """One thing inside a Top priorities line, for the line's tooltip: an action or a question, and why it is there."""

    kind: Literal["action", "question"]
    id: str
    text: str
    why: Literal["overdue", "due_soon", "chase", "send", "answer", "waiting", "at_risk"]
    due: date | None = None
    waiting_days: int | None = Field(None, description="For something sent, the days since the last word to them.")
    holds_up: int | None = Field(None, description="How many blocked actions this question or action holds up.")


class PriorityLineView(BaseModel):
    """One line of Top priorities (design 7.7). `kind` is action or question (the person's own, one thing: `action` or
    `question` is its id, and for an action `owners` and `version` are what Reassign needs) or person (everything one
    other person holds: the counts `send`, `chase`, `overdue` and `due_soon`, and `waiting_days`, the longest wait; its
    Follow-ups group is `person`). `rank` is why it is listed, `due` its day, `days` how many days past its day it is
    (none while the day is ahead) and `things` everything in it."""

    key: str
    rank: Literal["overdue", "due_soon", "waiting", "at_risk"]
    kind: Literal["person", "action", "question"]
    person: str | None = None
    person_name: str | None = None
    text: str = Field(description="The one thing's own words; for a person line, the person's name.")
    project: str | None = None
    project_name: str | None = None
    side_name: str | None = Field(
        None, description="The side it is filed on directly, when it is in a side and in no project of it."
    )
    due: date | None = None
    days: int | None = None
    action: str | None = None
    question: str | None = None
    version: int | None = Field(None, description="The action's version, to state when reassigning it.")
    owners: list[OwnerNameView] = Field(default_factory=list, description="The action's owners, for Reassign.")
    holds_up: int | None = Field(
        None,
        description="How many blocked actions this line's question or action holds up, in all for a person line. A "
        "blocked action is never listed itself: its blocker is.",
    )
    send: int = 0
    chase: int = 0
    overdue: int = 0
    due_soon: int = 0
    waiting_days: int | None = None
    things: list[PriorityThingView] = Field(default_factory=list)


class ComingView(BaseModel):
    """A dated to-do due in the next days that isn't on a Top priorities line."""

    action: str
    text: str
    due: date
    project: str | None = None
    project_name: str | None = None
    side_name: str | None = Field(
        None, description="The side it is filed on directly, when it is in a side and in no project of it."
    )
    owners: list[OwnerNameView] = Field(default_factory=list)
    mine: bool = False


class TopPrioritiesView(BaseModel):
    """Top priorities (design 7.7): GET /api/today/priorities. `lines` are the most pressing first, `more` how many
    more rank beyond them (the settings give the number of lines), `blocked` how many open actions wait on a person, an
    action or a question that still blocks them, and `coming` the dated to-dos of the next days after the lines."""

    lines: list[PriorityLineView]
    more: int
    blocked: int
    coming: list[ComingView]


class WeekDueView(BaseModel):
    """A to-do due by the week's end."""

    action: str
    text: str
    due: date
    project: str | None = None
    project_name: str | None = None
    side_name: str | None = Field(
        None, description="The side it is filed on directly, when it is in a side and in no project of it."
    )
    owners: list[OwnerNameView] = Field(default_factory=list)
    mine: bool = False
    kind: Literal["due", "lead", "setup", "hold"] = "due"
    side: str | None = Field(
        None, description="The id of the side's top project it is on; none for neither (shown under every choice)."
    )
    views: list[str] = Field(
        default_factory=list,
        description="The ids of the views its project is in (design 6.32); empty when its project is in none. A view "
        "only changes what a screen shows.",
    )


class WeekWaitingView(BaseModel):
    """Someone waiting on the person: how many of their to-dos are promised or owed to them, and the earliest day."""

    person: str
    person_name: str
    count: int
    due: date | None = None
    side: str | None = Field(
        None,
        description="The side those to-dos are on. A person waiting on the person from several sides has a row for "
        "each side; the screen's side filter shows a row with none under every choice.",
    )
    views: list[str] = Field(
        default_factory=list,
        description="The ids of the views its project is in (design 6.32); empty when its project is in none. A view "
        "only changes what a screen shows.",
    )


class LearningNoticeView(BaseModel):
    """Whether the assistant is still learning from the person's older mail (a notice above Today's lines)."""

    active: bool = Field(
        description="True while the reading of older mail has work that isn't finished (held and waiting to carry on "
        "included), and on the day it finished, to say so; the notice goes by itself after that."
    )
    state: Literal["finding", "reading", "held", "done"] | None = Field(
        None,
        description="finding: older mail is still being found, so the total isn't known. reading: read of found. "
        "held: stopped, `reason` says why. done: older mail is read for its scope. None while not active.",
    )
    read: int = Field(0, description="Messages of older mail read so far.")
    of: int = Field(
        0, description="Messages of older mail found; 0 while the total isn't known (never a fraction then)."
    )
    reason: Literal["go", "limit", "pause", "retry", "restart", "blocked", "carry_on", "gave_up"] | None = Field(
        None, description="For held: why older mail isn't moving."
    )
    until: datetime | None = Field(None, description="For held: when it carries on by itself, when that is known.")
    why: str | None = Field(
        None,
        description="For held on the service: its kind of stop (throttled, outage or offline), the same word the "
        "account card tells.",
    )
    left: int = Field(
        0,
        description="Messages still to read, of the days now and of older mail: waiting, running or held by a wait "
        "that carries on by itself. The notice says done only when none is left.",
    )


class AcquisitionCounts(BaseModel):
    """Messages by where they stand."""

    found: int = Field(0, description="Messages found so far.")
    done: int = Field(0, description="Messages the assistant has finished reading.")
    waiting: int = Field(0, description="Messages waiting for the assistant's turn.")
    running: int = Field(0, description="Messages being read now.")
    held: int = Field(
        0, description="Messages held (waiting for the person's go, a spending limit, a paused account, a restart)."
    )
    failed: int = Field(0, description="Messages whose reading failed.")


class AcquisitionSource(BaseModel):
    """One source's reading progress."""

    source: str
    label: str
    reading: Literal["first_window", "reach", "look_back", "from_now", "none"] = Field(
        description="What is being read: the first window, the reach the person chose, a look further back, or only "
        "mail from now on."
    )
    days: int | None = Field(None, description="How many days back it reads, when known.")
    back_to: str | None = Field(None, description="The day it reaches back to, when known.")
    discovery: Literal["finding", "finished", "capped", "none"] = Field(
        description="Whether finding older mail is still going, is over, or stopped at the agreed cap."
    )
    first_window: AcquisitionCounts
    history: AcquisitionCounts
    held_reason: Literal["go", "limit", "pause", "retry", "restart", "blocked", "carry_on", "gave_up"] | None = None
    held_until: datetime | None = None
    phase: Literal["saved", "queued", "discovering", "reading", "held", "partial", "complete", "off"] = Field(
        "saved", description="The one phase every screen tells for this source."
    )
    why: str | None = Field(None, description="While held: why (see ReadingHoldView).")
    until: datetime | None = Field(None, description="While held: until when.")
    taken: int = Field(0, description="Items a stopped read of older mail kept.")
    about: int | None = Field(None, description="About how many items the read will take in, when known.")
    read_state: Literal["ok", "never", "stale", "failed", "offline", "throttled", "older_copy", "quiet"] = Field(
        description="How the source's reads stand: a source that can't be read is told apart from a quiet one."
    )
    last_read_at: datetime | None = None
    window: Literal["none", "partial", "complete"] = "none"
    window_finished_at: datetime | None = None


class AcquisitionHistory(BaseModel):
    counts: AcquisitionCounts
    finding: bool = Field(description="Older mail is still being found; the total isn't known yet.")
    active: bool = Field(description="Older mail has work that isn't finished.")
    complete: bool = Field(description="Older mail is read for its scope.")
    left: int = Field(0, description="Messages of the days now and of older mail still to read.")
    stopped_reason: Literal["go", "limit", "pause", "retry", "restart", "blocked", "carry_on", "gave_up"] | None = None
    stopped_until: datetime | None = None
    stopped_why: str | None = None
    finished_at: datetime | None = None


class AcquisitionNewMail(BaseModel):
    waiting: int = 0
    running: int = 0
    held: int = 0
    more: list[str] = Field(
        default_factory=list,
        description="The labels of the sources whose last read left new messages for the next: the newest are in and "
        "the rest is still being read.",
    )


class CheckProblem(BaseModel):
    """A source a check couldn't read: the kind, its label, why for a failed one, when it is tried again and when
    it was last read."""

    kind: Literal["failed", "offline", "throttled", "behind"] = Field(
        description="behind: the reading works, but the others were read long after it."
    )
    source: str
    why: ScreenText | None = None
    until: datetime | None = Field(None, description="When a source the service asked to wait on is tried again.")
    last_read: datetime | None = Field(None, description="When the source was last actually read; none if never.")


class LastCheckView(BaseModel):
    at: datetime = Field(description="When the mailboxes were last read, asked for or not.")
    new: int = Field(description="New items handed in, never counting older mail or mail the person sent.")
    changed: int
    removed: int
    older_found: int = Field(description="Older messages found by a first read, kept apart from new mail.")
    read: int = Field(description="Sources read.")
    failed: int
    offline: int
    throttled: int
    busy: int
    problems: list[CheckProblem] = Field(default_factory=list)


class AcquisitionView(BaseModel):
    """The one snapshot of reading progress (GET /api/today/acquisition), in messages. The header, the learning notice,
    the walkthrough's reading step and Came in all read it."""

    sources: list[AcquisitionSource]
    standing: ReadingStandingView
    first_window: AcquisitionCounts
    history: AcquisitionHistory
    new_mail: AcquisitionNewMail
    last_check: LastCheckView | None = None


class ThisWeekView(BaseModel):
    """This week (design 7.7): GET /api/today/week. From today (`first`) through the configured last working day
    (`last`): what is `due`, who is `waiting` on the person and the `meetings` to hold, across projects."""

    first: date
    last: date
    due: list[WeekDueView]
    waiting: list[WeekWaitingView]
    meetings: list[AgendaItemView]


# ---- the outward act and the publisher (design 6.12) -----------------------------------------------------------------


class ActRecipientView(BaseModel):
    """A recipient of an act as the person sees it before their yes: who, the address as it resolves now and, when they
    must be acknowledged, why (`new`, `outside`, `untrusted`, `flagged`, `limited`)."""

    key: str = Field(description="What the yes names this recipient by: the person's id, else the lowercased address.")
    person: str | None = Field(None, description="The known person's id; none for an address no known person holds.")
    name: str = Field(description="The person's name, or the address when no known person holds it.")
    address: str = Field(description="The address as it resolves now.")
    role: Literal["to", "cc"]
    reasons: list[Literal["new", "outside", "untrusted", "flagged", "limited"]] = Field(
        default_factory=list, description="Why they are called out; empty when nothing about them needs a look."
    )
    limited_by: str | None = Field(
        None, description="For `limited`, the title of the message whose limit they are outside of."
    )
    side_names: list[str] = Field(
        default_factory=list, description="The names of the sides the known person's record puts them on."
    )
    org_name: str | None = Field(None, description="The known person's organization, by name.")


class ActCodeView(BaseModel):
    """A password, a code or an account number an act holds, ticked before their yes: never the value."""

    key: str = Field(description="What the yes names it by.")
    name: str = Field(description="What it is called, in the person's own words where they gave it a name.")


class ActFailureView(BaseModel):
    kind: Literal["auth", "refused", "outage", "offline", "no_folder"] = Field(
        description="How it failed; no_folder: the mailbox has no folder to archive to, or the one set is gone."
    )
    reason: str
    unclear: bool = Field(False, description="For one asked back: it may have come back all the same.")
    at: datetime


class ActPickFolderView(BaseModel):
    """Where the archive folder of a refused Archive is picked from: the mail source whose folders
    GET /api/watch/{source}/folders lists, the folder the messages are in (never one to archive to), and the archive
    folder set now, if any."""

    source: str
    reading: str
    chosen: str | None = None


class ActArchiveFolderIn(BaseModel):
    """POST /api/acts/{id}/archive-folder: the folder picked for a refused Archive and the fingerprint the screen
    showed. The pick is the person's yes on this act, with that folder."""

    model_config = ConfigDict(extra="forbid")

    folder: str = Field(min_length=1, description="A folder of the mailbox, as its list names it.")
    fingerprint: str
    acknowledged: list[str] = Field(
        default_factory=list, description="The keys of the passwords and codes the act holds that the person ticked."
    )


class ActAboutView(BaseModel):
    """One thing an act is about, labeled for the screen: a saved message by its sender, subject and date, or a
    calendar entry by its title and time."""

    id: str = Field(description="The id of the saved message or calendar entry.")
    kind: Literal["message", "event", "missing"] = Field(
        description="message: a saved message; event: a calendar entry; missing: the record is gone."
    )
    title: str = Field(description="The message's subject or the event's title; empty when the record is gone.")
    sender: str | None = Field(None, description="For a message, who it is from, as the source said.")
    when: str | None = Field(None, description="For a message the day it arrived; for an event its start.")
    end: str | None = Field(None, description="For an event, when it ends.")


class ActChangeView(BaseModel):
    """One thing in a stale act that is different now from what the person's yes was given on: the part of the yes it
    belongs to, the field, and the text then and now (none when it wasn't there)."""

    part: Literal["content", "target", "about", "account", "channel", "template"]
    field: str = Field(
        description="The name of a content part, `to` or `cc` for recipients, a target field (calendar, when, folder, "
        "start, end, title...), or the id of the thing the act is about."
    )
    name: str | None = Field(None, description="For a thing the act is about, what it is called.")
    before: str | None = Field(None, description="What it said when the person said yes; none when it wasn't there.")
    after: str | None = Field(None, description="What it says now; none when it is gone.")


class ActSideView(BaseModel):
    """A side an act uses information from, by the person's own name for it."""

    id: str
    name: str


class ActView(BaseModel):
    """One outward act: its exact content and target, its state, the fingerprint a yes would cover and the recipients
    called out."""

    id: str
    version: int
    channel: str
    channel_label: str = Field(description="What the channel is called, or its name when its add-on isn't running.")
    kind: Literal["message", "mailbox", "calendar", "file"]
    action: str = Field(
        description="What it does: send, reply, reply_all, forward, archive, move, label, mark_read, create, cancel, "
        "answer or write."
    )
    about: list[ActAboutView] = Field(
        default_factory=list, description="What it is about: the saved messages a mailbox act changes, or the event."
    )
    account: str | None = Field(None, description="The account that carries it, as its id.")
    account_label: str | None = Field(None, description="What that account is called on screen.")
    acting: bool = Field(False, description="Whether the person switched acting on for that account.")
    reply_from: str | None = Field(
        None,
        description="For a reply that goes to another address than the one its message is from: where it is from.",
    )
    reply_address: str | None = Field(
        None, description="With `reply_from`: the address the message asks for replies at, which this one goes to."
    )
    left_out: list[str] = Field(
        default_factory=list,
        description="For a reply to everyone: who on the message it doesn't go to, as their address can't be read, "
        "each as the message wrote them.",
    )
    copied_because: Literal["acting_off"] | None = Field(
        None, description="Why Copy carries it instead of the channel the draft named: acting is off for its account."
    )
    intended_channel: str | None = Field(None, description="The channel the draft named, when Copy carries it instead.")
    label: str | None = Field(None, description="The label a mailbox act applies.")
    start: str | None = None
    end: str | None = None
    title: str | None = Field(None, description="What an event is called.")
    alarm_minutes: int | None = None
    answer: Literal["accepted", "tentative", "declined", "propose"] | None = None
    proposed_start: str | None = None
    proposed_end: str | None = None
    undoable: bool = Field(
        False,
        description="A sent act the person can take back: its channel can, and what it did is the kind that can be "
        "undone.",
    )
    goes_at: datetime | None = Field(
        None,
        description="For a reminder by mail the person's standing yes covers: when it goes by itself. No yes is asked "
        "for then.",
    )
    undone_at: datetime | None = None
    undo_failure: ActFailureView | None = Field(
        None, description="Why the channel could not take it back; the act stays sent."
    )
    uncertain_reason: str | None = Field(
        None,
        description="For an uncertain act its channel began and could not finish: how far it got, in plain words.",
    )
    status: Literal["draft", "approved", "sending", "sent", "failed", "uncertain", "stale", "withdrawn", "undone"]
    parts: dict[str, str] = Field(description="The content exactly as it will go, by part.")
    recipients: list[ActRecipientView] = Field(default_factory=list)
    codes: list[ActCodeView] = Field(
        default_factory=list,
        description="The passwords, codes and account numbers its content, title, place or notes hold, each to be "
        "ticked before a yes. Empty once it went out or was taken back.",
    )
    calendar: str | None = None
    when: str | None = None
    folder: str | None = Field(
        None,
        description="The folder a move puts the messages in, as the channel is handed it (an id, or the typed name).",
    )
    folder_name: str | None = Field(
        None, description="What the person saw the picked folder called, when it differs from `folder`; show this."
    )
    label_name: str | None = Field(
        None, description="What the person saw the picked label called, when it differs from `label`; show this."
    )
    template: str | None = Field(None, description="The name of the template the content was rendered from.")
    fingerprint: str = Field(
        description="What a yes would cover now; approving names it, and a different one is refused."
    )
    approved_by: str | None = Field(None, description="The id of the person whose yes stands.")
    approved_at: datetime | None = None
    withheld: str | None = Field(
        None, description="Why the content isn't offered to approve or send: a part credits the assistant."
    )
    credited_name: str | None = Field(
        None,
        description="The name the content credits as the assistant, when it is held for that: the person can reword it "
        "or say the name is a person, which adds them to People.",
    )
    mention: str | None = Field(
        None,
        description="A warning shown with the content when a part mentions a name the assistant goes by without "
        "attributing anything to it (it may be someone else's name); the content can still be approved and sent.",
    )
    week: str | None = Field(None, description="The week's record it is the message of, when it is the week's message.")
    waits: Literal["same", "changed", "yours"] | None = Field(
        None,
        description="In the answer to POST /api/acts only: the act already waited, so none was made. same: it is as it "
        "was. changed: it now has the words asked for, or goes the way its account allows now, and needs its yes "
        "again. yours: other words were asked for, and it keeps the ones the person wrote there.",
    )
    changeset: str | None = Field(None, description="With `waits` changed: the change, which Undo takes back.")
    secret_left_out: bool | None = Field(
        None,
        description="Whether a password, a code or an account number was left out of the draft, said beside it.",
    )
    failure: ActFailureView | None = None
    pick_folder: ActPickFolderView | None = Field(
        None, description="For an Archive that failed for want of a folder: where the person picks one."
    )
    why: list[str] = Field(default_factory=list, description="Codes for why it is stale or uncertain.")
    changes: list[ActChangeView] = Field(
        default_factory=list,
        description="For a stale act: each thing that is different now from what the yes was given on, with both "
        "texts. Empty when it isn't stale or the yes was given before the exact content was kept.",
    )
    changes_known: bool = Field(
        False, description="Whether the exact content the yes was given on is kept, so `changes` is the whole answer."
    )
    approved_before_by: str | None = Field(None, description="For a stale act, whose yes stopped covering it.")
    approved_before_at: datetime | None = Field(None, description="For a stale act, when that yes was given.")
    service_id: str | None = None
    sent_at: datetime | None = None
    sent_by: Literal["publisher", "person"] | None = None
    made_by: Literal["assistant", "person", "reminders", "notices"]
    sensitivity: Literal["open", "internal", "restricted"]
    uses_sides: list[ActSideView] = Field(
        default_factory=list,
        description="The sides other than its own that the act uses information from, each by the person's own name "
        "for it. They need the person's tick (`POST /api/acts/{id}/allow-sides`) before a yes is accepted.",
    )
    uses_unknown_side: bool | None = Field(
        None,
        description="Whether the act may use information from a side that could not be told; the tick covers that too.",
    )
    sides_allowed: bool | None = Field(
        None,
        description="Whether the person's tick stands for the act as it is now. False for an act that uses nothing "
        "from another side as well, which needs none.",
    )
    side: str | None = Field(None, description="The side the act is for (its own: the side it is about), by id.")
    side_name: str | None = Field(None, description="The act's own side, by name.")
    attachments: list[str] = Field(
        default_factory=list,
        description="The names of the files it carries. An outward act carries none today, so the review says so "
        "plainly; a channel that carries files names them here.",
    )


class ActListView(BaseModel):
    """GET /api/acts: the acts, newest first, optionally of some states and at most `limit`."""

    acts: list[ActView]


class ActDraftIn(BaseModel):
    """POST /api/acts: the person drafts an act (a reply, a change to their mail, an answer to an invitation) on a saved
    message or a calendar entry. `kind` and `action` say what it does and `about` what it is about; `account` is left
    out to use the account the message or entry came in on. A reply or reply all with no `recipients` goes to the
    message's sender (reply all: and everyone else on it but the person). The channel is the one that serves the
    account; when acting is off for the account, Copy carries it and the answer says so (`copied_because`)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["message", "mailbox", "calendar"]
    action: str | None = Field(
        None, description="What it does: reply, reply_all, forward or send; archive, move, label or mark_read; answer."
    )
    account: str | None = Field(None, description="The account that carries it, as GET /api/acts/options names it.")
    about: list[str] = Field(
        default_factory=list, description="The saved messages a mailbox act changes, or the entry."
    )
    in_reply_to: str | None = Field(None, description="The saved message a reply, reply all or forward is about.")
    week: str | None = Field(
        None,
        description="For the Monday briefing's message: the week's record it is for. A week whose message waits "
        "already answers with the one that waits instead of drafting another.",
    )
    recipients: list[ActRecipientIn] = Field(default_factory=list, description="Who a message goes to.")
    secret_left_out: bool | None = Field(
        None,
        description="Whether a password, a code or an account number was left out of the draft, said beside it.",
    )
    parts: dict[str, str] = Field(default_factory=dict, description="The content by part, for a message.")
    over: bool | None = Field(
        None, description="Whether these words replace ones the person wrote in the message that already waits."
    )
    folder: str | None = Field(None, description="The folder a move puts the messages in.")
    label: str | None = Field(None, description="The label a label act puts on the messages.")
    answer: Literal["accepted", "tentative", "declined", "propose"] | None = Field(
        None, description="How an invitation is answered."
    )
    proposed_start: str | None = Field(None, description="The start a proposed new time suggests, as ISO 8601 text.")
    proposed_end: str | None = Field(None, description="The end a proposed new time suggests, as ISO 8601 text.")
    calendar: str | None = Field(
        None,
        description="The calendar a new event goes on; left out for the account's own calendar.",
    )
    when: str | None = Field(None, description="The day or time of a new event, when it has no start and end.")
    start: str | None = Field(
        None, description="When a new event starts, or the new start of one that is moved, as ISO 8601 text."
    )
    end: str | None = Field(
        None, description="When a new event ends, or the new end of one that is moved, as ISO 8601 text."
    )
    title: str | None = Field(None, description="What a new event is called.")
    alarm_minutes: int | None = Field(None, ge=0, le=40320, description="Minutes before the start an alarm rings.")


class EventMoveIn(BaseModel):
    """POST /api/events/{id}/move: the new start, and the new end if the entry has one, of an entry the app keeps
    itself, with the version of the entry the person read."""

    start: str = Field(min_length=1, description="The new start, as ISO 8601 text.")
    end: str | None = Field(None, description="The new end, as ISO 8601 text; left out for an entry with no end.")
    read_version: int = Field(ge=1, description="The version of the entry that was read; the move waits on it.")
    occurrence: str | None = Field(
        None,
        description="For an entry that repeats: the date to move alone, as `occurrence` of its entry on the schedule "
        "gives it. Left out, the entry itself moves, and with it every date.",
    )
    opened: str | None = Field(
        None,
        description="For an entry that repeats and moves as a whole: the date the person moved, as `occurrence` of its "
        "entry on the schedule gives it, with `start` as that date's new time. Every other date moves as far.",
    )


class EventCancelIn(BaseModel):
    """POST /api/events/{id}/cancel: remove an entry the app keeps itself, resting on the version the person read."""

    read_version: int = Field(ge=1, description="The version of the entry that was read; the removal waits on it.")
    occurrence: str | None = Field(
        None,
        description="For an entry that repeats: the date to call off alone, as `occurrence` of its entry on the "
        "schedule gives it. Left out, the entry is removed, and with it every date.",
    )


class EventNewDateIn(BaseModel):
    """POST /api/events/{id}/new-date: give a called-off entry the app keeps itself a new time. It is on again, and the
    to-dos tied to it come off hold with the new day, as one change with Undo."""

    start: str = Field(description="The new start: a day or a date-time, in ISO 8601 text.")
    end: str | None = Field(None, description="The new end, in the same form; left out for none.")


class EventDropIn(BaseModel):
    """POST /api/events/{id}/drop: drop a called-off entry, with the reason in the person's words."""

    reason: str = Field(min_length=1, max_length=500, description="Why it is dropped, in the person's words.")


class EventChanged(BaseModel):
    """What moving or cancelling the person's own entry came to: the `changeset` (Undo is POST
    /api/changesets/{changeset}/undo), or none and `refused` saying in a kind why it was not done: `changed` (the entry
    changed since it was read) or `referred_to` (another record still needs it). The screen words the kind."""

    changeset: str | None = None
    refused: Literal["changed", "referred_to"] | None = None


class ActOptionsView(BaseModel):
    """GET /api/acts/options: what the person can do about one saved message, calendar entry or reply owed. The
    `account` it came in on (none when it came in another way) and whether acting is on for it; `can_act` is true when
    the account carries the act itself, after the person's yes, rather than by Copy."""

    record: str = Field(
        description="The saved message or calendar entry it is about (for a reply owed, the message that asked); "
        "the id asked when there is none."
    )
    kind: Literal["message", "event", "missing"]
    account: str | None = None
    account_label: str | None = None
    acting: bool = False
    can_act: bool = Field(False, description="Acting is on and the account's channel does what is offered.")
    channel_label: str | None = Field(None, description="What carries it for the account, when one serves it.")
    actions: list[str] = Field(
        default_factory=list,
        description="The actions on a message: reply, reply_all and forward (Copy carries them when nothing else can), "
        "and the changes to the mail the account's channel does: archive, move, label and mark_read.",
    )
    answers: list[Literal["accepted", "tentative", "declined", "propose"]] = Field(
        default_factory=list, description="How a calendar entry's invitation can be answered through this account."
    )
    propose_refusal: str | None = Field(
        None, description="Why proposing another time isn't offered, when it isn't and an answer is."
    )
    event_actions: list[Literal["move", "cancel"]] = Field(
        default_factory=list,
        description="What the person can do to an event that is theirs on a connected calendar (not an invitation "
        "from someone else, not called off), when acting is on for its account and its channel declares it.",
    )
    event_own: bool = Field(
        False,
        description="The calendar entry is one the app keeps itself, not read from a connected calendar: the person "
        "moves or cancels it directly (POST /api/events/{id}/move and /cancel), with Undo.",
    )
    event_why: Literal["acting_off", "app_only"] | None = Field(
        None,
        description="For the person's own event on a connected calendar that can't be moved or cancelled through its "
        "account: acting is turned off for the account (`acting_off`), or its service does neither (`app_only`, the "
        "person changes it in their calendar app). None when the actions are offered or nothing can be said.",
    )
    folder_source: str | None = Field(
        None, description="The mail source whose folders GET /api/watch/{source}/folders lists, for Move to."
    )
    from_automated: bool = Field(
        False,
        description="The message is from an automatic sender (its address starts with a word of "
        "`watch.automated_mail.senders`), so a reply is no more likely than any other act and is not the page's "
        "main one.",
    )
    folders_listed: bool = Field(
        False,
        description="Whether Move to has a list of the account's folders to pick from. False for an account whose "
        "service can't be asked for its folders (an add-on's sign-in), where Move to is offered with the folder named "
        "by the person and the screen says plainly that the account doesn't list its folders. True when "
        "`folder_source` names a plain mailbox's source, or `folders_account` an account whose channel lists its "
        "folders and labels.",
    )
    folders_account: str | None = Field(
        None,
        description="The account whose channel lists its folders and labels "
        "(GET /api/acts/accounts/{account}/folders), for Move to and Label; none for a plain mailbox "
        "(see `folder_source`) and for an account whose channel can't.",
    )


class ActBatchIn(BaseModel):
    """POST /api/acts/batch: the person drafts one change to their mail for several saved messages at once, selected
    from a list of saved mail. Each message gets its own act, on the account it came in on, all drafted in one change
    that Undo takes back together; nothing is carried out until the person's one yes (POST /api/acts/batch/send)."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["archive", "move", "label", "mark_read"]
    about: list[str] = Field(min_length=1, description="The saved messages selected.")
    folder: str | None = Field(None, description="The folder a move puts the messages in.")
    label: str | None = Field(None, description="The label a label act puts on the messages.")


class ActBatchSkipped(BaseModel):
    """A selected message no act was drafted for, and why (the screen words it)."""

    record: str
    title: str = ""
    why: Literal["gone", "no_account", "acting_off", "cannot"] = Field(
        description="gone: the message isn't saved any more; no_account: it didn't come in through an account that can "
        "act on it; acting_off: the person hasn't let the assistant act on its account; cannot: the account's service "
        "doesn't do this."
    )
    account_label: str | None = Field(None, description="For acting_off and cannot: the account's name on screen.")


class ActBatchView(BaseModel):
    """The acts drafted for a selection, one for each message that could be acted on, and those that could not."""

    acts: list[ActView]
    skipped: list[ActBatchSkipped] = Field(default_factory=list)
    changeset: str | None = Field(None, description="The one change that drafted them all; Undo takes it back.")


class ActBatchOptionsView(BaseModel):
    """GET /api/acts/batch-options: what Move to can offer for a selection of saved messages: the one account they all
    came in on, and whether it lists its folders. Messages from several accounts get no folder list, because a folder
    belongs to one account."""

    account: str | None = Field(None, description="The one account every selected message came in on; none otherwise.")
    account_label: str | None = None
    several_accounts: bool = Field(False, description="The messages came in on more than one account.")
    folder_source: str | None = Field(None, description="The mail source whose folders can be listed, for Move to.")
    folders_listed: bool = False
    folders_account: str | None = Field(
        None,
        description="The account whose channel lists its folders and labels "
        "(GET /api/acts/accounts/{account}/folders); none for a plain mailbox "
        "(see `folder_source`) and for an account whose channel can't.",
    )


class ActSendOptionsView(BaseModel):
    """GET /api/acts/send-options: whether a new message the person writes can be carried out after their yes, and by
    which account: the one their latest act named when acting is on for it and its channel sends messages, else the
    only account that can. With more than one candidate and none chosen, or none, `can_act` is false and Copy carries
    the message; no account is picked by default."""

    can_act: bool = False
    account: str | None = None
    account_label: str | None = None


class ActAccountView(BaseModel):
    """An account an act can go through, and whether the person let the assistant act on it after their yes."""

    id: str = Field(description="As `watch.acting` and an act name it.")
    label: str
    acting: bool
    sign_in: str | None = Field(
        None,
        description="The sign-in it belongs to (POST /api/sign-ins/{name}/start with `acting`); none for a mailbox.",
    )
    can_act: bool = Field(True, description="Its service has acting access to ask for (a mailbox always can).")


class ActAccountsView(BaseModel):
    """GET /api/acts/accounts."""

    accounts: list[ActAccountView]


class AccountFolderView(BaseModel):
    """One folder or label an account has."""

    id: str = Field(description="What the act is given when the person picks it (the act's `folder` or `label`).")
    name: str = Field(description="What the person sees; a nested folder's whole path.")
    kind: Literal["folder", "label"] = Field(description="Move to offers folders and Label offers labels.")


class AccountFoldersView(BaseModel):
    """GET /api/acts/accounts/{account}/folders: the folders and labels the account's channel lists, for Move to and
    Label. `listed` is false when the account's channel can't list them (the person types the name). `reason` says why
    a channel that can list gave none: auth (sign in again), refused, outage, offline, or unavailable (it raised, took
    too long or answered badly); the screen words it, never the service."""

    listed: bool = False
    folders: list[AccountFolderView] = Field(default_factory=list)
    reason: Literal["auth", "refused", "outage", "offline", "unavailable"] | None = None


class ActCalendarOptionsView(BaseModel):
    """GET /api/acts/calendar-options: the connected calendar accounts a new event can be put on after the person's
    yes: acting is on for the account and its channel declares `calendar: create`. Empty when none can."""

    accounts: list[ActAccountView]


class FreeSlotView(BaseModel):
    """A free time to propose: as long as the invitation, starting a gap in the working week."""

    start: str
    end: str


class FreeSlotsView(BaseModel):
    """GET /api/acts/free-slots: the free times to offer for another time, earliest first."""

    slots: list[FreeSlotView]


class ActApproveIn(BaseModel):
    """The person's yes: the fingerprint their screen showed, and the keys of the recipients called out and of the
    passwords and codes the act holds that they ticked."""

    fingerprint: str
    acknowledged: list[str] = Field(default_factory=list)


class ActAllowSidesIn(BaseModel):
    """The person's tick on the information an act uses from other sides: `allow` true allows exactly the sides it
    shows, false takes the tick back. `fingerprint` is the one the person's screen showed: an act that is different now
    is refused and nothing is recorded."""

    allow: bool = True
    fingerprint: str | None = None


class ActEditIn(BaseModel):
    """The person's change to a draft: the version of the act they were looking at, and what should be different, any of
    each named part as it should read now, everyone it should go to (replacing the list there), and the account that
    sends it. It clears any yes, so the act needs a new one."""

    model_config = ConfigDict(extra="forbid")

    read_version: int = Field(ge=1)
    parts: dict[str, str] | None = None
    recipients: list[ActRecipientIn] | None = Field(None, description="Everyone a message goes to, to and copied.")
    account: str | None = Field(None, description="The account that sends a message, from GET /api/acts/{id}/accounts.")

    @model_validator(mode="after")
    def _changes_something(self) -> ActEditIn:
        if self.parts is None and self.recipients is None and self.account is None:
            raise ValueError("name what to change")
        return self


class ActYesOne(ActApproveIn):
    """The person's yes on one of several acts at once: which act, with the fingerprint their screen showed."""

    id: str


class DropNoteDone(BaseModel):
    """POST /api/changesets/{id}/ops/{index}/release-with-note: the held drop was applied and a note was drafted for
    each person who had been told. `changesets` are every change made, which Undo takes back together; `acts` are
    the drafts, each waiting for the person's yes on its exact content."""

    changesets: list[str]
    acts: list[str]
    notes: DropNotesView | None = Field(
        None, description="Who a note was drafted to and who has no address on file; none when nobody had been told."
    )


class ActSettleIn(BaseModel):
    """The person's answer for an act the app can't confirm went out, or one they carried out themselves: `sent` (it
    was sent) or `again` (send it again)."""

    answer: Literal["sent", "again"]


class RepliesEndedView(BaseModel):
    """The to-dos that asked for a reply just sent, or on its way: done once it has gone."""

    count: int
    changeset: str | None = Field(
        None, description="The change that marked them done, which Undo takes; none while the reply hasn't gone."
    )


class ActResultView(BaseModel):
    """What happened to an act after the person's choice: its state now and, for a failure, the channel's reason."""

    id: str
    status: Literal["draft", "approved", "sending", "sent", "failed", "uncertain", "stale", "withdrawn", "undone"]
    reason: str | None = None
    changeset: str | None = Field(None, description="The change the person's own choice made, which Undo takes.")
    waiting: bool = Field(False, description="It still waits for its turn among several; `status` is where it is now.")
    unclear: bool = Field(
        False,
        description="Its service gave no clear answer: it may or may not have gone, or, for one taken back, come back. "
        "It has had its turn, and is never counted with those that didn't go.",
    )
    undoable: bool = Field(False, description="Among several: it went out, and its channel can take it back.")
    replies: RepliesEndedView | None = Field(
        None, description="For a reply sent, or on its way: the to-dos that asked for it, none when nothing was owed."
    )


class ActBatchYesIn(BaseModel):
    """POST /api/acts/batch/send: the person's one yes on several acts, each with the fingerprint their screen
    showed."""

    model_config = ConfigDict(extra="forbid")

    acts: list[ActYesOne] = Field(min_length=1)


class ActBatchUndoIn(BaseModel):
    """POST /api/acts/batch/undo: the person takes back several sent acts at once."""

    model_config = ConfigDict(extra="forbid")

    acts: list[str] = Field(min_length=1)


class ActBatchResultView(BaseModel):
    """What the person's one yes on several acts, or taking several back, has done so far, act by act: each one's state
    now and, for one that didn't go as asked, why. The acts are carried out one after another in the background; the
    page reads GET /api/acts/batch/progress until `finished`."""

    results: list[ActResultView]
    done: int = Field(description="How many have had their turn.")
    finished: bool = Field(description="Every one has had its turn.")


class ReminderTextView(BaseModel):
    """A reminder as it will say it: the mail's subject and body, and an event's title."""

    subject: str
    body: str
    event_title: str


class ReminderExampleView(BaseModel):
    """The reminder template's own example in both forms: the to-do's words (`item`), and the plain form that carries
    none of them (`plain`)."""

    item: ReminderTextView
    plain: ReminderTextView


class ReminderAccountView(BaseModel):
    """An account that can act and can carry a reminder: as a mail (`mail`), as an event on its own calendar
    (`calendar`), or both."""

    id: str
    label: str
    mail: bool
    calendar: bool


class StandingYesView(BaseModel):
    """The person's standing yes for reminders as it stands: what it covers and the reasons, if any, it has gone stale
    (`template`, `acting`, `address`, `person`, `channel`)."""

    id: str
    form: Literal["mail", "calendar"]
    account: str
    account_label: str | None = None
    given_at: datetime
    template_version: str
    stale: list[str] = Field(default_factory=list)


class ReminderWhereView(BaseModel):
    """Where reminders reach the person when the app isn't open (design 6.12): the choice (`where`, with its `account`
    for the two that need one), the standing yes that lets them go without asking, why the choice can't work now
    (`stale`, the yes's reasons or `acting` when the chosen account can't act), the accounts to pick from, the reminder
    as it would go (`example`) and the version of the template that wording is from."""

    where: Literal["nowhere", "app", "calendar", "mail"]
    account: str | None = None
    account_label: str | None = None
    standing: StandingYesView | None = None
    stale: list[str] = Field(default_factory=list)
    accounts: list[ReminderAccountView] = Field(default_factory=list)
    missing: dict[str, Literal["no_account", "acting_off", "no_channel"]] = Field(
        default_factory=dict,
        description="For `mail` and `calendar` when no account can carry that form, what is really missing: no account "
        "that has one signed in or connected (`no_account`; a plain mailbox has no calendar), an account that could "
        "carry it but isn't switched on to act (`acting_off`, the accounts in `switch_on`), or accounts whose add-on "
        "can't carry it, switched on or not (`no_channel`). Absent for a form some account carries.",
    )
    switch_on: list[ReminderAccountView] = Field(
        default_factory=list,
        description="The accounts not switched on to act that could carry a reminder once they are, with the forms "
        "each would carry. The screen offers a switch only for these.",
    )
    template_version: str
    example: ReminderExampleView
    look_ahead_hours: int


class StandingYesIn(BaseModel):
    """The person's yes: the form and account they chose, and the version of the reminder template they saw."""

    model_config = ConfigDict(extra="forbid")

    form: Literal["mail", "calendar"]
    account: str = Field(min_length=1)
    template_version: str = Field(min_length=1)


class BriefDateView(BaseModel):
    """A date and, unless it is a whole day, the time of day on the person's own clock."""

    day: date | None = None
    at: str | None = None


class BriefLineView(BaseModel):
    """One thing in a section of the morning brief, the evening wrap-up or the Monday briefing (design 6.32). The screen
    words it from its `kind`, with `change` or `state` when the kind has variants. `queue` is the key of the Today line
    the person opens (the lines that wait for their yes), `link` the record it opens. `ready` says a message is already
    drafted for it, and `you` that the person themselves owns it or did it. An `on_today` line is a count of what Today
    already has lines for (`change` need, late, due or clash; `count` of them) that opens the first of those lines
    (`queue`): the brief never lists a line Today has. A `carried_late` line counts (`count`) the to-dos of
    the person (`person`) that were late before today, and opens the to-dos list on them."""

    key: str
    kind: str
    text: str | None = None
    person: str | None = None
    person_name: str | None = None
    other: str | None = None
    detail: str | None = None
    change: str | None = None
    state: str | None = None
    day: date | None = None
    at: str | None = Field(None, description="A time of day on the person's own clock, such as 14:30.")
    from_day: date | None = None
    from_at: str | None = None
    days: int | None = None
    minutes: int | None = None
    needed_minutes: int | None = Field(
        None,
        description="For the capacity line: the effort, in minutes, of the to-dos due today or late. For a clash with "
        "too little travel time: the minutes the travel between the two meetings needs.",
    )
    place: str | None = Field(None, description="For a clash with too little travel time: where the first meeting is.")
    other_place: str | None = Field(
        None, description="For a clash with too little travel time: where the second meeting is."
    )
    when: datetime | None = Field(
        None, description="For a reminder offer: the moment the reminder would be set for, on the person's own clock."
    )
    count: int | None = None
    queue: str | None = None
    link: RecordRef | None = None
    ready: bool = False
    you: bool = False
    on_today_line: bool = Field(
        False, description="Today already has a line for this one (a late or due-today to-do, say); it is marked."
    )
    quieted: str | None = Field(
        None,
        description="For a line kept for the brief because the person chose to quiet its kind of suggestion: that "
        "kind. "
        "Show on Today again is POST /api/attention/{kind}/show, and Undo is POST /api/attention/{kind}/quiet.",
    )
    subjects: list[str] = Field(
        default_factory=list,
        description="For the count of what needs the person (`on_today`, change `need`): what each of those things is "
        "about, in its own words, so the line says what they are and not only how many.",
    )
    also: list[BriefDateView] = Field(
        default_factory=list,
        description="For a meeting that repeats on several days of the week, the first date on each of the others.",
    )
    side: str | None = Field(
        None,
        description="The id of the side's top project the record it opens is on; none for neither. The screen's side "
        "filter shows a line with none under every choice.",
    )
    statement: Literal["confirmed", "consequence", "proposed", "done"] = Field(
        "confirmed",
        description="What kind of statement the line makes: a `confirmed` fact with its source, a `consequence` worked "
        "out by rules from two records, a `proposed` draft or held change waiting for the person, or `done` applied "
        "work with its receipt (`link`).",
    )
    related: list[BriefLineView] = Field(
        default_factory=list,
        description="Lines that explain this one: what follows from a change (kind `consequence`, `change` says "
        "which), what is open with the people at a meeting to prepare for (kind `commitment`), or the evidence that "
        "calls a claim into question (kind `evidence`, with its `link`, `day` and `when`).",
    )
    todo: str | None = Field(
        None, description="The id of the to-do the line is about, when `link` opens something else or there is none."
    )
    closed: bool = Field(
        False,
        description="The to-do this line tells something about is done or dropped by now. Such a line doesn't count "
        "toward the most a section shows, and Today's card leaves it out.",
    )
    promised: bool | None = Field(
        None,
        description="For a commitment line: whether somebody said they would do it. False when it was only asked for, "
        "so the line says whom it is for and not that it was promised.",
    )


class BriefSectionView(BaseModel):
    """A heading and its lines; `more` is how many more there are than the most a section shows."""

    key: str
    lines: list[BriefLineView]
    more: int = 0


class BriefGoalChange(BaseModel):
    """What became of the to-do or calendar entry a goal came from, since the goal was offered."""

    state: Literal["done", "dropped", "moved"]
    day: date | None = Field(None, description="For one that moved: the day it has now.")


class BriefGoalsView(BaseModel):
    """The goals for the week from `first` to `last`: the `confirmed` ones the person gave, else the ones `proposed`
    by the assistant's offer (never by a rule over what is due). Between `fewest` and `most` are kept when confirmed."""

    first: date
    last: date
    confirmed: bool
    goals: list[str]
    proposed: list[str]
    fewest: int
    most: int
    proposed_sides: list[str | None] = []
    offer: Literal["offered", "empty", "over", "working", "needs_go", "none"] = Field(
        "none",
        description="Where the assistant's offer of goals stands: `offered` (`proposed` holds it), `empty` (it read "
        "the week and offered none), `over` (all it offered is finished, dropped or moved since), "
        "`working`, `needs_go` (held for the person's go, about `offer_estimate_usd`) or "
        "`none`.",
    )
    changed: dict[str, BriefGoalChange] = Field(
        default_factory=dict,
        description="For each goal whose to-do or calendar entry changed since it was offered, by the goal's words: "
        "it was finished, is no longer needed, or has another day.",
    )
    offer_estimate_usd: float | None = None
    can_offer: bool = Field(False, description="Whether the person may ask the assistant to offer goals now.")
    editable: bool = Field(
        True,
        description="Whether the goals may be confirmed or changed from this brief. False in one side's brief, which "
        "holds only that side's part of the week's list; confirming replaces the whole list.",
    )


class BriefChoiceView(OwnerNameView):
    """Someone the person can pick as the one they report to: a person on the job, with the part they have there."""

    role: str | None = Field(None, description="Their part at the job, in the person's words, when they gave one.")


class BriefMessageView(BaseModel):
    """Where the message to whoever the person reports to stands: `none` (not asked for), `working` (with the
    assistant), `needs_go` (held for the person's go, about `estimate_usd`), `draft` (a draft waits, not yet reviewed:
    its `text`), `kept` (the person copied it), `stopped` (the draft last asked for didn't come: `why`, and it can be
    asked for again), `waiting` (drafted to go out and not gone for certain: `act`, with `act_status`), `sent` (it
    went out, at `sent_at`) or `ask` (nobody is marked as someone the person reports to, and they haven't said nobody:
    `choices` are the people to pick from). `to` are the people it is for."""

    state: Literal["none", "working", "needs_go", "draft", "kept", "stopped", "waiting", "sent", "ask"]
    to: list[OwnerNameView]
    choices: list[BriefChoiceView] = Field(
        default_factory=list,
        description="For `ask`: the people on the job the person can pick as the one they report to.",
    )
    text: str | None = None
    week: str | None = Field(
        None, description="The week's record: what the act drafted from this message names (`POST /api/acts`, `week`)."
    )
    act: str | None = Field(None, description="For `waiting` and `sent`: the message as it waits or went out.")
    act_status: Literal["draft", "approved", "sending", "stale", "failed", "uncertain"] | None = Field(
        None,
        description="For `waiting`: where the message stands on its way out: waiting for the yes, approved and not "
        "gone yet, being sent, changed after the yes, not sent, or impossible to confirm.",
    )
    why: str | None = Field(
        None,
        description="For `stopped`, and for a waiting message that didn't go or couldn't be confirmed: the reason.",
    )
    secret_left_out: bool | None = Field(
        None,
        description="Whether a password, a code or an account number was left out of the draft, said beside it.",
    )
    sent_at: datetime | None = Field(None, description="For `sent`: when it went out.")
    estimate_usd: float | None = None
    left_out_goals: int | None = Field(
        None,
        description="For `draft`: how many of the week's confirmed goals the draft leaves out because nothing places "
        "them on a side (the person typed them), so the person can add them by hand.",
    )


class BriefSourceCoverageView(BaseModel):
    """One source that could change the day's brief: how it stands and when it was last successfully checked."""

    source: str
    label: str
    status: Literal["current", "stale", "waiting", "processing", "partial", "failed", "needs_action"]
    last_checked_at: datetime | None = Field(
        None,
        description="When the source was last successfully checked; none when it never was. Never the time the "
        "brief was put together.",
    )
    why: str | None = Field(
        None,
        description="While waiting or needing action: why (a hold's reason, or check_throttled, check_offline or "
        "check_failed).",
    )
    until: datetime | None = Field(None, description="While waiting: when it is tried again.")
    item: str | None = Field(
        None, description="The request or AI account the person opens, when the source needs action."
    )
    unprocessed: int = Field(0, description="How many relevant items read from it are not yet processed.")
    tied_older: int = Field(
        0,
        description="Of them, older items already read that a record link ties to one of today's meetings or "
        "commitments (older mail with no such link is never counted).",
    )


class BriefCoverageView(BaseModel):
    """What a brief rests on: readiness for the day, from the verified acquisition state (never a second reading of
    the sources). Only what could change this day's briefing counts: older mail's reading and a calendar with no entry
    today are never a gap."""

    state: Literal["ready", "preparing", "none"] = Field(
        description="`ready`: every relevant source is current and nothing relevant waits. `preparing`: see `gaps`; "
        "the sections still show the last usable evidence, and the brief is never quiet. `none`: nothing relevant "
        "is on."
    )
    sources: list[BriefSourceCoverageView] = Field(default_factory=list)
    gaps: list[str] = Field(
        default_factory=list, description="The ids of the relevant sources that keep it from being ready."
    )
    checked_by: datetime | None = Field(
        None, description="The earliest last successful check among the relevant sources: what a quiet day is based on."
    )
    unprocessed: int = Field(0, description="How many relevant items were read and are not yet processed.")
    new_unprocessed: int = Field(0, description="Of them, mail that arrived from now on and belongs to no one source.")


class BriefView(BaseModel):
    """A form of the brief (GET /api/brief). `form` is none when nothing is due yet today; `forms` are the forms that
    can show now, the one to open with first. `quiet` is a day with nothing to say. `on_today` counts what the Monday
    briefing left out because Today holds it. `goals` carry the week's goals (the Monday briefing always, the morning
    brief once they are confirmed); `message` is present when the person reports to someone."""

    form: Literal["morning", "evening", "monday"] | None
    day: date
    forms: list[Literal["morning", "evening", "monday"]]
    sections: list[BriefSectionView]
    quiet: bool
    afternoon_from_hour: int = Field(
        description="`ui.afternoon_from_hour`: the hour of the person's day from which the morning form is called the "
        "afternoon brief."
    )
    evening_from: str = Field(
        "17:00",
        description="`steward.brief.evening_from`: the time on the person's clock the evening wrap-up takes the "
        "morning brief's place, and Today's greeting says good evening.",
    )
    on_today: int = 0
    next_meeting: BriefLineView | None = Field(
        None,
        description="The day's next meeting, on a morning whose only news is a detail read in a mail: the day's "
        "sentence opens with it.",
    )
    goals: BriefGoalsView | None = None
    message: BriefMessageView | None = None
    coverage: BriefCoverageView = Field(default_factory=BriefCoverageView)
    prepared_at: datetime | None = Field(
        None, description="When this brief was put together; apart from each source's last check."
    )
    revision: str = Field(
        "",
        description="Changes exactly when the brief's content or coverage changes; the screen offers the newer brief "
        "when it differs from the one shown.",
    )


class BriefClosedView(BaseModel):
    """Which of the to-dos asked about are over, by id, and how each ended (GET /api/brief/closed). The brief leaves a
    finished to-do out, so a card that keeps the lines it drew asks here which of them to mark."""

    closed: dict[str, Literal["done", "dropped"]]


class WeekAheadRowView(BaseModel):
    """One thing in the week ahead: the day or window it falls on, a few words and the record it comes from (`link`;
    for a calendar event the app keeps no entry for, `snapshot`)."""

    from_day: date
    to_day: date | None = None
    words: str
    kind: Literal["delivery", "deadline", "window", "meeting", "routine", "task", "entry"]
    link: RecordRef
    at: str | None = Field(
        None,
        description="The time of day it starts now, on the person's own clock, such as 14:30; null for a day alone "
        "and where the words say the time themselves.",
    )
    side: str | None = Field(
        default=None,
        description="The side (project id) of the record the row cites; null when it is on no side, so it shows under "
        "every choice of the side filter.",
    )


class WeekAheadDayOffView(BaseModel):
    """A day off in the week ahead (a holiday or a closure) and why."""

    day: date
    reason: str


class WeekAheadView(BaseModel):
    """The assistant's reading of this week (GET /api/week-ahead): `sentence` and `rows` when it has read the week
    (`state` read), rows built by rules with no sentence when it has not (rules), a reading under way (working),
    one held for the person's go with its `estimate_usd` (needs_go), or nothing dated in the week (empty).
    `asked` says where the reading last asked for stands, apart from the one there already is, and `waiting` why it
    stopped. `read_again` is false while a reading is in hand."""

    first: date
    last: date
    state: Literal["read", "rules", "working", "needs_go", "empty"]
    asked: Literal["working", "needs_go", "stopped"] | None = Field(
        None,
        description="The reading last asked for: with the assistant, held for the person's go, or stopped; null when "
        "it came or none was asked for.",
    )
    sentence: str | None = None
    rows: list[WeekAheadRowView]
    more: list[WeekAheadRowView] = Field(
        default_factory=list,
        description="What is dated in the week beside the most rows the card shows: counted in one line that opens it.",
    )
    request: str | None = None
    estimate_usd: float | None = None
    waiting: str | None = None
    read_at: datetime | None = Field(None, description="When the assistant read the week; null with no reading.")
    read_again: bool = True
    days_off: list[WeekAheadDayOffView] = Field(
        description="The holidays and closures on the working week in the days the week ahead covers, each with its "
        "reason; empty when there are none.",
    )
    working_days: int = Field(
        description="The working days left in the week, today included while today is a working day."
    )
    coverage: BriefCoverageView | None = Field(
        None,
        description="What the week's reading and any message drawn from it rest on: the sources behind are named "
        "beside them.",
    )


class WeekAheadSetAside(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str = Field(description="The id of the record whose row is left out of this week (Not this week).")


class WeekAheadSetAsideKept(BaseModel):
    previous: list[str] = Field(description="What was set aside before; sending it to restore is Undo.")


class WeekAheadRestore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    previous: list[str]


class BriefGoalsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goals: list[str] = Field(
        description="The goals for this week in the person's own words; none takes the week's goals back out."
    )
    seen: list[str] = Field(
        description="The confirmed goals the person was looking at when they saved; none when none were confirmed. The "
        "save is refused (409) when the week holds others now."
    )
    week: date | None = Field(
        None, description="The first day of the week the goals are for; refused (409) when another week has begun."
    )


class BriefGoalsKept(BaseModel):
    previous: list[str] = Field(description="The goals the week held before; sending them again is Undo.")
    goals: list[str] = Field(description="The goals as they are kept now: what an Undo names as `seen`.")


class BriefMessageFor(BaseModel):
    """POST /api/brief/message/for: who the Monday message is for, asked once. Give `person` (marked as someone the
    person reports to) or `nobody` true (the briefing stops asking); `nobody` false takes that back."""

    model_config = ConfigDict(extra="forbid")

    person: str | None = Field(None, description="The id of the person they report to.")
    nobody: bool | None = Field(None, description="True: they report to nobody. False: ask again.")

    @model_validator(mode="after")
    def _one_answer(self) -> BriefMessageFor:
        if (self.person is None) == (self.nobody is None):
            raise ValueError("answer with a person or with nobody, not both and not neither")
        return self


class BriefMessageForSaved(BaseModel):
    changeset: str | None = Field(
        None, description="The change that marked the person, which Undo takes back; none when no person was marked."
    )


class BriefMessageAsk(BaseModel):
    note: str | None = Field(None, description="What the person wants from the message, in their own words.")


class OpenItemView(BaseModel):
    """One thing open with a person (design 6.32). `kind`: promised_to (the person promised it to them), promised_by
    (they promised it to the person), asked_of (a question to them), asked_by (a reply the person owes them) or
    left_open (tied to the last entry with them) or changed (open on a repeating entry and made or heard of since its
    last date). `quote` is the exact words it was made from, when the record has
    them, and `source` the input they came from. `quiet` is the days with no news."""

    kind: Literal["promised_to", "promised_by", "asked_of", "asked_by", "left_open", "changed"]
    record: Literal["action", "question"]
    id: str
    text: str
    due: date | None = None
    quote: str | None = None
    source: str | None = None
    quiet: int = 0
    since: date | None = None
    unsent: Literal["waits", "never"] | None = Field(
        None,
        description="For a question to them that hasn't gone out, as in `OpMeta.unsent`.",
    )
    promised: bool = Field(
        False,
        description="For a to-do: whether somebody said they would do it. False when it was only asked for: it is then "
        "for them, or theirs to do, and no promise.",
    )


class TouchView(BaseModel):
    """The last contact with a person: `kind` from (mail from them), to (mail or a copied message to them) or met (an
    entry they were on). `record_kind` and `record` name the record that shows it, `subject` its title and `untrusted`
    says that title came from outside."""

    kind: Literal["from", "to", "met"]
    on: date
    record_kind: str | None = None
    record: str | None = None
    subject: str | None = None
    untrusted: bool = False


class PrepGuestView(BaseModel):
    """Someone else on an entry: their person id and name when the workspace knows them, else the name or address as the
    calendar wrote it, and their answer to the invitation."""

    person: str | None = None
    name: str | None = None
    address: str | None = None
    response: str | None = None


class LeftOpenView(BaseModel):
    """The last entry before this one that a person was on, `on` the day it ended, with what is still open on it."""

    event: str
    title: str
    on: date
    items: list[OpenItemView]
    untrusted: bool = False


class PersonPrepView(BaseModel):
    """One person coming: what is open with them, `more` counting what the cap left out, the last time in touch and what
    the last entry with them left open."""

    person: str
    name: str
    asked_of: list[OpenItemView]
    asked_by: list[OpenItemView]
    promised_to: list[OpenItemView]
    promised_by: list[OpenItemView]
    more: int = 0
    last_in_touch: TouchView | None = None
    left_open: LeftOpenView | None = None


class PrepNoteView(BaseModel):
    """Where the prep note stands: none, working, needs_go (held for the person's go, about `estimate_usd`), draft (a
    draft waits for review on the entry's page) or kept."""

    state: Literal["none", "working", "needs_go", "draft", "kept"]
    request: str | None = None
    estimate_usd: float | None = None


class InvitationChangeView(BaseModel):
    """One thing that changed in a calendar entry that came as an invitation (`MeetingPrepView.changes`). The screen
    words it from `kind` (cancelled, restored, title_changed, moved, now_timed, now_all_day, end_changed,
    location_changed, location_removed, organizer_changed, organizer_renamed, attendee_added, attendee_removed,
    attendee_renamed, attendee_replied, or one that could not be compared: `*_unknown`). `day` and `at` are the new time
    (a day alone for an all-day entry), `from_day` and `from_at` the old one; `text` is the new title or place, `name`
    the person it is about, `status` their answer, `reason` why a value could not be read."""

    kind: str
    text: str | None = None
    name: str | None = None
    status: str | None = None
    reason: str | None = None
    day: str | None = None
    at: str | None = None
    from_day: str | None = None
    from_at: str | None = None


class PrepGuideView(BaseModel):
    """One part of the outline a role gives (GET /api/meetings/{id}/prep, `guide`): for an entry the person runs,
    `decisions`, `actions` and `questions` to write down after it (no `items`); for one they attend, `raise`, `ask` and
    `listen`, each with the open things that belong under it."""

    key: Literal["decisions", "actions", "questions", "raise", "ask", "listen"]
    items: list[OpenItemView] = Field(default_factory=list)


class PrepKnownView(BaseModel):
    """What a meeting's prep can state as fact and what it cannot (GET /api/meetings/{id}/prep, `known`). The people
    coming and what is open with them are facts as last checked; the guide and the note are suggestions."""

    time: Literal["checked", "yours", "unchecked"] = Field(
        description="`checked`: the entry's time was read from a connected source, as of `checked_at`. `yours`: the "
        "person's own entry. `unchecked`: its source has never been read."
    )
    checked_at: datetime | None = Field(
        None, description="When the entry's source was last successfully checked; never when the page was built."
    )
    source: str | None = Field(None, description="The label of the source the entry came from.")
    source_status: Literal["current", "stale", "waiting", "processing", "partial", "failed", "needs_action"] | None = (
        Field(None, description="How that source stands now: a wait or a failure since `checked_at` is told here.")
    )
    agenda: Literal["known", "unknown"] = Field(description="`unknown` when nothing says what is on the agenda.")
    availability: Literal["nobody", "known", "unknown"] = Field(
        description="Whether the others coming have answered: `unknown` when someone has not; `nobody` with no one "
        "else."
    )


class MeetingPrepView(BaseModel):
    """The prep for one calendar entry (GET /api/meetings/{id}/prep), worked out by rules: who is coming, what is open
    with each of them and the last time in touch. `over` says the entry has ended; `captured_at` is when what happened
    was written down."""

    event: str
    title: str
    start: str
    end: str | None = None
    where: str | None = None
    untrusted: bool = False
    over: bool = False
    captured_at: datetime | None = None
    changed_at: datetime | None = Field(
        None, description="When the invitation last changed, within the days looked back."
    )
    changes: list[InvitationChangeView] = Field(
        default_factory=list,
        description="What changed in the invitation within `steward.meetings.changes_days` days, in a stable order.",
    )
    coming: list[PrepGuestView]
    people: list[PersonPrepView]
    note: PrepNoteView
    role: Literal["run", "attend", "brief_only"] | None = Field(
        None, description="For an entry the person added: what they do at it; none reads as attend."
    )
    occurrence: str | None = Field(
        None,
        description="For one date of a repeating entry: when its rule had it, as ISO 8601 text; `start` and `end` are "
        "that date's. Pass it as `occurrence` to ask for another date.",
    )
    since_last: list[OpenItemView] = Field(
        default_factory=list,
        description="For a date of a repeating entry: what is open on the entry that was made or heard of since the "
        "date before it. Shown first.",
    )
    guide: list[PrepGuideView] = Field(
        default_factory=list,
        description="The outline the person's role gives: notes to write after an entry they run, or what to raise, "
        "ask and listen for at one they attend. Empty for a brief-only entry and for an entry read from a calendar.",
    )
    no_agenda: bool | None = Field(None, description="True for an entry the person added with nothing on its agenda.")
    known: PrepKnownView | None = Field(None, description="What is known about the entry and what is not.")


class MeetingCaptureIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(
        "",
        description="What happened at the entry, in the person's own words; empty says there is nothing to note.",
    )
    pasted: str = Field(
        "",
        description="What they brought into the box from somewhere else (pasted or dropped): read as outside content "
        "beside their own words.",
    )
    brought: bool = Field(
        False,
        description="Some of the words sent as their own were pasted, however few: a far-reaching step asks first.",
    )
    occurrence: str | None = Field(
        None, description="For the person's own repeating entry: the date it is about, as when its rule had it."
    )


class MeetingCaptureUndo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    captured_at: datetime = Field(description="The moment the entry was marked, as the capture answered it.")


class MeetingCaptured(BaseModel):
    request: str | None = Field(
        None,
        description="The request queued to read the words, none when there were none or only a bare confirmation.",
    )
    captured_at: datetime


class PrepNoteAsk(BaseModel):
    note: str | None = Field(None, description="What the person wants from the note, in their own words.")
    occurrence: str | None = Field(
        None, description="For the person's own repeating entry: the date the note is for, as when its rule had it."
    )


class ReachView(BaseModel):
    """How a person likes to be reached: the ways kept on their record (channel to address), and the channel of the mail
    they last wrote from, with the input it was read from. Each channel holds every address or handle kept for it."""

    kept: dict[str, list[str]] = Field(default_factory=dict)
    replies_on: str | None = None
    replies_record: str | None = None


class DatedView(BaseModel):
    """A fact about a person that carries a date: `on` the next day it falls on (none when no month and day could be
    read), `yearly` when it comes round every year, with the words it rests on."""

    fact: str
    text: str
    on: date | None = None
    yearly: bool = False
    quote: str | None = None
    source: str | None = None


class KeptView(BaseModel):
    """A fact the person kept about someone, with the day it was true as of and the words it rests on."""

    fact: str
    text: str
    as_of: date | None = None
    quote: str | None = None
    source: str | None = None


class PersonMemoryView(BaseModel):
    """What the records say about one person (GET /api/people/{id}/memory), by rules, each part with the words or the
    record it rests on: the last time in touch, what they asked of the person and the person of them, the promises both
    ways, how they like to be reached, their dates and what matters to them."""

    person: str
    name: str
    last_in_touch: TouchView | None = None
    asked_of: list[OpenItemView]
    asked_by: list[OpenItemView]
    promised_to: list[OpenItemView]
    promised_by: list[OpenItemView]
    reach: ReachView
    dates: list[DatedView]
    matters: list[KeptView]


class CapacityMoveView(BaseModel):
    """A to-do proposed to move out of today: its `text`, its effort in `minutes`, whether it was `promised` to someone,
    where its date stands (`due_state`: none, overdue, today or later) and the `version` a change of its date states it
    read. Moving it is the person's own date change, applied at once with Undo."""

    action: str
    version: int
    text: str
    minutes: int
    promised: bool
    due: date | None = None
    due_state: Literal["none", "overdue", "today", "later"]


class CapacityView(BaseModel):
    """Whether the rest of today holds the to-dos due today or late (design 6.32). `fits` is true when it does, or when
    there is nothing to count (the day is over, or not a working day); then the rest is empty. Otherwise `free_minutes`
    is what the calendar leaves, `needed_minutes` what the to-dos with an effort need, `over_minutes` the difference,
    `moves` what is proposed to move, `still_over` how much would be over even with those moved (to-dos fixed to a
    meeting never move) and `next_day` the next working day, offered as where to move them. Nothing is scheduled."""

    fits: bool
    free_minutes: int = 0
    needed_minutes: int = 0
    over_minutes: int = 0
    still_over: int = 0
    next_day: date | None = None
    moves: list[CapacityMoveView] = Field(default_factory=list)


class NotNowIn(BaseModel):
    key: str = Field(description="The key of the line on Today that the person puts off.")
    until: date | None = Field(
        None, description="For a date_reminder line: the day it comes back, one of the days it offers (`snooze_days`)."
    )


class DateReminderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(description="The key of the date_reminder line on Today.")
    how: Literal["done", "not_needed"] = Field(
        description="done: it is dealt with. not_needed: the person doesn't need it, which the assistant learns from "
        "for that sender and that kind of day."
    )


class ChooseIn(BaseModel):
    key: str = Field(description="The key of the suggestion line on Today the choice is about.")
    choice: Literal["drop", "weekly", "hold", "no_reply", "leave", "keep", "snooze"] = Field(
        description="One of the choices the line lists."
    )
    reason: str = Field(
        "", description="For drop and no_reply: why, in the person's wording, kept as the to-do's reason."
    )
    waiting: str = Field("", description="For hold: what the promise waits for, in the person's wording.")
    weekly: str = Field("", description="For weekly: the words of the repeat, such as 'every week'.")


class ChooseDone(BaseModel):
    """A choice made and done. Undo is POST /api/suggestions/choose/{signal}/undo, which also takes back the change
    it made, when it made one (`changeset`)."""

    signal: str
    changeset: str | None = None


class SnoozeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    until: date = Field(description="The day the line comes back: after today, and one of the days it offers.")


class DeferIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    until: date = Field(
        description="The day it is chased again: after today. Any later day, not only the offered ones."
    )


class SnoozeDone(BaseModel):
    """A line snoozed until a day. `signal` is what Undo takes back."""

    signal: str
    until: date


class QuietFollowUpView(BaseModel):
    """GET /api/quiet-promises/{id}/follow-up: the follow-up written for someone who owes the person a promise that has
    gone quiet, to draft as an act with POST /api/acts (a message to `person`, in `parts`)."""

    person: str
    person_name: str
    parts: dict[str, str] = Field(description="The message by part: subject and body.")
    secret_left_out: bool | None = Field(
        None,
        description="Whether a password, a code or an account number was left out of the draft, said beside it.",
    )


class NotNowDone(BaseModel):
    """A suggestion put off until something about it changes. `signal` is what Undo takes back."""

    signal: str
    until: str | None = Field(
        None,
        description="When the line comes back on Today by itself, an ISO time, for a line that comes back after a "
        "number of days (the backup folder nudge); null for one that waits for something to change.",
    )


class SearchHit(BaseModel):
    kind: Literal["person", "project", "action", "file", "lesson", "glossary_entry", "routing_entry", "style_note"]
    id: str
    title: str = Field(description="The name or words that matched.")
    detail: str | None = Field(None, description="A few more words to tell it from another, when there are any.")


class GuideSection(BaseModel):
    id: str = Field(description="The section's lasting id, made from its title.")
    title: str
    text: str = Field(
        description='The section\'s words: one line per paragraph and per list item (an item starts with its "- " '
        "or number), with nothing in them that is drawn as markup."
    )


class GuideView(BaseModel):
    """The user guide (design 7.1, Help): every section, read from the install with no AI call."""

    sections: list[GuideSection]


class SearchResults(BaseModel):
    results: list[SearchHit]
    totals: dict[str, int] = Field(
        default_factory=dict,
        description="How many records of each kind matched, so a kind that shows only some can offer the rest.",
    )


class ViewProjectView(BaseModel):
    id: str = Field(description="The project's id.")
    name: str = Field(description="The project's name.")


class WorkViewView(BaseModel):
    """A view (design 6.32): a named list of projects inside one side, so a project can show under several roles."""

    id: str = Field(description="The view's id; the side filter's choice is `view:<id>`.")
    name: str = Field(description="What the view is called.")
    label: str = Field(description="The short word on the tag of a line that is in this view.")
    side: str = Field(description="The id of the side's top project the view is inside.")
    side_name: str = Field(description="The side's name.")
    projects: list[ViewProjectView] = Field(
        description="The projects in the view that still exist, in the order the view lists them."
    )


class ViewAddIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    label: str | None = Field(None, min_length=1, max_length=20, description="Left out, the first word of the name.")
    side: str = Field(description="The id of the side's top project.")
    projects: list[str] = Field(default_factory=list, description="The ids of the projects in the view.")


class ViewRenameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    label: str | None = Field(None, min_length=1, max_length=20, description="Left out, the tag follows the name.")


class ViewProjectsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    projects: list[str] = Field(description="The projects the view now holds, replacing the list it had.")


class PasswordWhere(BaseModel):
    kind: str = Field(description="The kind of record it stands in.")
    id: str = Field(description="That record's id.")
    title: str = Field(description="Its title, with the password or code left out.")


class PasswordRow(BaseModel):
    """One password or code the app keeps. The value is never here: POST /api/passwords/show gives one."""

    id: str = Field(description="The row's id, for showing or changing it.")
    version: int = Field(description="The version that was read, sent back with a change.")
    name: str = Field(description="What it is for.")
    earlier: bool = Field(description="True for an old one that another took the place of.")
    where: PasswordWhere | None = Field(None, description="Where it stands, when that has a page.")


class PasswordsView(BaseModel):
    rows: list[PasswordRow]


class PasswordOf(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(max_length=200, description="The row's id.")
    version: int = Field(description="The version of the row, as it was read.")


class PasswordShown(BaseModel):
    value: str


class PasswordPickedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["fact", "note", "action"]
    id: str = Field(max_length=200)


class PasswordKeepIn(BaseModel):
    """Remember one, or change one (`instead`). What is too short is refused in words."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=80, description="What it is for.")
    value: str = Field(max_length=300, description="The password or the code itself.")
    record: PasswordPickedIn | None = Field(None, description="The fact, note or to-do its words were picked in.")
    instead: PasswordOf | None = Field(None, description="The row it takes the place of.")


class PasswordChanged(BaseModel):
    changeset: str


class ViewApplied(BaseModel):
    changeset: str
    view: str | None = Field(None, description="The id of the view that was added; none for a change or a removal.")


class EraseItemView(BaseModel):
    kind: Literal[
        "workspace",
        "backup",
        "unfinished_backup",
        "synced_folder",
        "backup_place_away",
        "backup_place_earlier",
        "unowned_backup",
        "set_aside_folder",
    ] = Field(
        description="workspace: an entry of the workspace folder (the database, its history, the readable export, the "
        "text of what came in, files, settings, private files). backup: a finished backup copy of this workspace. "
        "unfinished_backup: a backup copy that was never finished. The rest stay: synced_folder, the folder shared "
        "with another computer; backup_place_away, a place backups go or went to that isn't connected or doesn't "
        "answer; backup_place_earlier, a place backups went to earlier that still holds copies of this workspace; "
        "unowned_backup, a copy with this workspace's folder name that doesn't say who made it; "
        "set_aside_folder, the workspace as it was set aside beside this one when it couldn't be opened."
    )
    path: str = Field(description="Where it is on this computer.")
    name: str = Field(description="The entry's own name.")
    files: int = Field(description="How many files are in it.")
    bytes: int = Field(description="How much space it takes.")
    commits: int | None = Field(None, description="For the workspace's own history: how many changes it holds.")
    elsewhere: bool = Field(
        False,
        description="For a backup copy: it says it was made while the workspace was at another place, so it may be "
        "one this workspace shares a history with rather than one it made here.",
    )


class ErasePlanView(BaseModel):
    """Exactly what deleting this workspace removes, and what stays because the app can't reach it."""

    name: str = Field(description="The workspace folder's name.")
    items: list[EraseItemView] = Field(description="Everything that is deleted.")
    stays: list[EraseItemView] = Field(
        description="What stays: the folder shared with another computer, deleted there; and, for a workspace restored "
        "beside the original or yet to say whether it was moved, the backup copies made at another place, which may be "
        "the original's (kind backup, elsewhere set); and each place that couldn't be opened, was used earlier or was "
        "set aside, by its kind."
    )
    token: str = Field(description="Identifies this list; deleting needs it back, so only this list is deleted.")


class EraseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(description="The token of the list the person was shown.")


class EraseFailedView(BaseModel):
    path: str
    why: str = Field(description="Why it was not deleted, in the operating system's words.")


class EraseDone(BaseModel):
    removed: int = Field(description="How many places were deleted.")
    failed: list[EraseFailedView] = Field(description="The places that could not be deleted; the rest are gone.")


class LogFilesView(BaseModel):
    available: bool = Field(
        description="Whether the button that shows the log files is offered: only on the computer the app runs on."
    )
    folder: str = Field(description="The folder the app writes its log files in; empty when not offered.")


class RemovalView(BaseModel):
    available: bool = Field(description="Whether the card for removing the app shows: the installed app on a Mac.")
    folder: str = Field(
        description="The folder the person's work stays in when the app is removed; empty when not shown."
    )
