"""The applier (design 6.7): check a proposed changeset, resolve names, hold what needs the PM, apply the rest in one
transaction with a ledger entry per field, and undo by op group.

Checks are invariants (always refuse the op) or lints (severity from config/checks.yaml). Refusals and lints that
would refuse or return are fed back to the AI by the dispatcher first; what still fails is decided here: refused ops are
dropped and shown, returned lints hold an op that would reach another person and only warn otherwise.
"""

from __future__ import annotations

import contextlib
import copy
import logging
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import Any, Literal

from pydantic import ValidationError

from engine import (
    act_sides,
    action_work,
    acts,
    added_settles,
    answer_effect,
    answer_pointed,
    ask_steps,
    audience,
    bill_days,
    called_off,
    cant_wait,
    cite_places,
    companies,
    correspondents,
    cross_side,
    dated_facts,
    dated_scan,
    decision_lines,
    deleted_reminders,
    deliveries,
    delivery_origin,
    delivery_tracking,
    document_author,
    draft_checks,
    draft_offer,
    ended_questions,
    endings,
    fact_join,
    fact_pause,
    fact_use,
    fact_wording,
    held_ask,
    held_lapse,
    held_steps,
    id_words,
    knowledge,
    late_cancellation,
    learn,
    learning_effects,
    mail_addresses,
    mail_project,
    meeting_prep,
    merged_todo,
    message_copies,
    not_added,
    older_news,
    order_numbers,
    outward,
    own_conversations,
    own_repeats,
    person_facts,
    project_news,
    project_side,
    project_stop,
    proposals,
    provenance,
    read_back,
    receipts,
    redactions,
    reminder_entries,
    reply_ended,
    reply_lines,
    rule_contradiction,
    same_order,
    scope,
    secret_marks,
    secrets_kept,
    secrets_sweep,
    sender_link,
    side_needed,
    side_words,
    sides,
    signature_contact,
    singling_out,
    stale_day,
    standing_yes,
    sure,
    typed_note,
    typed_rule,
    understand,
    whose,
)
from engine import agenda as agenda_module
from engine import facts as facts_module
from engine import search as workspace_search
from engine import series as series_module
from engine.automatic_mail import AUTOMATIC_KINDS
from engine.blocked import blocker_problem, ends_on_its_day, hold_ends, standing_hold
from engine.check_text import asked_questions, quoted_passages, without_links, words_of
from engine.cleaning import normalize
from engine.config import Config, ConfigError, load_config
from engine.config.yaml_edit import set_key
from engine.contacts import all_values, reach_lists, waits_for_a_name, with_value
from engine.dated_facts import PROJECT_DAYS
from engine.dates import MonthDay, is_month_day, is_month_day_maybe_timed, parse_month_day, resolve_range, with_year
from engine.entry_origin import cancel_match, not_from_mail_problem, same_sender
from engine.held_lapse import DECLINED_REASON
from engine.intake import NOTE_KIND, holds_mail_headers, is_reported, source_text
from engine.language_words import language_words
from engine.learning import request_learns
from engine.local_day import day_of, day_text, zone_of
from engine.names import People
from engine.names_aside import NamesAside, terms_of
from engine.new_refs import NewRefs, WithMade, created_in, referenced, replaced
from engine.note_titles import note_text
from engine.ops import (
    ACT_OPS,
    ACT_PUBLISHER_OPS,
    EVIDENCE_FIELDS,
    KNOWLEDGE_ADD_OPS,
    KNOWLEDGE_OPS,
    KNOWLEDGE_UPDATE_OPS,
    NEEDS_EVIDENCE,
    PERSON_ONLY_OPS,
    SETTABLE,
    STANDING_YES_OPS,
    ActApproveOp,
    ActDraftOp,
    ActEditOp,
    ActionAddOp,
    ActionCloseOp,
    ActionCreateDraftOp,
    ActionDeclineDraftOp,
    ActionDropOp,
    ActionHoldOp,
    ActionMoveOp,
    ActionNewsOp,
    ActionOwnersOp,
    ActionPartOp,
    ActionRepeatOp,
    ActionReplyOp,
    ActionTieOp,
    ActionUnholdOp,
    AgendaAddOp,
    AnswerOp,
    AreaOfferOp,
    AreaReaderOp,
    AwayReadOp,
    ChangesetIn,
    EventAddOp,
    EventCancelOp,
    EventGuestsOp,
    EventSetOp,
    EvidenceIn,
    FactJoinOp,
    FactOp,
    FileAddOp,
    FileForgetOp,
    ListMergeOp,
    MailRestoreOp,
    NoteOp,
    OpModel,
    OrganizationSameOp,
    PersonAddOp,
    PersonAwayOp,
    PersonContactOp,
    PersonFactsSideOp,
    PersonForgetOp,
    PersonJoinOp,
    PersonKeepOfferOp,
    PersonLeaveOp,
    PersonMembershipOp,
    PersonOfferOp,
    PersonSameOp,
    PersonStanceOp,
    ProjectAddOp,
    ProjectRoleOp,
    QuestionAddOp,
    QuestionAllowSidesOp,
    QuestionAskAgainOp,
    QuestionDoneOp,
    QuestionDropOp,
    QuestionKeepOpenOp,
    QuestionMarkSentOp,
    QuestionMoveOp,
    QuestionUpdateOp,
    RecordDeleteOp,
    RecordEditOp,
    RecordLogOp,
    RecordSetOp,
    ReminderEntryOp,
    ReportDraftOp,
    RequestNeedsSideOp,
    RequestPickSideOp,
    RoutingAddOp,
    RuleAddOp,
    RuleRetireOp,
    SeriesAddOp,
    SeriesLinkOp,
    SettingProposeOp,
    SourceLimitOp,
    SourceWidenOp,
    StageMoveOp,
    TextAcceptOp,
    TextCopyOp,
    TextDiscardOp,
    TextDraftOp,
    TextEditOp,
    TextProposeOp,
    WatchAcceptCopyOp,
    WeekGoalsOp,
    WeekReadOp,
    WorkDraftOp,
    overwritten_by,
    reach_choices,
    reach_problem,
    written_fields,
)
from engine.origin import (
    from_outside,
    kept_from_calendar,
    made_by_person,
    marked_name,
    outside_words,
    written_from_outside,
)
from engine.plugin_api import NeedsPerson
from engine.quoted_below import only_below, quoted_history
from engine.quoted_words import brief_answer, in_whole_words, proves, says, shares_nothing
from engine.records import REGISTRY, entry_problem, model_for
from engine.redo import SENT_BACK
from engine.replies_owed import questions_in
from engine.reply_split import handed_in, split_message
from engine.review_batches import applied_payload
from engine.rule_use import RULE_CHECK, failing_rules
from engine.storage import Store, StoreError, WriteContext
from engine.storage.store import ConflictError, Tx
from engine.text_shape import error_problem, items_problem, text_problem
from engine.titles import title_for
from engine.today import local_day, zone
from engine.who_is import held_on, may_change, only_the_person_closes, waits_on_nothing
from engine.workspace import Workspace

Severity = Literal["refuse", "return", "hold", "warn"]


@dataclass(frozen=True)
class Problem:
    check: str
    severity: Severity
    op: int | None
    message: str
    passage: str | None = None  # the exact words it is about, when a lint names them
    guidance: str | None = None  # how to fix it
    rule: str | None = None  # the rule record whose check found it


@dataclass
class Inputs:
    """What a changeset may cite as evidence, and who it came from."""

    request: str
    source: str | None
    raw_input: str
    note: str
    trust: Literal["trusted", "untrusted"]
    cites: str | None = None  # what the input is cited as when it isn't a saved source, e.g. "<kind>:<id>"
    # The saved inputs the person's own words pointed at, as (source id, words) for each part the packet carried.
    parts: tuple[tuple[str, str], ...] = ()
    # For an ask, the parts of its material by what they hold (`cite_places`), so an answer's cite says where it stands.
    places: tuple[tuple[str, str], ...] = ()
    # What a search showed beside what the person asked. Its words are in `raw_input` too.
    found: tuple[workspace_search.FoundWords, ...] = ()
    # Words that prove nothing on their own (`language.quote_skip_words`), lowercase; the context reads them.
    plain_words: frozenset[str] = frozenset()

    def evidence_source(self, quote: str) -> str | None:
        """The source id (or what the input is cited as, or "note") that contains the quote as whole words that say
        something, if any does (`quoted_words.proves`)."""
        for part_source, words in self.parts:
            if proves(quote, words, self.plain_words):
                return part_source
        for item in self.found:
            if item.source and proves(quote, item.words, self.plain_words) and not self.asked(quote):
                return item.source
        cited = self.source or self.cites
        if cited and proves(quote, self.raw_input, self.plain_words):
            return cited
        if proves(quote, self.note, self.plain_words):
            return "note"
        return None

    def asked(self, quote: str) -> bool:
        """Whether a quote is in what the person wrote."""
        return proves(quote, self.note, self.plain_words)

    def beyond_the_question(self, quote: str) -> bool:
        """Whether a quote is in something other than what the person just asked."""
        return not self.asked(quote) or any(proves(quote, words, self.plain_words) for _, words in self.parts)

    def only_found(self, quote: str) -> bool:
        """Whether a quote is outside words a search brought beside the request, and not in what the person wrote."""
        found = any(item.outside and proves(quote, item.words, self.plain_words) for item in self.found)
        return found and not self.asked(quote)

    def texts(self) -> list[str]:
        """Everything a quote may come from: the parts pointed at, the input and the person's note."""
        return [*(words for _, words in self.parts), self.raw_input, self.note]


def _shown_name(ctx: Context, person_id: str) -> str:
    """A person's name as a message the assistant reads writes it (a return round, a refusal): marked as outside content
    when it was read from an input that wasn't the person's own words."""
    shown = ctx.people.name(person_id)
    view = ctx.store.read()
    record = view.get("person", person_id)
    return marked_name(view, record, shown) if record is not None else shown


def _shown_project(ctx: Context, project: Any) -> str:
    """A project's name as a message the assistant reads writes it; see `_shown_name`."""
    return marked_name(ctx.store.read(), project, project.data["name"])


@dataclass
class Context:
    store: Store
    cfg: Config
    people: People
    allowed_ops: tuple[str, ...]
    inputs: Inputs
    hidden_words: list[str] = field(default_factory=list)
    confirmed_by_pm: bool = False
    # Whether their yes said something else about a waiting step (who a name is, which organization or side), so a day
    # in it is still what the input said and not one they set.
    answered_a_part: bool = False
    # "pm" for a person action, whose exact proposal the person saw; "publisher" for the publisher's own state changes
    # "reminders" for the engine's own timed passes, reminders and notices: they draft a reminder or a notice act and,
    # under the person's standing yes, approve one that matches it exactly (design 6.12, 7.19), and may do nothing else.
    actor: Literal["assistant", "pm", "publisher", "reminders", "absence", "engine"] = "assistant"
    via: str | None = None  # "handler" or "job" for ops a plugin staged; otherwise worked out from the inputs
    # For an AI run: whether it searched the workspace before answering. None for anything that isn't one, which the
    # search-first check leaves alone.
    searched: bool | None = None
    data_level: str = "restricted"  # the most sensitive material a search may quote back, for an AI run
    reporter: str | None = None  # who reported a held ending, as worked out when it was held; set when it is kept
    run: str | None = None  # the AI run that wrote the changeset, set by `apply_changeset`
    # Whether the person's own drop writes the correction a drop is. Off for a choice made on a suggestion line, which
    # records its own signal and says nothing about the assistant's work.
    corrections: bool = True
    # The `edited` signals the person's edits of what the assistant set write: one per record ("each"), one for the
    # whole change ("one", a group the person sorted in one step), or none ("none", the person taking the assistant's
    # own offer as it stands, which corrects nothing).
    edit_signals: str = "each"
    # Whether the people it adds are the person's own answer to who somebody is, which the caller gives next: the app
    # then answers nothing for them (`added_settles`).
    answering: bool = False
    # What the person's yes rests on, looked at again in the transaction that writes the change: the words that say it
    # is no longer so, which refuse the whole change, or None.
    still: Callable[[Tx], str | None] | None = None
    # Whether the change is the person removing a side (`sides.remove_with_work`), the one change that moves or ends a
    # side's anchor; every other change to it is limited to what a side keeps (design 6.32).
    side_removal: bool = False
    # The to-do that is kept, when the change merges another into it (`open_items.merge_actions`): the one that is
    # dropped goes on as the kept one, so its drop makes no next occurrence, never says a reply it owed isn't needed,
    # and passes its questions on.
    merging: str | None = None
    # The to-do that goes into the kept one in that change, whose words stay whose they were and whose work goes along.
    merged_in: str | None = None
    # The questions the change itself answers, drops or changes: a to-do it ends leaves them to that step.
    asked_here: frozenset[str] = frozenset()
    # The dated to-dos an earlier bill's is among (`bill_days.dated`), read by the check before the store is locked.
    earlier_dated: list[Any] | None = None
    # The ops an add-on's project-ending or drop hook added to this change, by `endings.hook_key`, with what each is for
    # (`endings.ENDING_HOOK` or `endings.DROP_HOOK`); and what each hook returned, so it is asked once for a change.
    hook_ops: dict[str, str] = field(default_factory=dict)
    hook_calls: dict[tuple[str, str], list[Any]] = field(default_factory=dict)
    # For an AI run: each record its packet showed, as (kind, id) to the version it had then. Set by the engine from the
    # packet, never from the model's answer; empty for anything else (a person's own change, the publisher, a pass).
    reads: dict[tuple[str, str], int] = field(default_factory=dict)
    # The mail counted by address (`person_look.Counted`), for a change that adds people from it: counted once, before
    # anything is written.
    counted: Any = None
    # For an AI run on no side: whether some answer of it tried to make something for another person, which waits for
    # the person to say the side (`side_needed.with_side_asked`).
    outward_refused: bool = False
    # While a change is checked: the records its earlier steps made in the dry run (`new_refs.WithMade`), which a later
    # step may be filed under.
    made: dict[tuple[str, str], Any] = field(default_factory=dict)

    def steps(self, ops: Sequence[OpModel]) -> Iterator[tuple[int, OpModel]]:
        """The steps of a change in order, each with its place. While one is looked at, a name is read on the side that
        step is filed on (`People.on_step`), whatever other sides its input is for."""
        for i, op in enumerate(ops):
            with self.people.on_step(partial(_step_side, self, ops, i)):
                yield i, op

    def for_step(self, op: OpModel) -> None:
        """This context is for one step alone: names are read on the side that step is filed on."""
        self.people.step_side = partial(_step_side, self, [op], 0)

    def __post_init__(self) -> None:
        if not self.inputs.plain_words and self.cfg is not None:
            words = language_words(self.cfg.language, "quote_skip_words")
            self.inputs.plain_words = frozenset(w.casefold() for w in words)


def _step_side(ctx: Context, ops: Sequence[OpModel], index: int) -> str | None:
    """The side a step of a change is filed on, as the step stands now: that of its own project (one an earlier step
    makes is read through what it is made under), else of the item it changes. None when neither says."""
    view: Any = WithMade(ctx.store.read(), ctx.made) if ctx.made else ctx.store.read()
    op = ops[index]
    project = op.parent if isinstance(op, ProjectAddOp) else getattr(op, "project", None)
    while found := referenced(project):
        earlier = ops[found[0][0]] if found[0][0] < index else None
        project, index = getattr(earlier, "parent", None), found[0][0]
    if side := sides.side_of_project(view, ctx.cfg, project):
        return side
    changed = cross_side.changed_item(op)
    return _single_side(provenance.sides_of_item(view, ctx.cfg, *changed)) if changed is not None else None


def _allowed(op: OpModel, ctx: Context) -> bool:
    """Whether the task may use the op: one of its ops, or an op an add-on's hook added to a project ending or a drop,
    which the add-on's own manifest and write scopes already bound."""
    return op.op in ctx.allowed_ops or endings.hook_key(op) in ctx.hook_ops


# ---- checks ----------------------------------------------------------------------------------------------------------


def _received_day(ctx: Context, view: Any, now: datetime | None) -> date:
    """The day the input came, which a date with no year is read from: its source's received day, else the day its
    request was made. With no request to date it (the person's own edit), the person's today."""
    from engine.facts import received_on

    here = zone(ctx.cfg)
    found = received_on(view, ctx.inputs.request, ctx.inputs.source, here)
    return found if found is not None else local_day(now or datetime.fromisoformat(ctx.store.clock()), here)


def _leap_day_without_year(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A 29 February given with no year whose next one is more than a year after the input came goes back once to be
    given its year: placed silently, it would land years away. A rule on the answer's own days with no AI."""
    name = "leap-day-without-year"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off":
        return []
    received: date | None = None
    problems = []
    for i, op in enumerate(cs.ops):
        values = [getattr(op, f, None) for f in type(op).model_fields]
        leap = any(
            (isinstance(v, MonthDay) and (v.month, v.day) == (2, 29))
            or (isinstance(v, str) and v.strip().startswith("--02-29"))
            for v in values
        )
        if not leap:
            continue
        received = received or _received_day(ctx, ctx.store.read(), None)
        nearest = with_year(MonthDay(2, 29), received, past=bool(getattr(op, "past", False)))
        if abs((nearest - received).days) > 366:
            problems.append(
                Problem(
                    name,
                    level,
                    i,
                    f"op {i} gives 29 February with no year, and the nearest one is {nearest.year}: give the year if "
                    "the input means that one, or the day it means (28 February or 1 March).",
                )
            )
    return problems


#: How many days a span of days away given with no year may run into the next year before it is asked about.
log = logging.getLogger(__name__)

AWAY_SPAN_ACROSS_YEAR_DAYS = 62


def _away_span_too_long(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """Days away given with no year whose last day comes before the first in the year ("Dec 20 to Dec 5") read as
    running into the next year; past `AWAY_SPAN_ACROSS_YEAR_DAYS` that is almost always a slip, so the answer goes back
    once to give the years or the days meant. "Dec 20 to Jan 5" crosses the year and is left alone."""
    name = "away-span-long"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off":
        return []
    problems = []
    for i, op in enumerate(cs.ops):
        if not (isinstance(op, PersonAwayOp) and isinstance(op.start, MonthDay) and isinstance(op.end, MonthDay)):
            continue
        if (op.end.month, op.end.day) >= (op.start.month, op.start.day):
            continue
        first = date(2001, op.start.month, min(op.start.day, 28 if op.start.month == 2 else op.start.day))
        last = date(2002, op.end.month, min(op.end.day, 28 if op.end.month == 2 else op.end.day))
        days = (last - first).days + 1
        if days > AWAY_SPAN_ACROSS_YEAR_DAYS:
            problems.append(
                Problem(
                    name,
                    level,
                    i,
                    f"op {i} gives days away from {op.start} to {op.end} with no year: that runs {days} days, into the "
                    "next year. Give the years if that is meant, or the days the input means.",
                )
            )
    return problems


#: The fields `record.set` may give a day with no year (`--MM-DD`), which the applier gives its year.
YEARLESS_FIELDS = frozenset({"due", "target"})


def with_years(cs: ChangesetIn, ctx: Context, now: datetime | None = None) -> ChangesetIn:
    """Each date an op gives as a month and day with no year (`--MM-DD`) becomes a full date (`engine/dates.py`): the
    next such day on or after the day the input came, or the latest on or before it when the op says the input reports
    it as already happened (`past`). A range's end is the first such day on or after its start. It covers `event.add`
    and `event.set` (start, end), `action.add`, `action.move` and `action.unhold` (due), `fact` (on), `project.add`
    (target), `person.away` (start, end, as a range), `fact` (as_of, looking back), `action.repeat` (start) and
    `record.set` on a day field (`YEARLESS_FIELDS`) or `remind_at` (at 09:00 in the person's zone when no time is
    given). The same
    changeset always gives the same result, so a check and the apply that follows see the same ops, and the record and
    the ledger always hold full dates."""
    view = ctx.store.read()
    ops = list(cs.ops)
    received: date | None = None
    for i, op in enumerate(ops):
        if isinstance(op, (EventAddOp, EventSetOp)):
            if not any(v is not None and is_month_day_maybe_timed(v) for v in (op.start, op.end)):
                continue
            received = received or _received_day(ctx, view, now)
            start, end = op.start, op.end
            if isinstance(op, EventSetOp) and start is None:
                # A new end alone is read from the start the entry already has.
                kept = view.get("event", op.id)
                start = kept.data["start"] if kept is not None else None
            first, last = resolve_range(start, end, received, past=op.past)
            if isinstance(op, EventSetOp) and op.start is None:
                first = None
            ops[i] = op.model_copy(update={"start": first, "end": last})
        elif isinstance(op, (ActionAddOp, ActionMoveOp, ActionUnholdOp)) and isinstance(op.due, MonthDay):
            received = received or _received_day(ctx, view, now)
            ops[i] = op.model_copy(update={"due": with_year(op.due, received, past=op.past)})
        elif isinstance(op, FactOp) and (isinstance(op.on, MonthDay) or isinstance(op.as_of, MonthDay)):
            received = received or _received_day(ctx, view, now)
            # "As of" looks back: the latest such day on or before the input.
            ops[i] = op.model_copy(
                update={
                    "on": with_year(op.on, received, past=op.past) if isinstance(op.on, MonthDay) else op.on,
                    "as_of": with_year(op.as_of, received, past=True) if isinstance(op.as_of, MonthDay) else op.as_of,
                }
            )
        elif isinstance(op, PersonAwayOp) and (isinstance(op.start, MonthDay) or isinstance(op.end, MonthDay)):
            # Days away are a range, like a calendar entry's: its end is the first such day on or after its start.
            received = received or _received_day(ctx, view, now)
            first, last = resolve_range(
                str(op.start), str(op.end) if op.end is not None else None, received, past=op.past
            )
            ops[i] = op.model_copy(
                update={"start": date.fromisoformat(first), "end": date.fromisoformat(last) if last else None}
            )
        elif (
            isinstance(op, RecordSetOp)
            and op.field in YEARLESS_FIELDS
            and isinstance(op.value, str)
            and is_month_day(op.value)
        ):
            received = received or _received_day(ctx, view, now)
            ops[i] = op.model_copy(update={"value": with_year(parse_month_day(op.value), received).isoformat()})
        elif (
            isinstance(op, RecordSetOp)
            and op.field == "remind_at"
            and isinstance(op.value, str)
            and is_month_day_maybe_timed(op.value)
        ):
            # A reminder with no year is the next such day, at its time in the person's own zone when none is given.
            received = received or _received_day(ctx, view, now)
            day, _ = resolve_range(op.value, None, received)
            when = datetime.fromisoformat(day) if "T" in day else datetime.fromisoformat(f"{day}T09:00")
            if when.tzinfo is None:
                when = when.replace(tzinfo=zone(ctx.cfg))
            ops[i] = op.model_copy(update={"value": when.isoformat()})
        elif isinstance(op, ActionRepeatOp) and isinstance(op.start, MonthDay):
            received = received or _received_day(ctx, view, now)
            ops[i] = op.model_copy(update={"start": with_year(op.start, received)})

        elif isinstance(op, ProjectAddOp) and isinstance(op.target, MonthDay):
            # The day a project opens or is due to finish is ahead of the note that names it.
            received = received or _received_day(ctx, view, now)
            ops[i] = op.model_copy(update={"target": with_year(op.target, received)})
    return cs if ops == list(cs.ops) else cs.model_copy(update={"ops": ops})


def _without_businesses(op: OpModel, view: Any, ctx: Context) -> OpModel:
    """A to-do whose "promised to" names a business on file (a shop, a supplier) leaves it out: a business is no person,
    so it is never asked about as one. An owner that names a business is left out too while a person still owes it."""
    if not isinstance(op, ActionAddOp):
        return op
    from engine import organizations

    def business(name: str) -> bool:
        return ctx.people.resolve(name).status != "ok" and organizations.find(view, name) is not None

    promised = [n for n in op.promised_to if not business(n)]
    owners = [n for n in op.owners if not business(n)] or list(op.owners)
    if promised == list(op.promised_to) and owners == list(op.owners):
        return op
    return op.model_copy(update={"promised_to": promised, "owners": owners})


def restatements(cs: ChangesetIn, ctx: Context) -> ChangesetIn:
    """A phone number in a known sender's signature that the answer doesn't offer is added as a `person.contact` op
    (held for the person like any). An action, question, fact or note naming no project is filed under the personal or
    business side by the people it names and the sender (`engine/sides.py`, design 6.32). A promise that looks like an
    open one is never rewritten here: the `near-duplicate-promise` lint puts the question to the assistant (design
    6.33). The same changeset always gives the same result, so a check and the apply that follows see the same ops."""
    view = ctx.store.read()
    ops = list(cs.ops)
    if ctx.actor != "pm" and not ctx.confirmed_by_pm and "person.contact" in ctx.allowed_ops:
        ops += signature_contact.proposals(
            ctx.inputs.raw_input, view, ctx.cfg, ctx.people, contact_kind(ctx.cfg, "phone"), ops
        )
        ops += sender_link.proposals(
            ctx.inputs.raw_input, view, ctx.cfg, ctx.people, contact_kind(ctx.cfg, "email"), ops
        )
    forged = whose.forged(view, ctx.inputs.source)
    if ctx.actor != "pm" and not ctx.confirmed_by_pm and "record.set" in ctx.allowed_ops and not forged:
        ops += companies.signed_steps(ctx.inputs.raw_input, view, ctx.cfg, ctx.people, ops)
    if ctx.actor != "pm" and not ctx.confirmed_by_pm and forged:
        # A message that isn't from who it says tells nothing of where anybody works.
        ops = [op.model_copy(update={"org": None}) if isinstance(op, PersonAddOp) and op.org else op for op in ops]
    if ctx.actor != "pm" and not ctx.confirmed_by_pm:
        ops = [kept for op in ops if (kept := sender_link.without_their_id(op, ctx.people)) is not None]
    if ctx.actor != "pm" and not ctx.confirmed_by_pm:
        paid = _paid(ctx, view)
        if paid is not None:
            ops = receipts.without_paid_days(paid, ops)
        if "fact" in ctx.allowed_ops:
            found = _found_dates(ctx, view, ops)
            ops += [op for op in found if paid is None or not paid.settles(op.evidence.quote)]
    ops = [_without_businesses(op, view, ctx) for _, op in ctx.steps(ops)]
    if ctx.actor != "pm" and not ctx.confirmed_by_pm:
        req = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
        settled = req.data.get("project") if req is not None else None
        sorted_kind = req.data.get("mail_kind") if req is not None else None
        ops = late_cancellation.told_once(ops)
        ops = [older_news.ended_before_it_began(view, op) for op in ops]
        ops = mail_project.without_known(ops, view, ctx.cfg, ctx.inputs.source)
        ops = sides.file_by_people(
            ops,
            view,
            ctx.cfg,
            ctx.people,
            _filing_sender(ctx),
            ctx.inputs.raw_input,
            settled=settled,
            source=ctx.inputs.source,
            mail_kind=sorted_kind,
            forged=forged,
            ruled=whose.ruled(view, ctx.cfg, ctx.inputs.source),
            thread=lambda: whose.conversation_side(view, ctx.cfg, ctx.inputs.source),
        )
        ops = same_order.file_together(
            ops,
            view,
            ctx.cfg,
            ctx.inputs.raw_input,
            source=ctx.inputs.source,
            settled=settled,
            mail_kind=sorted_kind,
        )
        if settled is None:
            project = mail_project.about(view, ctx.cfg, ctx.people, ctx.inputs.source, ctx.inputs.raw_input)
            ops = mail_project.place(ops, project, view, ctx.cfg, ctx.people, _filing_sender(ctx))
            ops = project_side.suggested(ops, view, ctx)
    else:
        # Only the filing above says why an item was filed; a reason arriving any other way is not kept.
        ops = sides.without_filed_by(ops)
    return cs if ops == list(cs.ops) else cs.model_copy(update={"ops": ops})


def _as_people_are_now(cs: ChangesetIn, ctx: Context) -> ChangesetIn:
    """The changeset with the id of an entry that was joined into another (`person.same`, `organization.same`) read as
    the person or the company it is now: what a run wrote, or what waited, from before the join still finds them."""
    from engine import person_same

    view = ctx.store.read()
    if not any(person_same.joined(view, kind) for kind in person_same.JOINED_KINDS):
        return cs
    ops = list(cs.ops)
    for i, op in enumerate(ops):
        given = op.model_dump(mode="json", exclude_unset=True)
        now = given if isinstance(op, PersonSameOp | OrganizationSameOp) else person_same.followed(view, given)
        if now is not given:
            ops[i] = type(op).model_validate(now)
    return cs if ops == list(cs.ops) else cs.model_copy(update={"ops": ops})


def check(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """What is wrong with an answer, by every check (design 6.7). The checks share one read of the records: the dry run
    comes first, in a transaction of its own that sees what earlier steps made, and everything after it reads the
    workspace as it was at one moment after that. The shared read ends with the check, so the write that follows, and
    the check it makes again, read the workspace afresh."""
    with ctx.store.read_scope():
        try:
            return _checked(cs, ctx)
        finally:
            ctx.made = {}


def _checked(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    from engine import person_look

    person_look.count(ctx, cs.ops)
    cs = _without_a_reply_to_nobody(_as_people_are_now(cs, ctx), ctx)
    leap = _leap_day_without_year(cs, ctx) + _away_span_too_long(cs, ctx)
    cs = endings.wind_down(restatements(with_years(cs, ctx), ctx), ctx)
    given = cs
    ctx.earlier_dated = bill_days.dated(ctx.store.read(), ctx.cfg, cs.ops)
    problems, cs, made, changed, waiting = _validate_in_order(cs, ctx)
    ctx.made = made
    problems += _required_ops(cs, ctx)
    problems += _question_unanswered(cs, ctx)
    problems += _sender_not_confirmed(cs, ctx)
    problems += _too_many_ops(cs, ctx)
    problems += _learning_reach(cs, ctx)
    problems += _learning_evidence(cs, ctx)
    problems += _one_day_generalized(cs, ctx)
    problems += _learning_question(cs, ctx)
    problems += _miss_left_unlearned(cs, ctx)
    problems += _follow_on_reach(cs, ctx)
    problems += _guess_fit_reach(cs, ctx)
    problems += _thread_promise_unanswered(cs, ctx)
    problems += _owner_mail_unanswered(cs, ctx)
    problems += _own_promise_missed(cs, ctx)
    problems += _quoted_in_own_mail(cs, ctx)
    problems += _reply_asked_back(cs, ctx)
    problems += _promise_as_fact(cs, ctx)
    problems += _due_move_missed(cs, ctx)
    problems += _due_reading_differs(cs, ctx)
    problems += _held_gets_a_day(cs, ctx)
    problems += _undated_todo(cs, ctx)
    problems += _message_as_todo(cs, ctx)
    problems += _senders_own_project(cs, ctx)
    problems += _hold_as_note(cs, ctx)
    problems += _undecided_as_note(cs, ctx)
    problems += _kind_is_the_item(cs, ctx)
    problems += _asked_draft_missing(cs, ctx)
    problems += _note_on_the_reading(cs, ctx)
    problems += _owner_asked_after_given(cs, ctx, made, given)
    problems += _guess_not_applied(given, ctx)
    problems += _own_note_kept_nothing(given, ctx)
    problems += _promise_left_out(given, ctx)
    problems += leap
    problems += _due_on_day_off(cs, ctx)
    problems += _project_start_as_fact(cs, ctx)
    problems += _project_unfiled(cs, ctx)
    problems += _decision_from_list(cs, ctx)
    problems += _decided_as_fact(cs, ctx)
    problems += _claim_asked_of_the_person(cs, ctx)
    problems += secrets_kept.problems(cs, ctx, ctx.cfg.checks.lints.get(secrets_kept.CHECK, "off"))
    view = WithMade(ctx.store.read(), made) if made else ctx.store.read()
    plugins = ctx.store.plugins
    lints = ctx.cfg.checks.lints
    said_endings = _said_endings(cs, ctx, view)
    news_waits = _project_news_waits(cs, ctx, view)
    known_actions = view.shared_list("action")
    similarity = ctx.cfg.checks.tuning.near_duplicate_action.similarity
    names_aside = NamesAside(view)
    first_week = _FirstWeek(ctx, view, names_aside)
    assistant_names = outward.assistant_names(view, ctx.cfg.workspace.assistant_name)
    record_names = outward.not_people(view, assistant_names)
    id_prefixes = id_words.prefixes(plugins.records)
    # A title is refused only for the ids of records the run's packet showed it (any record but a change, request, run
    # or saved input when no packet says), and never for a word the input itself holds.
    id_shown = set(ctx.reads) or None
    id_given = id_words.given_ids(ctx.inputs.raw_input, ctx.inputs.note, *(w for _, w in ctx.inputs.parts))
    origin = origin_of(ctx)
    about = origin.get("about") or {}
    about_record = view.get(about["kind"], about["id"]) if about.get("kind") and about.get("id") else None
    about_project = (
        about_record.id
        if about_record is not None and about_record.kind == "project"
        else (about_record.data.get("project") if about_record is not None else None)
    )

    def refuse(i: int, check_name: str, message: str) -> None:
        problems.append(Problem(check_name, "refuse", i, message))

    pauses = (
        fact_pause.holding(view, ctx.inputs.source, ctx.inputs.request)
        if ctx.actor != "pm" and not _from_pm(view, ctx)
        else []
    )

    def lint(i: int, name: str, message: str, passage: str | None = None, guidance: str | None = None) -> None:
        severity = lints.get(name, "off")
        if severity == "return" and name in WORDING_LINTS and not _reaches_someone_else(cs.ops[i], ctx):
            severity = "warn"  # wording on an item that stays internal only warns; no fix round is spent on it
        if severity == "return" and name in OWNER_WORDING_LINTS and not _owned_by_someone_else(cs.ops[i], ctx):
            severity = "warn"  # an action only the person reads is theirs to word; the lint says so without a fix round
        if severity != "off":
            problems.append(Problem(name, severity, i, message, passage, guidance))

    for i, op in ctx.steps(cs.ops):
        name = op.op
        if not _allowed(op, ctx):
            if side_needed.waits_for_side(ctx, name):
                ctx.outward_refused = True
                refuse(i, "allowed-ops", side_needed.NOT_HERE.format(op=name))
            else:
                refuse(i, "allowed-ops", f"{name} isn't an op this task may use")
            continue
        if isinstance(op, QuestionAddOp) and side_needed.asks_someone_else(ctx, op):
            ctx.outward_refused = True
            refuse(i, "allowed-ops", side_needed.NOT_TO_OTHERS)
            continue
        # The outward act (design 6.12): only the person says yes, only the publisher records what happened outside,
        # and content from outside never adds an act or a recipient.
        if name in ACT_OPS:
            if isinstance(op, ActApproveOp):
                if op.by_standing is None and ctx.actor != "pm":
                    refuse(
                        i,
                        "act-approval",
                        "only the person's own yes approves an act; the assistant and add-ons may only draft",
                    )
                    continue
                if op.by_standing is not None:
                    # The one approval that isn't a click on the act: the engine's reminders, under the standing yes,
                    # for an act that matches it in every respect (checked here, not by the caller).
                    why = (
                        "only the engine's reminders approve under a standing yes"
                        if ctx.actor != "reminders"
                        else standing_yes.approval_problem(
                            ctx.store, ctx.cfg, view, ctx.people, view.get("act", op.id), op.by_standing
                        )
                    )
                    if why is not None:
                        refuse(i, "act-approval", why)
                        continue
            if isinstance(op, ActDraftOp) and (
                why := standing_yes.draft_problem(ctx.store, ctx.cfg, view, ctx.people, ctx.actor, op)
            ):
                refuse(i, "act-reminder", why)
                continue
            if isinstance(op, ActDraftOp) and op.week is not None and ctx.actor != "pm":
                refuse(i, "act-week", "only the person drafts the week's message from the briefing")
                continue
            if name in ACT_PUBLISHER_OPS and ctx.via != "publisher":
                refuse(i, "act-publisher-only", f"{name} is the publisher's alone: it records what happened to an act")
                continue
            # The person's own Ask may ask for a draft even when the record it is opened on holds words from outside
            # (the run is then marked untrusted): the draft is still held for their yes on its exact words and
            # recipients. Anything else untrusted never drafts or edits one.
            if (
                name in ("act.draft", "act.edit")
                and ctx.actor != "pm"
                and ctx.inputs.trust == "untrusted"
                and not (name == "act.draft" and _asked_by_pm(view, ctx))
            ):
                refuse(
                    i,
                    "act-from-outside",
                    "content from outside never adds an act or a recipient: the person drafts it, or says to",
                )
                continue
            # An assistant's run drafts a message only from the person's own words (a note they typed, an Ask): a run
            # on anything else, trusted or not, never drafts one by itself.
            if name == "act.draft" and ctx.actor == "assistant" and not _asked_by_pm(view, ctx):
                refuse(
                    i,
                    "act-from-outside",
                    "a message is drafted only from the person's own words; this input isn't, so keep the writing as "
                    "a to-do for the person",
                )
                continue
            if (
                isinstance(op, ActDraftOp)
                and ctx.actor != "pm"
                and (why := draft_offer.draft_problem(ctx, view, op, cs.ops))
            ):
                refuse(i, "act-offer-recipient", why)
                continue
            if isinstance(op, ActDraftOp) and ctx.actor != "pm" and (why := acts.stranger_problem(ctx, op)) is not None:
                refuse(i, "act-recipient", why)
                continue
            if isinstance(op, ActDraftOp) and ctx.actor != "pm" and op.target.kind == "message":
                _single_out(i, op.parts.values(), singling_out.group_of(ctx.people, acts.op_recipients(op)), ctx, lint)
            if (
                isinstance(op, ActDraftOp)
                and ctx.actor != "pm"
                and op.target.kind == "message"
                and op.target.what in acts.SUBJECT_ACTIONS
                and not acts.has_text(op.parts.get("subject"))
            ):
                lint(
                    i,
                    "message-without-subject",
                    "the message has no subject: propose one in the draft's subject part, since a message can't be "
                    "approved without one",
                )
            if (
                isinstance(op, ActDraftOp)
                and op.target.kind == "message"
                and (
                    why := acts.content_problem(
                        acts.channel_of(ctx.store.plugins, op.channel), op.target.what, op.parts
                    )
                )
            ):
                refuse(i, "act-content", f"{why} (a message has a subject part and a body part)")
                continue
            if isinstance(op, ActDraftOp) and op.reminder is None and op.notice is None:
                if (why := _facts_stated_problem(op, view)) is not None:
                    refuse(i, "inferred-fact", why)
                    continue
                for late in fact_use.stale(
                    view, ctx.cfg, op.facts, local_day(datetime.fromisoformat(ctx.store.clock()), zone(ctx.cfg))
                ):
                    lint(
                        i,
                        "stale-fact",
                        ctx.cfg.language.messages.stale_fact.format(
                            fact=late.fact.data["text"], as_of=late.as_of.isoformat(), days=late.days, limit=late.limit
                        ),
                    )
            if isinstance(op, (ActDraftOp, ActEditOp)):
                held = view.get("act", op.id) if isinstance(op, ActEditOp) else None
                drawn = (
                    [*op.sources, *([op.in_reply_to] if op.in_reply_to else []), *acts.run_sources(view, ctx, op)]
                    if isinstance(op, ActDraftOp)
                    else (held.data["sources"] if held is not None else [])
                )
                who = acts.op_recipients(op)
                if who and (why := acts.audience_problem(view, ctx.people, drawn, who)) is not None:
                    refuse(i, "audience", why)
                    continue
        # The person's own note saying they already asked is theirs to file; outside content never is.
        if (
            name in PERSON_ONLY_OPS
            and ctx.actor != "pm"
            and not (name in ENGINE_OPS and ctx.actor == "engine")  # `apply_as_engine`, which checks what it does
            and not (name == "question.mark_sent" and _from_pm(view, ctx))
            and not (isinstance(op, (QuestionUpdateOp, QuestionKeepOpenOp)) and _judging_answer(view, ctx, op.id))
        ):
            refuse(i, "person-only", f"only the person can use {name}")
            continue
        # A document the person said is still being edited yields facts only until they say it is ready.
        if pauses and name in fact_pause.PAUSED_OPS:
            refuse(i, "paused", fact_pause.refusal(pauses[0], name))
            continue
        # What others read never names the assistant, whoever wrote it but the person on their own screen.
        # A name that is also someone's in People is theirs there, so it is not checked.
        if ctx.actor != "pm" and (why := outward.op_problem(op, record_names)) is not None:
            refuse(i, "names-assistant", why)
            continue
        # A title is never a record's id: an id is how the product refers to a record, not a word for a person.
        if ctx.actor != "pm" and (why := id_words.id_problem(op, view, id_prefixes, id_shown, id_given)) is not None:
            refuse(i, "id-in-title", why)
            continue
        if isinstance(op, (TextEditOp, TextProposeOp, TextDraftOp)):
            why = _text_target(ctx.store, view, op.record.kind, op.record.id, op.field)
            if why:
                refuse(i, "targets", why)
                continue
        if isinstance(op, TextCopyOp):
            why = _text_target(ctx.store, view, op.source.kind, op.source.id, op.source_field) or _text_target(
                ctx.store, view, op.record.kind, op.record.id, op.field
            )
            if why:
                refuse(i, "targets", why)
                continue
            if view.get(op.source.kind, op.source.id).version != op.source_version:
                refuse(i, "record-changed", f"{op.source.kind} {op.source.id} changed since it was read")
                continue
        if isinstance(op, (TextAcceptOp, TextDiscardOp)):
            pending = view.get("text_version", op.version)
            if pending is None or pending.data["status"] != "pending":
                refuse(i, "targets", f"{op.version} isn't a version waiting for review")
                continue
            if pending.version != op.read_version:
                refuse(i, "record-changed", f"{op.version} changed since it was reviewed")
                continue
        if isinstance(op, RecordDeleteOp):
            if op.record.kind == secret_marks.KIND:
                # What says that something is a password is changed by the person's own two steps alone.
                refuse(i, "targets", "a password or code is changed in the list of them")
                continue
            target = view.get(op.record.kind, op.record.id)
            if target is None or target.version != op.read_version:
                refuse(i, "record-changed", f"{op.record.kind} {op.record.id} is gone or changed since it was read")
                continue
            # A record an earlier op of this change edits may no longer refer to it; the delete itself looks again,
            # after those ops, and refuses while anything still does.
            edited = {key for j, by_op in changed.items() if j < i for key in by_op}
            users = [u for u in ctx.store.plugins._referrers(view)(op.record.kind, op.record.id) if u not in edited]
            if users:
                refuse(
                    i,
                    "still-referred-to",
                    f"{op.record.kind} {op.record.id} is still referred to by {users[0][0]} {users[0][1]}",
                )
                continue
        if isinstance(op, StageMoveOp):
            from engine.stages import validate_move, wording

            # A move the person's own words don't spell out is a proposal, never consent.
            messages = [wording(ctx.cfg, "confirm")]
            try:
                validate_move(ctx.store, op, view)
            except StoreError as err:
                messages.append(str(err))
            if len(messages) > 1 or not _stage_is_said(view, ctx, op):
                problems.append(Problem("stage-confirm", "hold", i, "; ".join(messages)))
        if isinstance(op, FactOp) and (why := _fact_problem(op, ctx)) is not None:
            refuse(i, "targets", why)
        if isinstance(op, FactOp) and op.repeats and (why := _repeats_problem(op, ctx, view)) is not None:
            refuse(i, "targets", why)
        if (
            isinstance(op, FactOp)
            and ctx.actor != "pm"
            and not ctx.confirmed_by_pm
            and not op.repeats
            and not op.supersedes
            and (known := same_order.likely_repeat(view, ctx.cfg, op.model_dump(mode="json"))) is not None
            and known.id not in fact_join.secret_ids(ctx.store, ctx.cfg)  # its words would stand in this run
        ):
            # Whether two facts are one is the assistant's to say: it is asked once, and its answer stands.
            lint(
                i,
                "fact-repeated",
                f"{known.id} on file says: {known.data['text']} If this only says it again, give {known.id} in "
                f"repeats. If it says more, write the whole fact and give {known.id} in supersedes. If it is about "
                "something else (another thing, edition or day), leave it as it is.",
            )
        if isinstance(op, FactOp) and (sender := _notice_sender(ctx)) is not None:
            # The words of a code or security notice only hint that nothing here is worth keeping: the assistant is
            # asked once and its answer stands (design 6.33).
            lint(
                i,
                "fact-from-notice",
                f"This came from an automated notice ('{sender}'): keep the fact only if it is something the person "
                "needs to know.",
            )
        if isinstance(op, FactOp) and ctx.actor != "pm" and not ctx.confirmed_by_pm:
            tuning = ctx.cfg.checks.tuning.raw_fact
            if (
                copied := fact_wording.raw_run(
                    op.text,
                    f"{op.evidence.quote}\n{ctx.inputs.raw_input}",
                    min_words=tuning.min_words,
                    copied_share=tuning.copied_share,
                    caps_run=tuning.caps_run,
                    label_run=tuning.label_run,
                )
            ) is not None:
                lint(
                    i,
                    "fact-is-raw-run",
                    f"the fact reads as a run of the source: {copied}. Write it as one plain sentence that says what "
                    "is true (what, who, which day), and keep the exact words as its evidence",
                )
        if isinstance(op, FactOp) and op.about and (why := _about_problem(op.about, ctx, view)) is not None:
            refuse(i, "targets", why)
        # evidence
        evidence = _evidence(op)
        needs = (
            name in NEEDS_EVIDENCE
            or (isinstance(op, RecordSetOp) and op.field in EVIDENCE_FIELDS)
            # Where a project stands is shown with the words it rests on, whoever wrote them; what already waits comes
            # in with the person's yes as it was asked.
            or (
                isinstance(op, RecordSetOp)
                and op.kind == "project"
                and op.field in project_news.FIELDS
                and not ctx.confirmed_by_pm
            )
            # What someone else's input says a to-do or a person is never rewrites it without the input's own words.
            or (isinstance(op, RecordSetOp) and ctx.inputs.trust != "trusted" and op.field in OUTSIDE_EVIDENCE_FIELDS)
            # A status is an evidence field wherever it is set: one nobody stated stays unknown.
            or (isinstance(op, ProjectAddOp) and op.status is not None)
        )
        # Evidence backs claims taken from inputs; the person's own change (actor pm) isn't one.
        if needs and evidence is None and ctx.actor != "pm":
            refuse(i, "evidence", f"{name} needs evidence: the exact words from the input that justify it")
        if (unsaid := _unsaid_urgency(op, ctx)) is not None:
            refuse(i, "evidence", unsaid)
        if evidence is not None and _cited(view, ctx, op, evidence.quote) is None:
            refuse(i, "evidence", _quote_problem(evidence.quote, ctx, "input"))
        elif evidence is not None and _unasked(ctx) and ctx.inputs.only_found(evidence.quote):
            refuse(
                i,
                "found-words",
                "these words are in something read before, not in what the person asked: answer from them, and add or "
                "change nothing because of them. For a step the person did ask for, quote the words they asked with",
            )
        elif (
            evidence is not None
            and isinstance(op, FactOp)
            and ctx.actor != "pm"
            and not ctx.confirmed_by_pm
            and shares_nothing(evidence.quote, op.text, ctx.inputs.plain_words)
            and not any(brief_answer(evidence.quote, text) for text in ctx.inputs.texts())
        ):
            lint(
                i,
                "evidence-fit",
                "the quote shares no word with this fact: quote the words that say it, or leave the fact out",
            )
        if (unasked := _not_asked_for(view, ctx, op, evidence)) is not None:
            said = sides.word(ctx.cfg, unasked)
            problems.append(Problem(ask_steps.CHECK, "return", i, said, guidance=ask_steps.GUIDANCE[unasked]))
        if ctx.actor != "pm" and (why := correspondents.wait_problem(ctx, op)) is not None:
            problems.append(Problem(correspondents.ANSWER_IS_HERE, "return", i, why))
        if isinstance(op, AnswerOp):
            nowhere = [c for c in op.cites if ctx.inputs.evidence_source(c.quote) is None]
            # Beside words that stand nowhere, the question's own words back nothing: they only ask.
            backed = any(c not in nowhere and ctx.inputs.beyond_the_question(c.quote) for c in op.cites)
            for cite in nowhere:
                why = _quote_problem(cite.quote, ctx, "material")
                if not backed:
                    refuse(i, "evidence", why)  # an answer rests on words that are there
                else:
                    lint(i, "answer-part-unbacked", f"{why}, or leave out what only it says")
        if isinstance(op, SettingProposeOp):
            why = setting_problem(ctx.store, op.setting, op.value)
            if why:
                refuse(i, "targets", why)
        if name in KNOWLEDGE_OPS and (why := knowledge.problem(view, op)) is not None:
            refuse(i, "targets", why)
        if name == "lesson.add" and ctx.actor != "pm" and proposals.single_value(op.text):
            refuse(
                i,
                "single-value",
                "a number or code from one item is a fact about that item, not a lesson: state what holds for the "
                "next one, or propose nothing",
            )
        if (
            ctx.inputs.trust == "untrusted"
            and isinstance(op, RecordSetOp)
            and op.kind == "question"
            and op.field in ("title", "text")
        ):
            refuse(
                i,
                "outside-reword",
                "only the person rewords a question; add what the input says as a note on the question (note with "
                "its question id), quoting both when it contradicts",
            )
        if ctx.inputs.trust == "untrusted" and isinstance(op, RoutingAddOp) and op.person is not None:
            sender = _reporter(ctx)
            if op.person == ctx.people.pm or (not op.negative and sender is not None and op.person == sender):
                refuse(
                    i,
                    "outside-routing",
                    "content from outside never routes work away from the person: record what it asks as a fact and "
                    'ask the person one decision; a sender\'s own "not me, ask someone else" is the only routing it '
                    "may propose",
                )
        if isinstance(op, RoutingAddOp) and not (ctx.actor == "pm" or ctx.confirmed_by_pm or _from_pm(view, ctx)):
            discarded = proposals.discarded_routing(
                view,
                op.topic,
                op.person,
                op.team,
                op.negative,
                ctx.cfg.dispatch.knowledge.routing_match,
            )
            if discarded is not None:
                on = day_of(discarded[1], zone_of(ctx.cfg))
                refuse(
                    i,
                    "discarded-routing",
                    f"{discarded[0].id} said the same and you said no on {on}; only your own words bring it back",
                )
        reach = getattr(op, "applies_to", None)
        if reach is not None and (why := reach_problem(reach, reach_choices(plugins), plugins.records)) is not None:
            refuse(i, "targets", why)
        if isinstance(op, ReportDraftOp) and learn.rule_in_report(ctx.cfg, op.title, op.text) is not None:
            refuse(
                i,
                "rule-not-report",
                "This reads as a standing rule for the assistant, not a request for a change to the product. Don't "
                "report it to the maintainers: propose it as a rule, which waits for the person.",
            )
        if isinstance(op, ReportDraftOp) and ctx.actor != "pm" and (request := _request_data(ctx)).get("previous"):
            from engine.corrections import report_names_item

            if not report_names_item(ctx.store, request, f"{op.title} {op.text}"):
                lint(
                    i,
                    "report-without-data",
                    "The person sent work back, so a report must first say what the data shows: name the item it is "
                    "about, as it is now. If the data doesn't match their correction, ask them one question with "
                    "what you found instead of reporting.",
                )
        # targets
        for project in _projects_of(op):
            if view.get("project", project) is None:
                made_here = any(isinstance(o, ProjectAddOp) for o in cs.ops)
                refuse(
                    i,
                    "targets",
                    f"there is no project {project}: a project proposed in this answer has no id yet, so give its "
                    'target day and who runs it on the "project.add" itself, and file the rest with no project'
                    if made_here
                    else f"there is no project {project}",
                )
        # The assistant never links records across sides: a run on a side refuses it, a run on no side waits for the
        # person's pick of the side (design 6.18).
        problems += cross_side.problems(view, ctx.cfg, ctx, i, op)
        if isinstance(op, EventAddOp) and op.start is not None and (why := entry_problem(op.start, op.end)) is not None:
            refuse(i, "targets", f"calendar entry {op.title!r}: {why}")
        if isinstance(op, EventAddOp) and op.delivery is not None and ctx.actor != "pm":
            for number in order_numbers.not_written(op.delivery, ctx.inputs.texts(), view):
                lint(
                    i,
                    "number-as-written",
                    f"the number {number} stands nowhere in the input, not in its words and not in a link address: "
                    "copy it digit for digit, or leave it out",
                )
        on_a_todo = isinstance(op, (ActionCloseOp, ActionMoveOp, ActionPartOp, ActionNewsOp, ActionHoldOp)) or (
            isinstance(op, RecordSetOp) and op.kind == "action" and op.field in ("text", "notes")
        )
        if on_a_todo and not _persons_own(view, ctx, op):
            about = view.get("action", op.id)
            step = [*_texts(op), evidence.quote if evidence is not None else None]
            others = language_words(ctx.cfg.language, "other_number_words")
            given = _orders_given(ctx, others)
            if not order_numbers.orders(step, others) and len(given) > 1 and evidence is not None:
                # A message that names several orders is about the one beside the words quoted from it.
                given = order_numbers.nearest(ctx.inputs.texts(), evidence.quote, given)
                step += given.values()
            judged = {"others": others, "message": given}
            apart = order_numbers.another_order(about.data["text"], step, **judged) if about is not None else None
            if apart is not None and (
                known := _another_companys_references(view, ctx, about) & _ties(view, ctx, about)
            ):
                apart = order_numbers.another_order(about.data["text"], step, known, **judged)
            if (
                apart is not None
                and not _names_its_order(view, ctx, about, step)
                and not _its_carriers_parcel(view, ctx, about)
            ) or (apart is None and (apart := _ends_another_matter(view, ctx, op, about, step)) is not None):
                said = sides.word(ctx.cfg, "hold.another_order")
                lint(i, ANOTHER_ORDER, said.format(theirs=apart[0], mine=apart[1]))
        if isinstance(op, SCHEDULE_OPS) and ctx.actor != "pm" and _request_data(ctx).get("source_invitation"):
            refuse(
                i,
                "from-deleted-mail",
                "this is an invitation in mail that was deleted, so it is read for learning only and puts no meeting "
                "on the schedule and changes none: leave the calendar entry out",
            )
        if isinstance(op, RecordSetOp) and op.field == "remind_at" and op.value and ctx.actor != "pm":
            reminded = view.get(op.kind, op.id) if op.kind in deleted_reminders.KINDS else None
            if deleted_reminders.refused(_request_data(ctx), reminded.data if reminded is not None else None):
                refuse(
                    i,
                    "from-deleted-mail",
                    "this mail was deleted, so no reminder is set from it: leave the reminder out. Only a booking, an "
                    "appointment or a delivery it confirms may have one",
                )
        if isinstance(op, EventAddOp) and op.series is not None and view.get("series", op.series) is None:
            refuse(i, "targets", f"there is no series {op.series}")
        if isinstance(op, EventAddOp) and op.repeat is not None:
            if ctx.actor != "pm":
                refuse(i, "targets", "only you make a calendar entry repeat")
            elif op.start is None or (
                op.repeat.until is not None and op.repeat.until < day_text(op.start, zone(ctx.cfg))
            ):
                refuse(i, "targets", f"calendar entry {op.title!r}: it can't stop repeating before it starts")
        if isinstance(op, EventAddOp) and op.role is not None and ctx.actor != "pm" and not _from_pm(view, ctx):
            # The person's own note saying they run or attend it says so; outside content never does.
            refuse(i, "targets", "only you say whether you run or attend a calendar entry")
        if isinstance(op, EventSetOp):
            entry = view.get("event", op.id)
            if entry is None:
                refuse(i, "targets", f"there is no calendar entry {op.id}")
            elif (why := entry_problem(op.start or entry.data["start"], op.end or entry.data.get("end"))) is not None:
                refuse(i, "targets", f"calendar entry {op.id}: {why}")
        if isinstance(op, (FactOp, ActionAddOp, QuestionAddOp)) and (
            why := series_module.item_problem(view, op.event, op.series)
        ):
            refuse(i, "targets", why)
        if isinstance(op, EventGuestsOp) and (why := event_guests_problem(view, ctx, op)) is not None:
            refuse(i, "targets", why)
        if isinstance(op, EventCancelOp) and (why := event_cancel_problem(view, ctx, op)) is not None:
            refuse(i, "targets", why)
        elif isinstance(op, EventCancelOp) and ctx.actor == "assistant" and not ctx.confirmed_by_pm:
            found = cancel_match(
                view,
                ctx,
                view.get("event", op.id),
                op.evidence.quote,
                day_of(view.get("event", op.id).data["start"], zone(ctx.cfg)),
                over=held_lapse.day_over(view, ctx.cfg, op.model_dump(exclude_none=True), datetime.now(UTC)),
            )
            if found is not None and found[0] == "refuse":
                refuse(i, "targets", found[1])
            elif found is not None:
                problems.append(Problem("cancel-match", "hold", i, found[1]))
        if isinstance(op, ActionTieOp):
            why = action_tie_problem(view, op)
            if why:
                refuse(i, "targets", why)
            elif evidence is not None and not _shares_words(
                evidence.quote, f"{view.get('action', op.id).data['text']} {view.get('event', op.event).data['title']}"
            ):
                lint(i, "evidence-fit", f"the quote doesn't seem to be about action {op.id} or entry {op.event}")
        if isinstance(op, SeriesAddOp):
            for entry in op.events:
                found = view.get("event", entry)
                if found is None:
                    refuse(i, "targets", f"there is no calendar entry {entry}")
                elif found.data.get("series"):
                    refuse(i, "targets", f"calendar entry {entry} is already part of a series")
            if len(set(op.events)) != len(op.events):
                refuse(i, "targets", "a calendar entry is named twice in events")
        if isinstance(op, SeriesLinkOp) and (why := series_module.link_problem(view, op.event, op.series)):
            refuse(i, "targets", why)
        if isinstance(op, AgendaAddOp) and (why := agenda_module.problem(view, op)):
            refuse(i, "targets", why)
        if isinstance(op, ActionCloseOp):
            target = view.get("action", op.id)
            if target is None:
                refuse(i, "targets", f"there is no action {op.id}")
            elif target.data["status"] == "done":
                refuse(i, "targets", f"action {op.id} is already done")
            elif target.data["status"] == "dropped":
                refuse(i, "targets", f"action {op.id} was dropped, so it can't be closed")
            elif evidence is not None and not _about_action(evidence.quote, target, view, ctx):
                lint(i, "evidence-fit", f"the quote doesn't seem to be about action {op.id}")
        if isinstance(op, ActionCloseOp) and ctx.actor != "pm" and not ctx.confirmed_by_pm:
            for todo, tie in _left_behind(view, ctx, cs, op):
                lint(
                    i,
                    "goes-with-it",
                    f"This ends {op.id}, and {todo.id} is still open and {tie}. "
                    f'If it was only for this, propose "action.drop" on {todo.id} too, quoting the same words. '
                    "If it goes on by itself, answer the same again.",
                )
        if isinstance(op, (ActionMoveOp, ActionPartOp, ActionNewsOp)):
            why = action_hold_problem(view, op)
            if why:
                refuse(i, "targets", why)
            elif evidence is not None and not _about_action(
                evidence.quote, about := view.get("action", op.id), view, ctx
            ):
                heard = (
                    " ".join(n["text"] for n in about.data.get("news") or []) if isinstance(op, ActionNewsOp) else ""
                )
                if not _shares_words(evidence.quote, heard):  # news may follow on news: a carrier's answer to a request
                    lint(i, "evidence-fit", f"the quote doesn't seem to be about action {op.id}")
        if isinstance(op, ActionRepeatOp):
            from engine import repeats

            if op.id.startswith("@"):
                why = _repeat_ref_problem(cs.ops, i)
            elif op.words is not None:
                why = None  # read in order, against what the earlier ops made (`_validate_in_order`)
            else:
                why = repeats.problem(view, op, _day_given_earlier(cs.ops, i, op.id))
            if why:
                refuse(i, "targets", why)
            elif not _persons_own(view, ctx, op) and not _repeat_is_said(view, ctx, op):
                # A repeat an input's words don't plainly give this to-do is asked about, like an ending is.
                said = f' The words: "{" ".join(op.words.split())}".' if op.words else ""
                problems.append(Problem("repeat-confirm", "hold", i, REPEAT_WAITS + said))
        if i in news_waits:
            problems.append(Problem(news_waits[i][0], "hold", i, news_waits[i][1]))
        answered = isinstance(op, ActionCloseOp) and _answers_an_ask(view, ctx, op)
        if not answered and (suggested := endings.suggestion(op, ctx)) is not None:
            # What the quoted words suggest about how it ended is put to the assistant once; it decides (design 6.33).
            lint(i, "ending-reading", suggested)
        if (
            endings.ends_project(view, op)
            or (isinstance(op, (ActionDropOp, QuestionDropOp)) and op.reason == endings.PROJECT_ENDED)
        ) and not (_persons_own(view, ctx, op) or i in said_endings or i in news_waits):
            # A project ending an input's words don't plainly say, or that would end something of the person's, is one
            # question with every drop it brings.
            problems.append(Problem(endings.PROJECT_ENDING_CHECK, "hold", i, endings.PROJECT_ENDING_WAITS))
        waits_for = ctx.hook_ops.get(endings.hook_key(op))
        if waits_for is not None and not (_persons_own(view, ctx, op) or i in said_endings or i in news_waits):
            # What an add-on closes with a project's ending or a dropped action waits like the ending or drop itself.
            if waits_for == endings.ENDING_HOOK:
                problems.append(Problem(endings.PROJECT_ENDING_CHECK, "hold", i, endings.PROJECT_ENDING_WAITS))
            else:
                problems.append(Problem("ending-confirm", "hold", i, ENDING_WAITS))
        since, unsure = _heard_since(view, ctx, op), _order_unknown(view, ctx, op)
        if (
            isinstance(op, ENDING_OPS)
            and i not in said_endings
            and i not in news_waits
            and not _persons_own(view, ctx, op)
            and not _own_note_op(view, ctx, op)
            and not _resumes_what_it_corrects(view, ctx, op)
            and not _splits_what_it_corrects(view, ctx, cs, op)
            and (since or unsure or not _words_say(view, ctx, op))
        ):
            # An ending or a move is asked about when only a match suggests it (design 6.33), and an ending also when
            # the same correspondent wrote about the to-do again later, or which message is newer can't be told.
            why = sides.word(ctx.cfg, "hold.heard_since") if since else ENDING_WAITS
            problems.append(Problem("ending-heard-since" if since else "ending-confirm", "hold", i, why))
        elif not ctx.confirmed_by_pm and _pasted_ends_another(view, ctx, op):
            problems.append(Problem("pasted-ending", "hold", i, PASTED_ENDING_WAITS))
        elif not ctx.confirmed_by_pm and _handed_in_drop(view, ctx, op):
            problems.append(Problem("pasted-ending", "hold", i, PASTED_DROP_WAITS))
        if (said_not := _note_says_not_to(view, ctx, op)) is not None:
            # The person's own "not" beside the ending word: nothing is ended, and what could mean either is asked.
            part, either = said_not
            if either:
                problems.append(Problem("either-way", "hold", i, EITHER_WAY_WAITS))
            else:
                refuse(i, "said-not-to", SAID_NOT_TO.format(part=part))
        if isinstance(op, ENDING_OPS) and ctx.actor != "pm" and not ctx.confirmed_by_pm and op.id in _taken_back(ctx):
            refuse(i, "said-not-to", TAKEN_BACK.format(id=op.id))
        if isinstance(op, (ActionHoldOp, ActionDropOp)):
            why = action_hold_problem(view, op)
            if not why and isinstance(op, ActionHoldOp) and op.on:
                why = blocker_problem(view, op.id, op.on)
            if not why and isinstance(op, ActionHoldOp) and op.until:
                held_from = local_day(datetime.fromisoformat(ctx.store.clock()), zone(ctx.cfg))
                if op.until <= held_from:
                    why = f"the day it comes back, {op.until.isoformat()}, isn't after today"
            if why:
                refuse(i, "targets", why)
            elif (
                evidence is not None
                and not _shares_words(evidence.quote, view.get("action", op.id).data["text"])
                and not (isinstance(op, ActionDropOp) and _ends_with_another(cs, op))
            ):
                lint(i, "evidence-fit", f"the quote doesn't seem to be about action {op.id}")
            if isinstance(op, ActionDropOp) and not why and _waits_for_a_look(view, ctx, op, "action"):
                problems.append(Problem("reached-confirm", "hold", i, REACHED_WAITS))
            if isinstance(op, ActionDropOp) and not why and (op.event or op.series):
                why = agenda_module.problem(view, AgendaAddOp(event=op.event, series=op.series, action=op.id))
                if why:
                    refuse(i, "targets", why)
        if isinstance(op, ActionUnholdOp):
            why = action_unhold_problem(view, op)
            if why:
                refuse(i, "targets", why)
            elif evidence is not None:
                held = view.get("action", op.id).data
                if not _shares_words(evidence.quote, f"{held['text']} {held['on_hold']['waiting_for']}"):
                    lint(i, "evidence-fit", f"the quote doesn't seem to be about action {op.id}")
        if isinstance(op, ActionOwnersOp):
            found = view.get("action", op.id)
            if found is None:
                refuse(i, "targets", f"there is no action {op.id}")
            elif found.data["status"] not in ("open", "held"):
                refuse(i, "targets", f"action {op.id} is already {found.data['status']}")
        if isinstance(op, QuestionDoneOp):
            target = view.get("question", op.id)
            asks_owner = target is not None and (target.data.get("resolves") or {}).get("kind") == "owner"
            if asks_owner and not any(
                isinstance(o, ActionOwnersOp) and o.id == (target.data.get("resolves") or {}).get("action")
                for o in cs.ops
            ):
                # Closing a question that asks for an owner leaves the to-do with nobody: it closes only when the same
                # change gives the to-do its owners.
                refuse(
                    i,
                    "targets",
                    f"question {op.id} asks who owes a to-do: give it its owners with "
                    '"action.owners", which answers it',
                )
            if target is None:
                refuse(i, "targets", f"there is no question {op.id}")
            elif ctx.actor != "pm" and only_the_person_closes(target):
                refuse(i, "targets", ONLY_THE_PERSON_CLOSES)
            elif document_author.is_about_author(target.data):
                # Whose words a document holds is the person's press on that question, never read from any words.
                refuse(i, "targets", f"question {op.id} is answered only by the person, with its own buttons")
            elif target.data["status"] == "dropped" or (
                target.data["status"] == "answered" and not _judging_answer(view, ctx, op.id)
            ):
                refuse(i, "targets", f"question {op.id} is already closed")
            elif (why := answer_pointed.unread_problem(view, ctx.inputs.request, op.id, cs.ops)) is not None:
                # A reference in the answer that wasn't read keeps the question open, whatever else the answer says.
                refuse(i, "targets", why)
            elif (
                evidence is not None
                and not _shares_words(evidence.quote, f"{target.data['title']} {op.answer}")
                # "No" and "Yes, go ahead" share no word with the question, which holds what they are about.
                and not any(brief_answer(evidence.quote, text) for text in ctx.inputs.texts())
            ):
                lint(i, "evidence-fit", f"the quote doesn't seem to answer question {op.id}")
        if isinstance(op, QuestionKeepOpenOp):
            said = answer_pointed.check(ctx, view, op)
            if said:
                refuse(i, "targets", "; ".join(said))
                continue
        if isinstance(op, ActionReplyOp):
            why = action_reply_problem(view, op, datetime.fromisoformat(ctx.store.clock()))
            if why:
                refuse(i, "targets", why)
        if isinstance(op, (QuestionUpdateOp, QuestionMoveOp, QuestionDropOp, QuestionAskAgainOp, QuestionMarkSentOp)):
            why = question_correction_problem(ctx, view, op)
            if why:
                refuse(i, "targets", why)
            elif isinstance(op, QuestionDropOp) and _waits_for_a_look(view, ctx, op, "question"):
                problems.append(Problem("reached-confirm", "hold", i, REACHED_WAITS))
        if isinstance(op, ListMergeOp):
            from engine import lists

            why = lists.merge_problem(view, op)
            if why:
                refuse(i, "targets", why)
        if isinstance(op, WorkDraftOp):
            why = action_work.draft_problem(view, op.id)
            if why is None and not _from_pm(view, ctx) and not _own_note_op(view, ctx, op):
                why = "Only the person's own words ask for something to be drafted."
            if why:
                refuse(i, "targets", why)
        if isinstance(op, MailRestoreOp):
            from engine import set_aside

            why = set_aside.restore_problem(view, op.snapshot)
            if why:
                refuse(i, "targets", why)
        if (why := _forgotten_problem(view, op)) is not None:
            refuse(i, "targets", why)
            continue
        if isinstance(op, RecordEditOp):
            why = edit_problem(ctx.store, view, op)
            if not why and op.record.kind == "project":
                why = (
                    (
                        None
                        if ctx.side_removal
                        else sides.side_field_problem(view, ctx.cfg, op.record.id, dict(op.fields))
                    )
                    or sides.no_target_problem(view, ctx.cfg, op.record.id, dict(op.fields))
                    or _project_name_problem(view, ctx, op.record.id, dict(op.fields))
                )
            if why:
                refuse(i, "targets", why)
        if isinstance(op, RecordSetOp):
            target = view.get(op.kind, op.id)
            if target is None:
                refuse(i, "targets", f"there is no {op.kind} {op.id}")
            elif op.field not in SETTABLE[op.kind] and not (
                ctx.confirmed_by_pm and op.field == _ORG_FIELDS.get(op.kind)  # the person's answer to which one it is
            ):
                refuse(i, "targets", f"{op.kind}.{op.field} can't be changed this way")
            elif op.kind == "project" and (why := _project_set_problem(view, ctx, op)):
                refuse(i, "targets", why)
            elif op.kind == "person" and _side_problem(view, ctx.cfg, op):
                refuse(i, "targets", _side_problem(view, ctx.cfg, op))
            elif op.kind == "question" and op.field == "needed_by" and (why := _needed_by_problem(op, target, ctx)):
                refuse(i, "targets", why)
            elif op.kind == "action" and op.field == "due" and target.data.get("status") not in ("open", "held"):
                refuse(
                    i,
                    "targets",
                    f"action {op.id} is {target.data.get('status')}, so it has no day to move: a new day goes on the "
                    "open action the words are about",
                )
            else:
                try:
                    model_for(op.kind).model_validate({**target.data, op.field: op.value})
                except ValidationError as err:
                    first = err.errors()[0]
                    refuse(
                        i,
                        "targets",
                        error_problem(first, f"{op.kind}.{op.field}") or f"{op.kind}.{op.field}: {first['msg']}",
                    )
                else:
                    if op.kind == "project" and op.field == "parent" and op.value is not None:
                        why = parent_problem(view, op.id, op.value)
                        if why:
                            refuse(i, "targets", why)
                    if op.field in ("event", "series"):
                        merged = {**target.data, op.field: op.value}
                        why = series_module.item_problem(view, merged.get("event"), merged.get("series"))
                        if why:
                            refuse(i, "targets", why)
        if isinstance(op, FactOp) and op.group == dated_scan.GROUP and not _persons_own(view, ctx, op):
            # A date the rules found in an input is not the person's own words: it waits for their yes.
            problems.append(Problem("dated-confirm", "hold", i, DATED_WAITS))
        about = (
            op.person
            if isinstance(op, PersonContactOp)
            else op.id
            if isinstance(op, RecordSetOp) and op.kind == "person"
            else None
        )
        if about is not None and not _persons_own(view, ctx, op) and (why := _from_another_side(view, ctx, op, about)):
            refuse(i, "targets", why)
        elif isinstance(op, PersonContactOp):
            why = contact_problem(view, ctx.cfg, op)
            if why:
                refuse(i, "targets", why)
            elif ctx.actor != "pm" and not ctx.confirmed_by_pm and not _adds_a_way_to_reach(view, ctx, op):
                # One that isn't plainly said, or not by someone proven, waits for the person.
                linked = sender_link.is_sender_link(view, ctx.inputs.raw_input, op)
                problems.append(Problem("contact-confirm", "hold", i, SENDER_WAITS if linked else CONTACT_WAITS))
        if sender_link.is_about(op, ctx.people.other_sender) and not _persons_own(view, ctx, op):
            refuse(
                i, "targets", f"the sender is someone else with the name of {ctx.people.other_sender}: leave this out"
            )
        elif (
            isinstance(op, RecordSetOp)
            and op.kind == "person"
            and op.field == "side"
            and not _persons_own(view, ctx, op)
            and view.get("person", op.id) is not None
        ):
            problems.append(Problem("side-confirm", "hold", i, SIDE_WAITS))
        if isinstance(op, (PersonAwayOp, AwayReadOp)) and view.get("person", op.person) is None:
            refuse(i, "targets", f"there is no person {op.person}")
        if isinstance(op, AwayReadOp) and ctx.actor != "absence":
            refuse(i, "targets", "only the engine's reading of an absence calendar writes days away this way")
        if isinstance(op, WeekReadOp):
            from engine import week_ahead

            said = week_ahead.check(ctx, op)
            if said:
                refuse(i, "targets", "; ".join(said))
                continue
        if isinstance(op, WeekGoalsOp):
            from engine import week_goals

            said = week_goals.check(ctx, op)
            if said:
                refuse(i, "targets", "; ".join(said))
                continue
        if isinstance(op, RequestNeedsSideOp):
            said = side_needed.check(ctx, op)
            if said:
                refuse(i, "targets", "; ".join(said))
                continue
        if isinstance(op, FactJoinOp):
            from engine import facts_tidy

            if (why := facts_tidy.check(ctx, op)) is not None:
                refuse(i, *why)
                continue
        if isinstance(op, AreaOfferOp):
            from engine import area_offers

            said = area_offers.check(ctx, op)
            if said:
                refuse(i, "targets", "; ".join(said))
                continue
        if isinstance(op, PersonOfferOp):
            from engine import person_look

            said = person_look.check(ctx, op)
            if said:
                refuse(i, "targets", "; ".join(said))
                continue
            for entry in op.people:  # the person reads the reason: warn only, `person_look.plain_reason` rewords it
                _for_reader(
                    i,
                    entry.why,
                    ctx,
                    lambda i, name, message, p=problems: p.append(Problem(name, "warn", i, message)),
                    names_aside,
                )
        if isinstance(op, PersonKeepOfferOp):
            from engine import person_look

            said = person_look.check_keep(ctx, op)
            if said:
                refuse(i, "targets", "; ".join(said))
                continue
        if isinstance(op, PersonFactsSideOp):
            found = view.get("person", op.id)
            if found is None:
                refuse(i, "targets", f"there is no person {op.id}")
            elif why := person_facts.problem(view, ctx.cfg, found.data, op.side):
                refuse(i, "targets", why)
        # What a person is on one side is not what they are on another: the assistant's change to a person on two or
        # more sides waits for the person, who says which side it is for (design 6.34).
        if ctx.actor != "pm" and not ctx.confirmed_by_pm and (held := _person_sides_held(view, ctx, op)):
            problems.append(Problem("person-sides", "hold", i, held))
        if isinstance(op, PersonStanceOp):
            if view.get("person", op.id) is None:
                refuse(i, "targets", f"there is no person {op.id}")
            elif op.id == ctx.people.pm:
                refuse(i, "targets", "a stance is toward someone else, never yourself")
            elif ctx.actor != "pm" and not ctx.confirmed_by_pm:
                from engine.scope import stance_of

                # A proposed stance they already have changes nothing, so it is never what a correction teaches.
                if stance_of(view, ctx.cfg.steward, op.id, _single_side(_item_sides(view, ctx, op))) == op.stance:
                    refuse(
                        i,
                        "targets",
                        f"{op.id} already counts as {op.stance}, so this changes nothing: teach what the correction "
                        "says another way",
                    )
        if isinstance(op, ProjectAddOp):
            # A name is taken only within a side: the same name on another side is another project (design 5.1).
            from engine.project_names import project_name_problem

            if project_name_problem(view, ctx.cfg, op.name, op.parent) is not None:
                refuse(i, "targets", f"there is already a project called {op.name}")
            if op.parent is not None and view.get("project", op.parent) is None:
                refuse(i, "targets", f"there is no project {op.parent}")
            if op.language is not None and not re.fullmatch(LANGUAGE_TAG, op.language):
                refuse(i, "targets", f"{op.language} isn't a language tag such as en-US")
            from engine.projects import chain

            above = {p.id for p in chain(view, op.parent)} if op.parent else set()
            for child in op.children:
                if view.get("project", child) is None:
                    refuse(i, "targets", f"there is no project {child}")
                elif child in sides.side_ids(view, ctx.cfg):
                    refuse(i, "targets", sides.SIDE_IS_SETTINGS)
                elif child in above:
                    refuse(i, "targets", f"{child} can't go inside a project that is inside it")
            if len(set(op.children)) != len(op.children):
                refuse(i, "targets", "a project is named twice in children")
        if isinstance(op, ProjectAddOp):
            for r in op.roles:
                if ctx.people.resolve(r.person).status != "ok":
                    refuse(i, "targets", f"{r.person} isn't one known person, so a role can't be set for them")
        if isinstance(op, ProjectRoleOp):
            who = ctx.people.resolve(op.person)
            if sides.is_side(view, ctx.cfg, op.project):
                refuse(i, "targets", sides.SIDE_IS_SETTINGS)
            elif who.status != "ok":
                refuse(i, "targets", f"{op.person} isn't one known person, so a role can't be set for them")
        # a question or report from a run that never searched: is it already answered by what the workspace knows?
        asked = _asked_subject(op, name)
        if (
            asked is not None
            and ctx.actor != "pm"
            and ctx.searched is False
            and lints.get("already-known", "off") != "off"
        ):
            known = workspace_search.known_answer(
                ctx.store,
                asked,
                similarity=ctx.cfg.checks.tuning.already_known.similarity,
                asking_words=language_words(ctx.cfg.language, "asking_words"),
                level=ctx.data_level,
                sides=_search_sides(view, ctx, op),
            )
            if known is not None:
                lint(
                    i,
                    "already-known",
                    (
                        f"{known.id} looks like the answer: {known.text.rstrip('.')}. If it answers what was asked, "
                        "draft the reply from it in plain words to the one who asked, with nothing about facts or "
                        "records in it, and give the fact's id in reply_from."
                        if isinstance(op, ActionAddOp)
                        else f"this looks answered by {known.id}: {known.text} If it doesn't answer this, search for "
                        "what is missing before asking."
                    ),
                )
        # a draft to someone goes only to people a limited message it draws on may go to (design 6.35)
        if (isinstance(op, (QuestionAddOp, QuestionMoveOp)) or (isinstance(op, ActionAddOp) and op.reply)) and (
            why := _audience_problem(view, ctx, op)
        ) is not None:
            refuse(i, "audience", why)
        if isinstance(op, SourceLimitOp) and (found := source_limit_problem(view, ctx, op)) is not None:
            refuse(i, found[0], found[1])
        if isinstance(op, SourceWidenOp) and (why := source_widen_problem(view, ctx, op)) is not None:
            refuse(i, "targets", why)
        if isinstance(op, WatchAcceptCopyOp) and (why := accept_copy_problem(view, ctx, op)) is not None:
            refuse(i, "targets", why)
        # questions to other people
        if isinstance(op, QuestionAddOp):
            resolved = ctx.people.resolve(op.to)
            to_pm = resolved.person == ctx.people.pm
            if to_pm and ctx.actor != "pm" and answer_effect.reads_again(view, _request_data(ctx)):
                refuse(i, "question-asked-before", ASKED_ALREADY)
            if not to_pm:
                if not op.links:
                    refuse(i, "question-links", "a question to someone else needs a link to what it is about")
                for link in op.links:
                    if not _openable(link.url):
                        refuse(i, "question-links", f"{link.url} isn't a link the recipient can open")
                for written in _links_in_text(f"{op.title} {op.text}"):
                    if not _openable(written):
                        refuse(i, "question-links", f"{written} isn't a link the recipient can open")
            for why in _conflict_problems(op, ctx, view, assistant_names):
                refuse(i, "conflict-sides", why)
            if (why := _closed_question_problem(ctx, view, op, resolved.person)) is not None:
                refuse(i, "question-asked-before", why)
            _wording(i, op.title + " " + op.text, ctx, lint, names_aside, _quotes_in(op, ctx))
            _item_text(i, op.title, ctx, lint, names_aside, _quotes_in(op, ctx), asks=True)
            if not to_pm:
                _for_reader(i, op.title + " " + op.text, ctx, lint, names_aside)
            minimum = ctx.cfg.checks.tuning.several_questions.minimum
            if any(_asks(text, op, ctx) >= minimum for text in (op.title, op.text)):
                lint(
                    i,
                    "several-questions",
                    f"this asks {minimum} or more things in one question; ask each as its own question, with its own "
                    "title, so each has its own answer. The alternatives of one choice are one question: put them in "
                    "one sentence",
                )
            _vague_question(i, op, ctx, lint, names_aside, _quotes_in(op, ctx))
            if ctx.actor != "pm" and not op.term and (why := _changes_nothing(op, view, cs)) is not None:
                lint(i, "question-changes-nothing", why)
            if not to_pm and not (op.matters_for or "").strip():
                lint(
                    i,
                    "question-without-stake",
                    "a question to someone else names which of the user's decisions, designs or dated items depends on "
                    "the answer (matters_for); without one, record it as a fact and say so in the change's note",
                )
            if lints.get("question-reworded-before", "off") != "off" and (
                said := _reworded_closed_question(ctx, view, op, resolved.person)
            ):
                lint(i, "question-reworded-before", said)
            if lints.get("near-duplicate-question", "off") != "off":
                match = _near_duplicate_question(ctx, view, op.title, resolved.person, _alike_among(view, ctx, op))
                if match is not None:
                    state = "answered question" if match.data["status"] == "answered" else "open question"
                    lint(
                        i,
                        "near-duplicate-question",
                        f"looks like {state} {_alike_words(view, ctx, match, match.data['title'])}",
                    )
        if isinstance(op, ActionAddOp):
            quotes = _quotes_in(op, ctx)
            reads = words_of(op.text, quotes)
            _wording(i, op.text, ctx, lint, names_aside, quotes)
            if op.reply:
                _wording(i, op.reply, ctx, lint, names_aside, quotes)
                _for_reader(i, op.reply, ctx, lint, names_aside)
                _single_out(i, [op.reply], singling_out.group_of_message(ctx.people, ctx.inputs.raw_input), ctx, lint)
            if any(sep in reads for sep in language_words(ctx.cfg.language, "run_on_separators")):
                lint(i, "run-on-list", "the action crams several items into one line; make one action per task")
            _item_text(i, op.text, ctx, lint, names_aside, quotes)
            if not _stands_alone(without_links(op.text), ctx):
                lint(
                    i,
                    "action-stands-alone",
                    "the action leans on something the reader can't see: say what it is about, by name, so it reads "
                    'on its own ("Send the proof to the printer", not "Send it")',
                )
            if op.promised_to and len(op.owners) > 1:
                refuse(
                    i,
                    "one-owner",
                    "one promise per owner: for two people who each owe it, add one action each; for work they do "
                    'together, keep one action with both owners and leave "promised_to" out',
                )
            if (why := draft_offer.offer_problem(ctx, op)) is not None:
                refuse(i, "draft-offer", why)
            if ctx.actor != "pm" and _request_data(ctx).get("source_role") == "deleted":
                refuse(
                    i,
                    "from-deleted-mail",
                    "this mail was deleted, so it is read for the schedule and for learning only and makes no to-do, "
                    "promise or reply owed: record an appointment, booking or delivery as a calendar entry or a fact",
                )
            if ctx.actor != "pm" and (why := _put_off_problem(view, ctx)) is not None:
                refuse(i, "put-off-question", why)
            if op.due_at_event and not (op.event or op.series):
                refuse(i, "targets", "a date at a calendar entry needs the entry: give its event or series")
            if op.asked and ctx.actor != "pm" and not ctx.confirmed_by_pm:
                if (why := correspondents.asked_problem(ctx, op)) is not None:
                    refuse(i, "asked-by-mail", why)
                elif _asked_already(cs, i, ctx):
                    refuse(
                        i, "asked-by-mail", "one message asks one reader once: put all it asks of them in one action"
                    )
            if op.reply_owed and _owed_again(view, ctx) is None and (theirs := _taken_back(ctx)):
                refuse(i, "reply-settled", TAKEN_BACK.format(id=min(theirs)))
            elif op.reply_owed and (why := _reply_owed_problem(view, ctx, op, cs.ops[:i])) is not None:
                refuse(i, "reply-not-owed", why)
            elif (
                op.reply_owed
                and ctx.actor != "pm"
                and not ctx.confirmed_by_pm
                and _owed_again(view, ctx) is None
                and (said := reply_lines.waiver(ctx.inputs.raw_input)) is not None
            ):
                lint(i, "reply-not-needed", f"The ask says '{said}': if no reply is needed, leave the reply owed out.")
            if (level := _team_word_one_owner_level(op, ctx)) != "off":
                problems.append(
                    Problem(
                        "team-we-one-owner",
                        level,
                        i,
                        'the words say "we", not who: leave "owners" empty so the person picks one, unless the '
                        "words name who does it",
                    )
                )
            if readers := _owed_to_readers(op, ctx):
                names = ", ".join(_shown_name(ctx, r) for r in readers)
                ids = ", ".join(f'"{r}"' for r in readers)
                problems.append(
                    Problem(
                        "promise-owed-to-reader",
                        ctx.cfg.checks.projects.get(op.project or "", {}).get("promise-owed-to-reader")
                        or ctx.cfg.checks.lints.get("promise-owed-to-reader", "off"),
                        i,
                        f"the sender promised this in mail to {names}, so it is owed to them: give "
                        f'"promised_to" [{ids}]',
                    )
                )
            if (owed := _possessed_by(op, ctx)) is not None:
                problems.append(
                    Problem(
                        "owed-to-missing",
                        ctx.cfg.checks.projects.get(op.project or "", {}).get("owed-to-missing")
                        or ctx.cfg.checks.lints.get("owed-to-missing", "off"),
                        i,
                        f"the words name {_shown_name(ctx, owed)} as the one it belongs to: if the person owes it to "
                        f'them, give "promised_to" ["{owed}"]',
                    )
                )
            if (level := _someone_owner_level(op, ctx)) != "off":
                problems.append(
                    Problem(
                        "someone-given-owner",
                        level,
                        i,
                        'the words say "someone", not who: leave "owners" empty so the person picks one (or ask them '
                        "who takes it), unless the words name who does it",
                    )
                )
            if (level := _own_request_level(op, ctx, view)) != "off":
                problems.append(
                    Problem(
                        "own-request-not-promise",
                        level,
                        i,
                        "the person asked someone else to do this, so it isn't their promise: give the reader who was "
                        'asked as its owner and "asked": true, or leave it out when nothing is plainly asked',
                    )
                )
            # The same input read again (a re-run after one item was sent back) gives the items already kept once more:
            # applying it folds each into its open item, so there is nothing to ask about it.
            again = (
                ctx.inputs.source is not None
                and _identical_open(
                    view, op, ctx.inputs.source, _due(view, ctx, ctx.inputs.source, op.due_words, op.due)[0], ctx
                )
                is not None
            )
            same = None if again else _same_promise(view, ctx, op)
            if same is not None and ctx.actor != "pm":
                due, _ = _due(view, ctx, ctx.inputs.source, op.due_words, op.due)
                if not _exact_repeat(same, op, ctx.inputs.source, due, ctx):
                    lint(i, "near-duplicate-promise", _looks_like_promise(view, same, ctx))
            own_items = _alike_among(view, ctx, op)
            for existing in [] if same is not None or again else known_actions:
                if own_items(existing) and _similar(op.text, existing.data["text"]) >= similarity:
                    state = {"done": "done action", "dropped": "dropped action"}.get(
                        existing.data["status"], "open action"
                    )
                    lint(
                        i,
                        "near-duplicate-action",
                        f"looks like {state} {_alike_words(view, ctx, existing, existing.data['text'])}",
                    )
                    break
        if isinstance(op, (QuestionAddOp, ActionAddOp)) and ctx.actor != "pm" and _guessed_recipient(ctx, view, op):
            lint(
                i,
                "unnamed-recipient",
                "the input says it was already sent but not to whom, so this names a recipient it doesn't give; "
                "don't pick the nearest name. Ask the person who it went to, as a decision.",
            )
        if ctx.actor != "pm":
            problems += first_week.problems(i, op, lints)
            # The person's own note decides what they track; the scope checks read what came in.
            if not _from_pm(view, ctx):
                for found_name, found in scope.findings(
                    op,
                    view,
                    ctx.people,
                    ctx.cfg.language,
                    (_projects_of(op) or [about_project])[0],
                ):
                    lint(i, found_name, found)
                for found_name, found in scope.stance_findings(
                    op,
                    view,
                    ctx.people,
                    ctx.cfg.steward,
                    _single_side(_item_sides(view, ctx, op)),
                ):
                    lint(i, found_name, found)
                if isinstance(op, QuestionAddOp):
                    here = zone(ctx.cfg)
                    from engine.facts import received_on

                    for found_name, found in scope.chase_findings(
                        op,
                        view,
                        ctx.people,
                        ctx.cfg.ui.followups,
                        received_on(view, ctx.inputs.request, ctx.inputs.source, here),
                        local_day(datetime.fromisoformat(ctx.store.clock()), here),
                    ):
                        lint(i, found_name, found)
                if (why := understand.finding(op, view, ctx.cfg, ctx.inputs.source)) is not None:
                    lint(i, "understand-tracks", why)
            if (
                isinstance(op, QuestionAddOp)
                and about_record is not None
                and about_record.kind == "question"
                and ctx.people.resolve(op.to).person == about_record.data.get("to")
                and _rejects_asking(ctx)
            ):
                lint(
                    i,
                    REJECTED_ASK,
                    "the note rejects asking this at all, not its wording: drop the question with question.drop and "
                    "the note's own words as the reason, instead of asking them again in other words",
                )
        # plugins' lints: soft checks on the assistant's proposals (never the person's own changes), with the
        # severity the workspace sets, or sets for this project's work (never a refusal by default)
        if ctx.actor != "pm":
            own = _projects_of(op) or ([about_project] if about_project else [])
            per_project = ctx.cfg.checks.projects.get(own[0], {}) if own else {}

            def severity(name: str, default: str, per_project: dict = per_project) -> str:
                return per_project.get(name) or lints.get(name, default)

            for lint_name, level, found in ctx.store.plugins.lint_findings(op, view, severity, origin):
                problems.append(Problem(lint_name, level, i, found.message, found.passage, found.guidance))
        # never shown
        text = " ".join(_texts(op)).lower()
        for word in ctx.hidden_words:
            if word and re.search(r"(?<![a-z0-9])" + re.escape(word.lower()) + r"(?![a-z0-9])", text):
                refuse(i, "never-shown", "text people will see mentions the AI model or service")
                break
        # tiers
        # A note typed on a button that relays someone else (They finished it, Followed up, an answer given for the
        # person a question went to) is content the person reports, so a change to how the product behaves from it
        # waits for the person like any input. What is added to what the assistant learned has its own rule below.
        if (
            ctx.store.plugins.tiers.get(name) == "system"
            and (name not in KNOWLEDGE_ADD_OPS or (name == "rule.add" and _note_brought(view, ctx)))
            and not _describing_update_from_learning(view, ctx, op)
            and (not _from_pm(view, ctx) or (_note_brought(view, ctx) and name not in _WITHIN_THE_WORK))
            and not ctx.confirmed_by_pm
        ):
            request = view.get("request", ctx.inputs.request)
            reported = request is not None and is_reported(_source_data(view, request))
            why = "comes from what someone else reported; needs your confirmation"
            if isinstance(op, ProjectAddOp):
                held = PROJECT_WAITS
            else:
                held = why if reported else "changes how the product behaves; needs your confirmation"
            problems.append(Problem("tier", "hold", i, held))
        # What the assistant learned is in use at once. Only learning that grants power, or that says something else
        # than what is in use for the same word, waits for the person's yes. A rule typed beside outside words is asked
        # about below, for its own reason.
        elif name in KNOWLEDGE_ADD_OPS and not ctx.confirmed_by_pm and _rule_beside_note(view, ctx, op) is not False:
            taught = knowledge.held_step(view, op, _standing(view, ctx, op))
            if taught is not None:
                problems.append(Problem(taught[0], "hold", i, taught[1]))
        # A fact that isn't the person's own words never replaces one they trust on its own: it waits, and theirs
        # stays the one in use. Words they pasted may be somebody else's, so those wait too.
        if (
            isinstance(op, FactOp)
            and ctx.actor != "pm"
            and not ctx.confirmed_by_pm
            and older_news.front_of(view, op.supersedes, ctx.inputs.source) is None
            and (
                facts_module.outside_replaces_trusted(
                    view,
                    # A repeat in words they pasted as their own takes the older one's place too.
                    op.supersedes or (op.repeats if _note_brought(view, ctx) else None),
                    _from_pm(view, ctx) and not _note_brought(view, ctx) and _op_trust(ctx, op) == "trusted",
                    brought=_note_brought(view, ctx),
                )
                or _ends_anothers_day(view, ctx, op)
            )
        ):
            problems.append(Problem("outside-replaces", "hold", i, FACT_REPLACE_WAITS))
        # A rule beside outside words that isn't the person's whole message, or that does more than it says, is one
        # question to them.
        typed = _rule_beside_note(view, ctx, op)
        if typed is False:
            if is_reported(_source_data(view, view.get("request", ctx.inputs.request))):
                why = typed_rule.PASSED_ON
            elif typed_note.whole_message(op.text, _typed_words(view, ctx)[0]):
                why = typed_rule.REACHES
            else:
                why = typed_rule.WAITS
            problems.append(Problem(typed_rule.CHECK, "hold", i, why))
        # A rule the person states that contradicts one in force takes its place (`_rules_it_replaces`). One that would
        # lose part of the older one, or was typed beside outside words, waits: they say which wins.
        against = (
            rule_contradiction.contradicted(view, op)
            if isinstance(op, RuleAddOp)
            and op.contradicts
            and not ctx.confirmed_by_pm
            and (typed or (typed is None and _from_pm(view, ctx)))
            else []
        )
        if against and not _rules_it_replaces(view, ctx, op):
            problems.append(Problem(rule_contradiction.CHECK, "hold", i, rule_contradiction.held_message(against)))
        # An outbound op is never applied on its own: from the assistant it waits for the person.
        if (
            ctx.store.plugins.tiers.get(name) == "outbound"
            and name not in ACT_PUBLISHER_OPS
            and ctx.actor != "pm"
            and not ctx.confirmed_by_pm
            # The engine's reminders, past the checks above (which refused anything that isn't exactly a reminder),
            # draft a reminder act and approve one under the standing yes.
            and not (ctx.actor == "reminders" and isinstance(op, (ActDraftOp, ActApproveOp)))
            and not _drafts_on_the_persons_go(view, ctx, op)
        ):
            problems.append(Problem("tier", "hold", i, ACT_WAITS))
    problems += _inference_holds(cs, ctx, view)
    problems += _made_record_holds(cs, ctx, view, problems, changed, waiting)
    problems += _whole_endings(cs, ctx, view, problems)
    # An ending held for a more particular reason says that reason alone.
    asked = ("ending-confirm", "ending-heard-since")
    held_else = {p.op for p in problems if p.severity == "hold" and p.check not in asked}
    problems = [p for p in problems if not (p.check in asked and p.op in held_else)]
    if ctx.actor != "pm":
        problems += _made_problems(cs, ctx, lints)
        problems += _summary_voice(cs, ctx, lints)
    return problems


#: A stance in plain words, for the line that asks the person to keep one.
STANCE_PLAIN = {
    "manage": "you manage them",
    "alongside": "you work alongside them",
    "report_to": "you report to them",
    "watch": "you only watch them",
}
#: Why a contact detail or a project the assistant found waits, as the held line says it.
NEW_PERSON_WAITS = "A new person named only in outside content: add them?"
CONTACT_WAITS = "A way to reach someone waits for your confirmation."
#: Why a message's From address, offered for someone saved with only a name, waits: yes saves it and links the message.
SENDER_WAITS = sender_link.WAITS
DATED_WAITS = "A day found in the words of a message waits for you to say it is right."
#: Why an act the assistant drafted waits: nothing goes out, and nothing is even drafted, until the person says so.
ACT_WAITS = "Something to send waits for your confirmation; nothing goes out until you say yes."
REACHED_WAITS = "Someone has already been sent this: look at it before dropping it."
PROJECT_WAITS = "A project the workspace doesn't have yet: add it, or say where this belongs?"
#: Why a fact from outside that would replace one the person trusts waits: theirs stays in use until they say yes.
FACT_REPLACE_WAITS = "This comes from outside and would replace a fact you trust; yours stays in use until you say yes."


def reached_someone(record: Any) -> bool:
    """Whether an action or question already reached another person: a question marked as sent, or an action someone
    was told about or chased for."""
    data = record.data
    if record.kind == "question":
        return data.get("status") == "sent" or bool(data.get("sent_at"))
    return bool(data.get("told") or data.get("followed_up"))


def _waits_for_a_look(view: Any, ctx: Context, op: ActionDropOp | QuestionDropOp, kind: str) -> bool:
    """Whether a drop waits for the person because the record already reached someone, who may still be waiting on it:
    the person didn't say to drop it, and the input's words don't plainly say it is no longer needed, or someone who was
    told wouldn't know."""
    if ctx.actor == "pm" or ctx.confirmed_by_pm:
        return False
    found = view.get(kind, op.id)
    if found is None or not reached_someone(found):
        return False
    return _leaves_someone_untold(view, ctx, found) or not (_persons_own(view, ctx, op) or _words_say(view, ctx, op))


def _leaves_someone_untold(view: Any, ctx: Context, record: Any) -> bool:
    """Whether dropping this to-do or question by itself would leave someone at work on it: another person was told or
    asked, and it isn't they who wrote the message. The question then offers a note to them."""
    pm = ctx.people.pm
    if record.kind == "question":
        reached = [record.data.get("to")] if reached_someone(record) else []
    else:
        reached = endings.told_people(view, ctx.cfg, pm, record)
    source = view.get("source", ctx.inputs.source) if ctx.inputs.source else None
    author = ((source.data.get("watched") if source is not None else None) or {}).get("author")
    wrote = ctx.people.match_entries([str(author)]) if author else []
    return any(person and person != pm and person not in wrote for person in reached)


#: Why a close, a change of a date or an owner, or a routing waits when it rests only on an inference. It says why; the
#: line's title is the question and its two buttons are the answers (design 7.6).
INFERENCE_WAITS = "This rests on something worked out, not something anyone said."

#: The fields whose change is a date or an owner: a change to one that rests only on an inference waits for the person.
DATE_OR_OWNER_FIELDS = frozenset({"due", "target", "owner", "owners"})


def unstated_day_problem(op: FactOp, ctx: Context) -> str | None:
    """Why a fact's day isn't kept: its quote doesn't state that day as a full date, or None."""
    if op.on is None or op.on_kind is None:
        return None
    from engine.dated_facts import states_the_day

    if states_the_day(ctx.cfg, op.evidence.quote, op.on) or _states_without_year(ctx, op):
        return None
    return f"the quote doesn't state {op.on.isoformat()} as a full date; quote the words that give the day"


def due_unstated(op: ActionAddOp, ctx: Context) -> bool:
    """Whether the assistant's to-do has a due day that nothing in the input says: no due words (which the rules read
    and check, `_due`) and a quote that doesn't state the day, with or without its year. Such a day is the assistant's
    own reckoning (a working day it chose from the input's dates, say), so it is kept and marked for the person to
    check, after the person let a waiting to-do in too. A day tied to a calendar entry is the entry's; the person's own
    to-dos are theirs to date."""
    if op.due is None or isinstance(op.due, MonthDay) or op.due_at_event or ctx.actor == "pm":
        return False
    if (op.due_words or "").strip():
        return False
    from engine.dated_facts import states_the_day

    quote = op.evidence.quote
    return not (states_the_day(ctx.cfg, quote, op.due) or _states_day_without_year(ctx, quote, op.due))


def _released(ctx: Context) -> bool:
    """Whether what is applied is a step that waited, let in by the person's answer: the words are still the input's."""
    return ctx.confirmed_by_pm and ctx.actor != "pm"


def _day_is_theirs(view: Any, ctx: Context, op: ActionAddOp) -> bool:
    """Whether the day a new to-do has is the person's own. Their yes to a step that waited makes the day it showed
    theirs, unless nothing in the input states that day, or the answer was about something else in the step: that day
    is as it was before the answer, the person's only when the input is their own words."""
    if _released(ctx) and (ctx.answered_a_part or due_unstated(op, ctx)):
        return _persons_own(view, replace(ctx, confirmed_by_pm=False))
    return _persons_own(view, ctx)


def _asker_of_input(ctx: Context) -> str | None:
    """The one known person a reply is owed to: who the input is from, read from its saved text when the step waited
    and is let in without it."""
    text = ctx.inputs.raw_input
    if not text and ctx.inputs.source:
        text = source_text(Workspace(ctx.store.path.parent), ctx.store, ctx.inputs.source)
    return reply_lines.asker_of(ctx.people, text)


def _unsaid_urgency(op: OpModel, ctx: Context) -> str | None:
    """Why the words said to show that a to-do can't wait show nothing: they aren't in the input. None when they are,
    when there are none, and for what the person wrote or confirmed."""
    if not isinstance(op, ActionAddOp) or op.cant_wait is None or ctx.actor == "pm" or ctx.confirmed_by_pm:
        return None
    if ctx.inputs.evidence_source(op.cant_wait) is not None:
        return None
    return f"cant_wait: {_quote_problem(op.cant_wait, ctx, 'input')}, or leave cant_wait out"


def without_unsaid_urgency(cs: ChangesetIn, ctx: Context) -> tuple[ChangesetIn, set[tuple[int, str]]]:
    """A to-do said to be urgent in words the input doesn't have is kept, without those words. Called when the answer
    is applied, after the assistant has had its round to copy them. Returns the changeset and the (op index, message)
    of each refusal this settles."""
    ops = list(cs.ops)
    settled: set[tuple[int, str]] = set()
    for i, op in enumerate(ops):
        if (why := _unsaid_urgency(op, ctx)) is not None:
            ops[i] = op.model_copy(update={"cant_wait": None})
            settled.add((i, why))
    return (cs.model_copy(update={"ops": ops}) if settled else cs), settled


def _cant_wait(
    tx: Tx, ctx: Context, op: ActionAddOp, owners: list[dict[str, Any]], source: str | None, said_by: str | None
) -> dict[str, Any] | None:
    """What a to-do keeps of the words that say it can't wait, or None: with no words, on a to-do that is somebody
    else's, from a message sent by a program or to a list, and with words only an older message in it has
    (`engine/cant_wait.py`)."""
    words = " ".join((op.cant_wait or "").split())
    if not words or (owners and ctx.people.pm not in {o["person"] for o in owners}):
        return None
    record = tx.get("source", source) if source else None
    text = ctx.inputs.raw_input
    if not text and source:
        text = source_text(Workspace(ctx.store.path.parent), ctx.store, source)
    if cant_wait.from_no_person(tx, text, record.data.get("watched") if record is not None else None):
        return None
    where = ctx.inputs.evidence_source(words) or source or "note"
    own = where == "note" or _from_pm(tx, ctx)
    if not own and cant_wait.only_quoted(tx, ctx.cfg, text, words):
        return None
    by, sender = cant_wait.who_says(tx, ctx.cfg, ctx.people, text, words, said_by=said_by, own_note=own)
    return {"source": where, "quote": words, "by": by, "sender": sender}


def without_unstated_days(cs: ChangesetIn, ctx: Context) -> tuple[ChangesetIn, set[tuple[int, str]]]:
    """A fact whose day the quote doesn't state is kept without the day, not lost: the day is the only thing refused
    about it, so the rest of what the input says is recorded and the day is left out. Called when the answer is
    applied, after the assistant has had its round to quote the day. Returns the changeset and the (op index,
    message) of each refusal this settles."""
    ops = list(cs.ops)
    settled: set[tuple[int, str]] = set()
    for i, op in enumerate(ops):
        if isinstance(op, FactOp) and (why := unstated_day_problem(op, ctx)) is not None:
            ops[i] = op.model_copy(update={"on": None, "on_kind": None, "on_asks": None, "on_line": None})
            settled.add((i, why))
    return (cs.model_copy(update={"ops": ops}) if settled else cs), settled


def _fact_problem(op: FactOp, ctx: Context) -> str | None:
    """Why a fact's `basis`, `said_by` and `reaches_children` don't fit with the rest, or None."""
    if op.reaches_children and not op.project:
        return "a fact that reaches the projects inside one needs the project it is about"
    if (op.on is None) != (op.on_kind is None):
        return "a dated fact needs both on (the day) and on_kind (what kind of day it is)"
    if op.on_kind in PROJECT_DAYS and (not op.project or op.about):
        return (
            "the day a project started or was finished is a fact about that project: name it in project, not in about"
        )
    if (why := unstated_day_problem(op, ctx)) is not None:
        return why
    if op.said_by is None:
        return None
    if op.basis != "said":
        return "said_by goes with basis said"
    if ctx.people.resolve(op.said_by).status != "ok":
        return f"{op.said_by} isn't one known person, so the fact can't be said by them"
    return None


def _request_data(ctx: Context) -> dict[str, Any]:
    """The data of the request this changeset answers, or an empty dict (a note, an upload, a person's own words)."""
    found = ctx.store.read().get("request", ctx.inputs.request) if ctx.inputs.request else None
    return found.data if found is not None else {}


def _notice_sender(ctx: Context) -> str | None:
    """The sender of the input when its words look like an automated notice and the assistant's own sorting didn't call
    it a bill, an order or a delivery, or None. A hint only: it is put to the assistant as a lint, never a refusal."""
    if ctx.actor == "pm" or ctx.confirmed_by_pm:
        return None
    from engine.mail_kinds import automated_notice_sender

    return automated_notice_sender(ctx.cfg, ctx.inputs.raw_input, _request_data(ctx).get("mail_kind"))


def _said_notice(ctx: Context) -> bool:
    """Whether the assistant's sorting or the person said this input's mail is an automated notice: it sits in the
    Automated notices section. The words of a code or a sign-in alone say nothing here."""
    return ((_request_data(ctx).get("set_aside") or {}).get("section")) == "notices"


def _states_without_year(ctx: Context, fact: FactOp) -> bool:
    """Whether the fact's quote states its day by month and day with no year, and the year it was given is the one the
    rule gives that month and day from the day the input came (`with_years`): the next such day or the latest before
    it. A year the assistant chose itself is not."""
    return _states_day_without_year(ctx, fact.evidence.quote, fact.on)


def _states_day_without_year(ctx: Context, quote: str, on: Any) -> bool:
    """Whether a quote states `on` by month and day with no year, in the year the rule gives that month and day from
    the day the input came (`with_years`)."""
    from engine.document_dates import yearless_days

    received = _received_day(ctx, ctx.store.read(), None)
    for month, day in yearless_days(quote):
        md = MonthDay(month, day)
        if on in (with_year(md, received), with_year(md, received, past=True)):
            return True
    return False


def _about_problem(about: str, ctx: Context, view: Any) -> str | None:
    """Why the record a fact says it is about can't be used, or None: its id names no record that exists."""
    from engine.learn import kind_of_id

    kind = kind_of_id(ctx.store.plugins.records, about)
    if kind is None or view.get(kind, about) is None:
        return f"{about} isn't the id of a record, so a fact can't be about it"
    return None


def _repeats_problem(op: FactOp, ctx: Context, view: Any) -> str | None:
    """Why the fact an op says it repeats can't take its words as one more source, or None."""
    from engine import facts

    known = view.get("fact", op.repeats)
    if known is None:
        return f"there is no fact {op.repeats} for this to repeat"
    if op.supersedes:
        return "a fact repeats another or takes its place, never both"
    if (newer := facts.superseded_by(view, known.id)) is not None:
        return f"{known.id} was replaced by {newer}; compare this with that one"
    home = known.data.get("project")
    if home != op.project and sides.side_of_project(view, ctx.cfg, home) != sides.side_of_project(
        view, ctx.cfg, op.project
    ):
        return f"{known.id} belongs to another side, so words from here are never kept with it"
    if op.project and known.data.get("project") and op.project != known.data["project"]:
        return f"{known.id} is filed under another project: leave this as a fact of its own"
    if fact_join.says_otherwise(known.data["text"], op.text, ctx.cfg):
        return (
            f"this gives a day, a number, an amount or an address that {known.id} doesn't: if it says more or "
            f"is newer, give {known.id} in supersedes; if it is about something else, leave it as a fact of its own"
        )
    return None


def _ends_anothers_day(view: Any, ctx: Context, op: FactOp) -> bool:
    """Whether mail would take the place of a day still to come that was read in somebody else's mail. Who sent each is
    the mail service's own record, so a stranger's "your offer has expired" asks before the day leaves Today."""
    older = view.get("fact", op.supersedes) if op.supersedes else None
    if older is None or not older.data.get("on"):
        return False
    today = local_day(datetime.fromisoformat(ctx.store.clock()), zone(ctx.cfg))
    if str(older.data["on"]) < (today - timedelta(days=1)).isoformat():
        return False
    theirs, mine = older.data.get("source"), ctx.inputs.source
    heard = view.get("source", mine) if mine else None
    from_mail = heard is not None and bool(heard.data.get("watched"))
    return from_mail and theirs != mine and not same_sender(ctx, view, theirs, mine)


def fact_basis(op: FactOp, ctx: Context, view: Any) -> tuple[str, str | None]:
    """Who a fact rests on, and the person who said it when that is someone else: what the op says when it says
    (`inferred`, or `said` by a named person); otherwise the person's own word for their own note, and the sender's
    for content from outside (nobody named when the input doesn't name one known person)."""
    own = ctx.actor == "pm" or ctx.confirmed_by_pm or _from_pm(view, ctx)
    if op.basis == "inferred":
        return "inferred", None
    named = ctx.people.resolve(op.said_by).person if op.said_by else None
    if op.basis == "said":
        return "said", named or (None if own else _reporter(ctx))
    return ("person", None) if own else ("said", _reporter(ctx))


def _quote_key(text: str) -> str:
    return " ".join(text.lower().split())


def _inference_holds(cs: ChangesetIn, ctx: Context, view: Any) -> list[Problem]:
    """Holds for ops that rest only on an inference (6.19): a close, a change of a date or an owner. An op rests on a
    fact of the changeset when the words it quotes and the fact's words overlap; it rests only on an inference when
    every fact it shares words with is one and its own words don't plainly say it. The person's own acts and a confirmed
    op are never held."""
    if ctx.actor == "pm" or ctx.confirmed_by_pm:
        return []
    facts = [(_quote_key(op.evidence.quote), fact_basis(op, ctx, view)[0]) for op in cs.ops if isinstance(op, FactOp)]
    if not any(basis == "inferred" for _, basis in facts):
        return []
    held: list[Problem] = []
    for i, op in enumerate(cs.ops):
        closes = isinstance(op, (ActionCloseOp, QuestionDoneOp))
        changes = isinstance(op, RecordSetOp) and op.field in DATE_OR_OWNER_FIELDS
        if not (closes or changes):
            continue
        evidence = _evidence(op)
        if evidence is None:
            continue
        quote = _quote_key(evidence.quote)
        shared = [basis for words, basis in facts if words in quote or quote in words]
        if shared and all(basis == "inferred" for basis in shared) and not _words_say(view, ctx, op):
            held.append(Problem("inference-confirm", "hold", i, INFERENCE_WAITS))
    return held


def _hold_source(ctx: Context) -> dict[str, str]:
    """The input a hold's words come from, kept on the hold when they aren't the person's own words, so every run shows
    them as outside content."""
    return {"source": ctx.inputs.source} if ctx.inputs.source and ctx.inputs.trust != "trusted" else {}


#: Why a change read from someone else's input to something the person made waits for them.
WINNER_WAITS = "This rule contradicts one you already have; choose which one wins."

MADE_WAITS = "Something that came in would change something you made."

#: Fields that a change read from someone else's input sets only with that input's own words as evidence.
OUTSIDE_EVIDENCE_FIELDS = frozenset({"text", "notes", "role", "org", "why_they_matter"})

#: Why a contact's side read from someone else's input waits: it decides whose work they are part of and which of the
#: person's records are read beside theirs, whoever added the contact.
SIDE_WAITS = "Only you say which side of your life someone is on."


def _changed_record(op: OpModel) -> tuple[str, str] | None:
    """The kind and id of the existing record an op changes in place, for the ops that edit one: a field, a calendar
    entry's time or guests, a to-do's pause or owners, a question's answer, wording or who it goes to."""
    if isinstance(op, RecordSetOp):
        return op.kind, op.id
    if isinstance(op, (EventSetOp, EventGuestsOp)):
        return "event", op.id
    if isinstance(op, (ActionHoldOp, ActionOwnersOp)):
        return "action", op.id
    if isinstance(op, (QuestionDoneOp, QuestionUpdateOp, QuestionMoveOp)):
        return "question", op.id
    return None


#: Fields an op keeps up to date on a record without changing what anyone wrote there: what it was linked to or read
#: from (a repeat's evidence linked to the entry it repeats), and when. A change to any other field of a record the
#: person made waits for them.
BOOKKEEPING_FIELDS = frozenset(
    {"updated_at", "seen_at", "last_seen", "links", "news", "sources", "mentions", "more_evidence"}
)

#: Why a change to a field the person set themselves, on a record the assistant made from someone else's input, waits.
SET_BY_YOU_WAITS = "You set this yourself, and something that came in would change it. Keep their change, or yours?"


def _made_record_holds(
    cs: ChangesetIn,
    ctx: Context,
    view: Any,
    problems: Sequence[Problem],
    changed: dict[int, dict[tuple[str, str], set[str]]],
    waiting: frozenset[int] = frozenset(),
) -> list[Problem]:
    """Holds for changes read from someone else's input (a mail, an invitation, a page) to what the person made or set
    themselves, whichever op carries them: what an op would change comes from the dry run (`changed`), and an op the
    dry run couldn't apply falls back to the record it names (`_changed_record`). A change to a record the person made
    waits for their Keep; on a record the assistant made from such input, a field the person last set by hand waits
    and asks them which to keep. Everything else the assistant made keeps updating on its own, with Undo. An op already
    held for another reason keeps that reason alone, as does one the dry run found waiting for the person (`waiting`:
    only they can set the value, or they are asked which one is meant). The person's own note is never someone else's
    input, even when it points at outside material (an answer citing a saved page): that run keeps the rules for outside
    content, and the person looks it over."""
    if ctx.actor == "pm" or ctx.confirmed_by_pm:
        return []
    # The assistant's own reading of the person's records changes them on its own, except a date they set.
    dates_only = _reads_no_input(view, ctx)
    # The person's own note is theirs, unless it sits beside someone else's words: a note typed on a to-do a mail made
    # reads that to-do's words with it, so a change to another of the person's records waits as a pasted one does.
    own_mail = None
    if (ctx.inputs.trust == "trusted" or _persons_own(view, ctx)) and not (_outside_beside_note(ctx) or dates_only):
        own_mail = None if ctx.inputs.trust == "trusted" or _from_pm(view, ctx) else _own_work(view, ctx)
        if own_mail is None:
            return []
    held = {p.op for p in problems if p.severity == "hold"} | set(waiting)
    out: list[Problem] = []
    # A note typed on a record that holds someone else's words, and what it says (`_noted_change`).
    beside = _beside_note(ctx) if _note_typed_by_person(view, ctx) else None
    noted = beside in ("record", "calendar")
    note = _typed_note(view, ctx) if noted or (beside == "outside" and _only_its_record_is_outside(view, ctx)) else None
    # What earlier ops of this answer changed in the dry run: an op repeating one of them changes nothing there, yet
    # it changes the saved record exactly as the first would, so it is judged by the first one's fields.
    earlier: dict[tuple[str, str], set[str]] = {}
    for i, op in enumerate(cs.ops):
        if isinstance(op, FactJoinOp):
            # It keeps the person's own word itself (`fact_join.problem`), and what of theirs named a repeat names the
            # same fact after it.
            continue
        targets = dict(changed.get(i) or {})
        named = _changed_record(op) or _named_record(op)
        if named is not None and named not in targets:
            if named in earlier:
                targets[named] = set(earlier[named])
            elif i not in changed:
                targets[named] = set()
        for key, fields in (changed.get(i) or {}).items():
            earlier.setdefault(key, set()).update(fields)
        # Learning about the person's correction changes what was learned by the learning rules (design 6.22): a
        # change that only describes applies at once, and one that grants power waits by its tier. An op of a run the
        # person started that quotes only the words they typed is theirs; pasted or pointed-at content is not.
        waits = None
        if noted and i not in held:
            waits = _noted_change(view, ctx, op, targets, note, by_name=beside == "calendar")
        if waits:
            out.append(Problem("noted-confirm", "hold", i, held_ask.noted_waits(view, ctx.cfg, ctx.store, note.about)))
            continue
        if (
            i in held
            or waits is False
            or _describing_update_from_learning(view, ctx, op)
            or (
                _typed_note_evidence(ctx, op)
                and _note_typed_by_person(view, ctx)
                and (not _outside_beside_note(ctx) or _only_the_noted_record(view, ctx, targets))
            )
        ):
            continue
        reason = None
        if own_mail is not None and _persons_own(view, ctx, op):
            # The person's own mail changes what is theirs, except a field they set by hand after they sent it. That
            # sending it ended a to-do is no answer of theirs about whether it was done.
            sent = _owed_again(view, ctx) if isinstance(op, ActionAddOp) and op.reply_owed else None
            by_sending = {("action", sent.id): _ENDED_BY_SENDING} if sent is not None else {}
            if any(
                _set_since(view, *target, field, own_mail)
                for target, fields in targets.items()
                for field in fields - BOOKKEEPING_FIELDS - by_sending.get(target, set())
            ):
                out.append(Problem("set-by-you", "hold", i, SET_BY_YOU_WAITS))
            continue
        for (kind, record_id), fields in targets.items():
            found = view.get(kind, record_id)
            if found is None or (kind == "request" and record_id == ctx.inputs.request):
                continue  # the run's own request keeps what the run read (what an answer pointed at), nobody's words
            if kind == "person" and waits_for_a_name(found.data):
                continue  # an address kept until somebody's name is known for it: the name is what it waits for
            meant = fields - BOOKKEEPING_FIELDS
            if _due_follows_its_entry(op, found, targets) and not _date_set_after_its_tie(view, record_id):
                # The date of a to-do tied to an entry is that entry's, whoever made the to-do: it follows the entry
                # the op moves, as the tie the person made asks. A date they set on the to-do by hand after tying it is
                # theirs, and a move over it asks.
                meant = meant - {"due"}
            theirs = any(_date_the_person_set(view, found, field) for field in meant)
            if (dates_only and not theirs) or (fields and not meant):
                continue
            if isinstance(op, QuestionDoneOp) and kind == "question" and _answered_by_who_was_asked(view, ctx, found):
                continue
            if isinstance(op, QuestionDoneOp) and kind == "question" and _person_said_answered(view, ctx, record_id):
                continue
            if (
                isinstance(op, (QuestionUpdateOp, QuestionKeepOpenOp))
                and kind == "question"
                and _person_said_answered(view, ctx, record_id)
            ):
                # The answer they just gave put the question's state and answer there, and this run judges that very
                # answer: one that settles nothing opens the question again, reworded or saying what couldn't be read.
                # A wording they typed on the question themselves still asks.
                meant = meant - {"status", "answer"}
                if not meant:
                    continue
            if (
                isinstance(op, (ActionCloseOp, ActionPartOp, ActionNewsOp, ActionDropOp, ActionMoveOp, ActionUnholdOp))
                and not theirs
                and not any(_last_set_by_person(view, kind, record_id, field) for field in meant)
                and (correspondents.answers(ctx, found) or _answers_the_wait(view, ctx, op, found))
            ):
                continue  # what the person asked for by mail, answered by the one they asked: the words are read below
            if made_by_person(view, found) or (kind == "person" and record_id == ctx.cfg.workspace.user.person):
                if _fills_a_contacts_empty_detail(view, ctx, op, found, meant) or _away_days_on_a_contact(
                    ctx, op, found
                ):
                    continue
                reason = ("made-confirm", MADE_WAITS)
                break
            if theirs or any(_last_set_by_person(view, kind, record_id, field) for field in meant):
                reason = ("set-by-you", SET_BY_YOU_WAITS)
        if reason is not None and note is not None:
            target = _own_target(op)
            asked = target is not None and view.get(*target) is not None and note.asks_for(op, target)
            line = held_ask.noted_waits(view, ctx.cfg, ctx.store, note.about, asked=asked)
            reason = ("noted-confirm", line)
        if reason is not None:
            out.append(Problem(reason[0], "hold", i, reason[1]))
    return out


def _only_its_record_is_outside(view: Any, ctx: Context) -> bool:
    """Whether the outside words beside what the person typed are those of the record it is about and nothing else (a
    message in the conversation on a to-do a mail made): no text pasted under it, and no part it pointed at."""
    source = view.get("source", ctx.inputs.source) if ctx.inputs.source else None
    if ctx.inputs.parts or (source is not None and source.data.get("trust") != "trusted"):
        return False
    about = _noted_record(view, ctx)
    record = view.get(*about) if about is not None else None
    return record is not None and _outside_words_of(view, record) is not None


#: The ops that change a record they don't name by `id`, with the field that names it.
_CHANGED_BY = {"agenda.add": "event", "series.link": "event", "record.log": "project", "project.role": "project"}


def _own_target(op: OpModel) -> tuple[str, str] | None:
    """The kind and id of the existing record an op is on, whatever else its change brings with it."""
    ref = getattr(op, "record", None)
    if ref is not None and getattr(ref, "kind", None) and getattr(ref, "id", None):
        return ref.kind, ref.id
    kind = _CHANGED_BY.get(op.op)
    if kind is not None:
        return (kind, getattr(op, kind)) if getattr(op, kind, None) else None
    return _changed_record(op) or _named_record(op)


def _typed_note(view: Any, ctx: Context) -> typed_note.TypedNote:
    """The note the person typed, to ask what it names and gives."""
    about = _noted_record(view, ctx)
    record = view.get(*about) if about is not None else None
    return _reading_of(
        view,
        ctx,
        _typed_words(view, ctx)[0],
        about=about,
        aside=[str(record.data[f]) for f in ("title", "text", "where") if record and record.data.get(f)],
        tied=_tied_by_person(view, record) if record is not None and record.kind == "event" else frozenset(),
    )


def _reading_of(view: Any, ctx: Context, words: str, **more: Any) -> typed_note.TypedNote:
    """Some words of this run's input, to ask what they name and give."""
    from engine.schedule import work_days

    def read_day(said: str) -> date | None:
        reading = _read_due(view, ctx, ctx.inputs.source, said)
        return reading.day if reading is not None else None

    return typed_note.TypedNote(
        view,
        ctx.cfg,
        ctx.people,
        words,
        **{"about": None, "aside": (), **more},
        records=ctx.store.plugins.records,
        read_day=read_day,
        today=_received_day(ctx, view, None),
        here=zone(ctx.cfg),
        week=work_days(ctx.cfg),
    )


def _tied_by_person(view: Any, entry: Any) -> frozenset[tuple[str, str]]:
    """The items the person tied to a calendar entry (or to its series), by kind and id: by an act of their own, or by
    a note of theirs that no outside words sat beside. A tie an input made, or a run that read outside words, doesn't
    count."""
    meant = {entry.id, entry.data.get("series")} - {None}
    found: set[tuple[str, str]] = set()
    for kind in ("action", "question"):
        for record in view.list(kind):
            fields = [f for f in typed_note.TIE_FIELDS if record.data.get(f) in meant]
            if any(_set_by_person_alone(view, record, f) for f in fields):
                found.add((kind, record.id))
    return frozenset(found)


def _set_by_person_alone(view: Any, record: Any, field: str) -> bool:
    """Whether the last change to a field was the person's own act, or came from words they typed alone."""
    rows = view.ledger(kind=record.kind, record_id=record.id, fields=[field])
    if not rows or not _persons_write(view, rows[-1]):
        return False
    if rows[-1]["actor"] == "pm":
        return True
    request = view.get("request", rows[-1]["request"])
    source = view.get("source", request.data["source"]) if request.data.get("source") else None
    if source is not None and source.data.get("trust") != "trusted":
        return False
    about = request.data.get("about") or {}
    noted = view.get(about["kind"], about["id"]) if about.get("kind") and about.get("id") else None
    return noted is None or _outside_words_of(view, noted) is None


def _noted_change(
    view: Any,
    ctx: Context,
    op: OpModel,
    targets: dict[tuple[str, str], set[str]],
    note: typed_note.TypedNote,
    *,
    by_name: bool,
) -> bool | None:
    """Whether a change from a note typed on a record that holds someone else's words waits (True), is what the person
    asked for (False), or is judged as any change beside outside words is (None). Decided for each op by the record it
    is on. On an entry of a connected calendar (`by_name`) a change to the entry itself, and what the change brings
    with it, is asked for; one to another record is when the note itself asks for it (`TypedNote.asks_for`), and waits
    otherwise. On either, a change that turns something on or off or takes a value away waits unless the note asks for
    that too (`TypedNote.unasked`). On a record that someone's input made, a change to a record the person made waits,
    as for any change beside outside words; what the assistant made keeps updating, but ending what it made from
    another input waits unless the note asks for it, as an ending that input itself asked for would. A rule or an entry
    of what was learned is never changed or retired from such a note without the person's yes."""
    target = _own_target(op)
    if target == note.about or _only_the_noted_record(view, ctx, targets):
        return False if by_name else None
    if op.op == "rule.retire" or (op.op in KNOWLEDGE_OPS and op.op not in KNOWLEDGE_ADD_OPS):
        return True
    if note.unasked(op, target, targets.get(target) or ()):
        return True
    found = view.get(*target) if target is not None else None
    if found is None:
        # A new record, or a change to how the product behaves (a value list, mail set aside) that names none: that is
        # the person's when the note words it and names every item it points at, as a rule is.
        old = [k for k in targets if k != ("request", ctx.inputs.request) and view.get(*k) is not None]
        if not old or ctx.store.plugins.tiers.get(op.op) != "system":
            return None
        if not (_worded_from_note(ctx, op) and note.names_every_item_in(op)):
            return True
        # Asked for only when each item it changes is named: a word of a value list may stand in the note by chance.
        return False if by_name and all(key == note.about or note.names(*key) for key in old) else None
    fields = targets.get(target) or set()
    if fields and not fields - BOOKKEEPING_FIELDS:
        return None
    if by_name:
        return not note.asks_for(op, target)
    if not isinstance(op, ENDING_OPS) or made_by_person(view, found) or note.asks_for(op, target):
        return None
    noted = view.get(*note.about) if note.about is not None else None
    if noted is None or not _holds_outside_words(view, noted):
        return None
    return None if found.data.get("source") and found.data["source"] == noted.data.get("source") else True


def _person_said_answered(view: Any, ctx: Context, question_id: str) -> bool:
    """Whether the run comes from the person's own note typed on this question's "answered" button: closing that very
    question is what they asked for, wherever the answer's words come from (a file or a mail they point at)."""
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    if request is None or request.data.get("origin") != "pm":
        return False
    if request.data.get("about") != {"kind": "question", "id": question_id}:
        return False
    source = view.get("source", request.data.get("source")) if request.data.get("source") else None
    if source is None:
        return False
    if answer_effect.reads_again(view, request.data):
        return True
    return source.data.get("kind") == "note:answered" and not source.data.get("reported")


def _due_follows_its_entry(op: OpModel, found: Any, targets: dict[tuple[str, str], set[str]]) -> bool:
    """Whether the op changes a to-do's date only by following the calendar entry it is tied to: the to-do's
    `due_event` names an entry the op itself changes, and the op doesn't name the to-do. A date written onto the to-do
    directly is not a follow."""
    entry = found.data.get("due_event") if found.kind == "action" else None
    return isinstance(entry, str) and ("event", entry) in targets and _changed_record(op) != ("action", found.id)


def _date_set_after_its_tie(view: Any, action_id: str) -> bool:
    """Whether the person set a tied to-do's date by hand after tying it: a later write of theirs than the one that
    tied it to its entry (the write that ties it sets the date with it, at the same version, and is the tie)."""
    due = view.ledger(kind="action", record_id=action_id, fields=["due"])
    if not due or due[-1].get("version", 1) <= 1:
        return False
    if due[-1].get("actor") != "pm" and not _persons_write(view, due[-1]):
        return False
    tie = view.ledger(kind="action", record_id=action_id, fields=["due_event"])
    return not tie or int(due[-1].get("version", 1)) > int(tie[-1].get("version", 1))


def _fills_a_contacts_empty_detail(view: Any, ctx: Context, op: OpModel, found: Any, fields: set[str]) -> bool:
    """Whether the op only fills in details a contact didn't have (an organization, a role, a first way of a kind to
    reach them), quoting the input: that changes nothing anyone wrote. Never for the person's own record, and never for
    a detail kept on a side's membership, which the person may have written."""
    if found.kind != "person" or found.id == ctx.cfg.workspace.user.person or not fields:
        return False
    if isinstance(op, PersonContactOp):
        return _adds_a_way_to_reach(view, ctx, op)
    if not isinstance(op, RecordSetOp) or _evidence(op) is None:
        return False
    return all(field == op.field and found.data.get(field) in (None, "", []) for field in fields)


def _away_days_on_a_contact(ctx: Context, op: OpModel, found: Any) -> bool:
    """Whether the op is the reading of a calendar of who is away writing a contact's days: it adds, moves or removes
    only the periods that calendar wrote, never one the person typed or changed (`absence.apply`), so it changes
    nothing they wrote. Never for the person's own record."""
    return (
        isinstance(op, AwayReadOp)
        and ctx.actor == "absence"
        and found.kind == "person"
        and found.id != ctx.cfg.workspace.user.person
    )


#: The core's runs that read only the person's own records: the week's reading and the goals it offers.
_OWN_RECORD_READINGS = frozenset({"week-ahead", "monday-goals"})


def _reads_no_input(view: Any, ctx: Context) -> bool:
    """Whether the run is the week's reading or the goals it offers, about a record the person made, cited as that
    record, with no saved source and no parts pointed at: what it writes is the assistant's own reading of the
    person's records, so the holds for someone else's words don't reach it. Every other run keeps them, a carrier
    page's reading on a delivery the person typed among them, and so does a run about a record made from mail."""
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    if (
        ctx.actor != "assistant"
        or ctx.via is not None
        or request is None
        or request.data.get("origin") not in ("pm", "schedule")
        or request.data.get("task") not in _OWN_RECORD_READINGS
        or request.data.get("source")
        or ctx.inputs.source
        or ctx.inputs.parts
    ):
        return False
    about = request.data.get("about") or {}
    if not about.get("kind") or not about.get("id") or ctx.inputs.cites != f"{about['kind']}:{about['id']}":
        return False
    found = view.get(about["kind"], about["id"])
    return found is not None and made_by_person(view, found)


def _answered_by_who_was_asked(view: Any, ctx: Context, question: Any) -> bool:
    """Whether the answer comes from the person the question was sent to, from a message whose sender the receiving
    mail service proved: their reply answers it at once, with Undo. Never for a question to the person themselves."""
    source = view.get("source", ctx.inputs.source) if ctx.inputs.source else None
    watched = (source.data.get("watched") if source is not None else None) or {}
    if watched.get("sender_verified") is not True or not watched.get("author"):
        return False
    asked = question.data.get("to")
    if not isinstance(asked, str) or asked == ctx.cfg.workspace.user.person:
        # A decision that is the person's own is answered by their own words, which need the proof their own mail
        # always needs (a copy in their sent mail): a sender proof alone is not them.
        return False
    return asked in ctx.people.match_entries([str(watched["author"])])


def _heard_since(view: Any, ctx: Context, op: OpModel) -> bool:
    """Whether a step would end a to-do its sender wrote about again later (`older_news.heard_since`)."""
    ends = isinstance(op, (ActionCloseOp, ActionDropOp))
    return ends and older_news.heard_since(view, str(op.id), ctx.inputs.source)


def _order_unknown(view: Any, ctx: Context, op: OpModel) -> bool:
    """Whether a step would end a to-do that an input without a day may have changed since."""
    ends = isinstance(op, (ActionCloseOp, ActionDropOp))
    return ends and older_news.order_unknown(view, str(op.id), ctx.inputs.source)


def _ends_another_matter(
    view: Any, ctx: Context, op: OpModel, todo: Any, step: list[str | None]
) -> tuple[str, str] | None:
    """What a message that would close a to-do names and what the to-do names, when they are two things by any number
    either gives, short ones too; None for another step, or when something ties the two."""
    from engine.intake import source_text

    if todo is None:
        return None
    language = ctx.cfg.language
    words = [*language_words(language, "code_lead_words"), *language_words(language, "case_lead_words")]
    if not isinstance(op, ActionCloseOp):
        # News, a day or a pause is less than an ending: only another number of the same kind speaks against it.
        apart = order_numbers.another_of_its_kind(todo.data["text"], step, words, ctx.inputs.texts())
        return None if apart is not None and _its_carriers_parcel(view, ctx, todo) else apart
    made_from = source_text(Workspace(ctx.store.path.parent), ctx.store, todo.data.get("source"))
    found = order_numbers.another_matter(todo.data["text"], step, words, made_from, ctx.inputs.texts())
    return None if found is not None and _its_carriers_parcel(view, ctx, todo) else found


def _orders_given(ctx: Context, others: list[str]) -> dict[str, str]:
    """The numbers the message gives right after a word for an order, each by its key with the way it is written:
    what a step that names no number of its own is judged by. A company's own request or case number isn't one."""
    texts = ctx.inputs.texts()
    tickets = language_words(ctx.cfg.language, "case_lead_words")
    leads = [w for w in language_words(ctx.cfg.language, "code_lead_words") if w not in tickets]
    second = language_words(ctx.cfg.language, "second_number_words")
    led = order_numbers.given_as(texts, leads, second) - order_numbers.own_references(texts, tickets)
    first = order_numbers.given_as(texts, [w for w in leads if w not in second], second)
    # A refund's or an invoice's number names the order only where the message gives no order's own.
    led = led & first or led
    return {k: v for k, v in order_numbers.orders(texts, others).items() if k in led}


def _names_its_order(view: Any, ctx: Context, todo: Any, step: list[str | None]) -> bool:
    """Whether the input names an order, parcel or case number the to-do names or the very message it was made from did:
    a help desk's own ticket number beside it is no other order. One of the two must give it as one: a customer number
    or a phone number at the foot of a shop's every mail ties nothing. A step that itself names an order nobody tied to
    the to-do is about that order, whatever else the message lists. An order and its tracking number are one parcel when
    the calendar's delivery holds both."""
    own = order_numbers.named(todo.data["text"]).keys()
    tickets = language_words(ctx.cfg.language, "case_lead_words")
    orders = [w for w in language_words(ctx.cfg.language, "code_lead_words") if w not in tickets]
    vouching = _vouch_for_its_numbers(ctx, todo, orders, tickets)
    texts = ctx.inputs.texts()
    given, known = set(order_numbers.named(*texts)), own | order_numbers.named(*vouching).keys()
    real = own | order_numbers.given_as([*texts, *vouching], [*orders, *tickets])
    for entry in deliveries.named_in(view, texts):
        pair = order_numbers.named(entry.data["delivery"].get("order"), entry.data["delivery"].get("tracking")).keys()
        given, real = given | pair, real | pair
        known |= pair if pair & known & real else set()
    if not given & known & real:
        return False
    said = {k: v for k, v in order_numbers.named(*step).items() if k not in own | known}
    second = language_words(ctx.cfg.language, "second_number_words")
    only_orders = order_numbers.given_as(texts, [w for w in orders if w not in second], second)
    beside = set() if only_orders - known else order_numbers.own_references(texts, second)
    others = (order_numbers.given_as(texts, orders, second) - beside) | order_numbers.made_like(
        said, order_numbers.named(todo.data["text"], *vouching), real
    )
    return not said.keys() & (others - order_numbers.own_references(texts, tickets))


def _vouch_for_its_numbers(ctx: Context, todo: Any, orders: list[str], tickets: list[str]) -> list[str]:
    """The words whose numbers are the to-do's too: those of the message it was made from, and of each one heard since
    that also gives a number of its own, as news that landed there by mistake doesn't. One that names a second order,
    built the way the to-do's own is, vouches for nothing: which of its numbers go with which order isn't known."""
    from engine.intake import source_text

    ws, made_from, text = Workspace(ctx.store.path.parent), todo.data.get("source"), todo.data["text"]
    first, own = source_text(ws, ctx.store, made_from), order_numbers.named(text)
    its_orders = own.keys() - order_numbers.own_references([text, first], tickets)

    def one_order(said: str, among: dict[str, str]) -> bool:
        return not order_numbers.made_like(order_numbers.named(said), among, its_orders) - among.keys()

    vouching = [first] if one_order(first, own) else []
    its_orders |= order_numbers.given_as(vouching, orders)
    known = own | order_numbers.named(*vouching)
    heard = {n.get("source") for n in todo.data.get("news") or []}
    for source in sorted(s for s in heard if s and s not in (made_from, ctx.inputs.source)):
        said = source_text(ws, ctx.store, source)
        if order_numbers.named(said).keys() & own.keys() and one_order(said, known):
            vouching.append(said)
    return vouching


def _its_carriers_parcel(view: Any, ctx: Context, todo: Any) -> bool:
    """Whether the to-do stands for a carrier's own case and the input names the parcel it is about: the shop's report
    on the parcel is then news on the case, not another order. It is the parcel the to-do's own words, or a message
    heard on it, name; where none names one, the only one this carrier has brought."""
    named = deliveries.named_in(view, ctx.inputs.texts())
    carriers = {c for e in named if (c := deliveries.carrier_of(e))}
    if not _a_carriers_case(ctx, todo, carriers):
        return False
    text = todo.data["text"].casefold()
    brought = [e for e in view.list("event") if (c := deliveries.carrier_of(e)) and c.casefold() in text]
    tied = {e.id for e in deliveries.named_in(view, _matter(ctx, todo))} & {e.id for e in brought}
    theirs = {e.id for e in named} & {e.id for e in brought}
    return theirs <= tied if tied else len(brought) == 1


def _matter(ctx: Context, todo: Any) -> list[str]:
    """Everything that was said about a to-do: its own words, the message it was made from and each one heard since."""
    from engine.intake import source_text

    ws, news = Workspace(ctx.store.path.parent), todo.data.get("news") or []
    sources = {s for s in (todo.data.get("source"), *(n.get("source") for n in news)) if s} - {ctx.inputs.source}
    return [todo.data["text"], *(n["text"] for n in news), *(source_text(ws, ctx.store, s) for s in sorted(sources))]


def _a_carriers_case(ctx: Context, todo: Any, carriers: set[str]) -> bool:
    """Whether the to-do stands for the own case of one of these carriers: it names the carrier, and its number was only
    ever given as that case's."""
    from engine.intake import source_text

    made_from = source_text(Workspace(ctx.store.path.parent), ctx.store, todo.data.get("source"))
    words = language_words(ctx.cfg.language, "case_lead_words")
    mine = order_numbers.named(todo.data["text"]).keys()
    if not mine or not mine <= order_numbers.own_references([made_from], words):
        return False
    text = todo.data["text"].casefold()
    return any(c.casefold() in text for c in carriers)


def _ends_with_another(cs: Any, op: ActionDropOp) -> bool:
    """Whether the same words close another to-do in this answer: what settles a matter also ends what was for it."""
    quote = normalize(op.evidence.quote) if op.evidence is not None else ""
    return bool(quote) and any(
        isinstance(o, ActionCloseOp) and o.evidence is not None and normalize(o.evidence.quote) == quote for o in cs.ops
    )


def _left_behind(view: Any, ctx: Context, cs: Any, op: ActionCloseOp) -> list[tuple[Any, str]]:
    """The open to-dos a number ties to the one this step closes, which no step of the answer says a word about, each
    with what ties it: a number heard about the ended one, or the case of the carrier that brought its parcel, which no
    message tied to it."""
    ended = view.get("action", op.id)
    if ended is None or not ended.data.get("news"):
        return []
    named = {getattr(o, "id", None) for o in cs.ops}
    left = [a for a in view.shared_list("action") if a.data["status"] == "open" and a.id not in named]
    carriers = deliveries.carriers_of(view, [ended.data["text"], *(n["text"] for n in ended.data["news"])])
    cases = [a.data["text"] for a in left if carriers and _a_carriers_case(ctx, a, carriers)]
    found = [(a, f"names {number}, which was heard about it") for a, number in order_numbers.goes_with(ended, left)]
    known = {a.id for a, _ in found}
    case = f"is the case of {' and '.join(sorted(carriers))}, which brought the very parcel {op.id} was about"
    return found + [(a, case) for a, _ in order_numbers.goes_with(ended, left, cases) if a.id not in known]


def _another_companys_references(view: Any, ctx: Context, todo: Any) -> set[str]:
    """The request and case numbers an input gives, when it comes from another company than the message the to-do was
    made from; empty when both are the same or either isn't known."""
    ws = Workspace(ctx.store.path.parent)
    here = delivery_origin.shop_of_source(view, ctx.cfg, ws, ctx.inputs.source)
    there = delivery_origin.shop_of_source(view, ctx.cfg, ws, todo.data.get("source"))
    if here is None or there is None or here == there:
        return set()
    return order_numbers.own_references(ctx.inputs.texts(), language_words(ctx.cfg.language, "case_lead_words"))


def _ties(view: Any, ctx: Context, todo: Any) -> set[str]:
    """The numbers of an input from another company that may be its own name for the to-do's matter: all of them when it
    is the carrier of the very parcel, or gives an amount that was given about the to-do; else only those already heard
    on it. Without any of these a payment service's claim may be about another purchase, so it is asked about."""
    matter, texts = _matter(ctx, todo), ctx.inputs.texts()
    source = view.get("source", ctx.inputs.source) if ctx.inputs.source else None
    sender = str((source.data.get("watched") or {}).get("author") or "") if source is not None else ""
    said = " ".join([sender, *texts]).casefold()
    given = order_numbers.named(*texts).keys()
    if any(c.casefold() in said for c in deliveries.carriers_of(view, matter)):
        return set(given)
    paid = [{re.sub(r"\s|\.00$", "", a) for a in receipts.amounts(" ".join(words))} for words in (matter, texts)]
    if any(re.search(r"[1-9]", amount) for amount in paid[0] & paid[1]):
        return set(given)
    return set(given) & order_numbers.named(*matter).keys()


def _delivery_kept(view: Any, ctx: Context, op: EventAddOp) -> Any | None:
    """The entry on the calendar that a mail or a carrier's page is about (`deliveries.match`), or None for a delivery
    that isn't there yet."""
    assert op.delivery is not None
    ws, source = Workspace(ctx.store.path.parent), ctx.inputs.source
    project = op.project or _input_project(view, ctx.inputs.request, source)
    return deliveries.match(
        view.list("event"),
        op.delivery.order,
        op.delivery.tracking,
        shop=delivery_origin.shop_of_source(view, ctx.cfg, ws, source),
        side=delivery_origin.side_of_data(view, ctx.cfg, {"project": project, "source": source}, source),
        shop_of=lambda e: delivery_origin.shop_of_source(view, ctx.cfg, ws, e.data.get("source")),
        side_of=lambda e: delivery_origin.side_of_data(view, ctx.cfg, e.data, e.data.get("source")),
        number_is_theirs=lambda e: _last_set_by_person(view, "event", e.id, "delivery.tracking"),
    )


def _last_set_by_person(view: Any, kind: str, record_id: str, field: str) -> bool:
    """Whether the last write to one field of a record was the person's own, on a screen or through Undo. The record's
    own creation is not a field set by hand: a saved input the person handed in is written as theirs, but what it says
    is the sender's. A part of a delivery (`delivery.tracking`) is judged by the last write that changed that part,
    and undoing what the assistant wrote there is their word on it."""
    name, _, part = field.partition(".")
    rows = view.ledger(kind=kind, record_id=record_id, fields=[name])
    if part:
        theirs = [False]
        for row in rows:
            if row.get("version", 1) > 1 and part in deliveries.parts_changed(row["before"], row["after"]):
                if row.get("op") != "undo":
                    theirs.append(_persons_write(view, row))
                elif not theirs.pop():
                    theirs = [*theirs[:-1], True]  # undoing what somebody else wrote there is their word on it
                elif not theirs:
                    theirs = [False]
                # Undo of their own change leaves the part as it was before it: theirs only if they had set it then.
        return theirs[-1]
    return bool(rows) and _persons_write(view, rows[-1]) and rows[-1].get("version", 1) > 1


def _set_since(view: Any, kind: str, record_id: str, field: str, source: dict[str, Any]) -> bool:
    """Whether the person last set a field by hand after a message of theirs was sent, which so says nothing newer."""
    sent = source.get("sent_at") or source.get("received_at")
    if not sent or not _last_set_by_person(view, kind, record_id, field):
        return False
    from engine.connectors import moment

    name, _, part = field.partition(".")
    rows = view.ledger(kind=kind, record_id=record_id, fields=[name])
    at = [r for r in rows if not part or part in deliveries.parts_changed(r["before"], r["after"])][-1].get("at")
    return bool(at) and moment(str(at)) > moment(str(sent))


#: The fields that hold a day or time a person sets: when something is due, happens, ends, comes back or repeats.
_DATE_FIELDS = frozenset({"due", "start", "end", "all_day", "needed_by", "target", "remind_at", "on", "repeat"})


def _date_the_person_set(view: Any, found: Any, field: str) -> bool:
    """Whether a date a record has is one the person set: they wrote it last (by hand, in a note or through Undo), they
    said yes to it, or the record is one they made. Whoever made the record, only the person changes such a date without
    being asked, however plainly a message gives another."""
    if field not in _DATE_FIELDS or found.data.get(field) in (None, False, ""):
        return False
    if (
        found.kind == "event"
        and found.data.get("delivery")
        and _last_set_by_person(view, "event", found.id, "delivery.dated")
    ):
        return True  # they gave a parcel with no day its day, the one it was standing on
    rows = view.ledger(kind=found.kind, record_id=found.id, fields=[field])
    if rows and rows[-1].get("version", 1) > 1:
        return rows[-1].get("actor") == "pm" or _persons_write(view, rows[-1])
    return made_by_person(view, found)


def _persons_write(view: Any, row: dict[str, Any]) -> bool:
    """Whether a ledger row is the person's own change: made on a screen, an Undo, or read from a note they typed. Their
    Keep of a change held from outside is not: it is what came in, which they agreed to."""
    if row.get("actor") == "pm":
        if str(row.get("op") or "").startswith(("person.same#", "organization.same#")):
            return False  # two entries became one: the item only names the same person by the id that stayed
        if row.get("op") == "undo" or not row.get("changeset"):
            return True
        made = view.get("changeset", row["changeset"])
        return made is None or made.data.get("trust") != "untrusted"
    if row.get("trust") != "trusted" or not row.get("request"):
        return False
    request = view.get("request", row["request"])
    return request is not None and request.data["origin"] == "pm" and not is_reported(_source_data(view, request))


def _from_another_side(view: Any, ctx: Context, op: Any, person_id: str) -> str | None:
    """Why an input on one side may not write about a person who is only on others, or None. What a message on one side
    says never adds a contact detail, a relation or a role to someone the person keeps on another side: two people
    with one name on two sides are not the same person on the input's word."""
    from engine import sides

    found = view.get("person", person_id)
    came_from = _item_sides(view, ctx, op)
    if found is None or not came_from:
        return None
    held = set(sides.person_sides(view, ctx.cfg, dict(found.data)))
    if held and not held & set(came_from):
        return "that person is kept on another side than the one this came from"
    return None


def contact_problem(view: Any, cfg: Config, op: PersonContactOp) -> str | None:
    """Why a contact detail can't be set, or None: the person exists and the kind is one the workspace offers."""
    if view.get("person", op.person) is None:
        return f"there is no person {op.person}"
    if contact_kind(cfg, op.kind) is None:
        return f"{op.kind} isn't a kind of contact detail here; use one of: {', '.join(cfg.workspace.contact_kinds)}"
    return None


def contact_kind(cfg: Config, kind: str) -> str | None:
    """The configured spelling of a kind of contact detail, matched ignoring case and spaces, or None."""
    wanted = " ".join(kind.split()).casefold()
    return next((k for k in cfg.workspace.contact_kinds if " ".join(k.split()).casefold() == wanted), None)


def _judging_answer(view: Any, ctx: Context, question_id: str) -> bool:
    """Whether the run is the one deciding if the person's answer to this question settles it (`answer_effect`)."""
    return answer_effect.judging_answer(view, ctx.inputs.request, question_id)


def _drafts_on_the_persons_go(view: Any, ctx: Context, op: OpModel) -> bool:
    """Whether a draft is the one the person asked for with their own Create draft: the run's request is that go, it is
    the run queued for an offer, and the op is its one message to the person offered (checked above). The draft is then
    made, as a draft; it still waits for its own exact approval before anything is sent."""
    if not isinstance(op, ActDraftOp) or ctx.actor != "assistant" or not ctx.inputs.request:
        return False
    request = view.get("request", ctx.inputs.request)
    return draft_offer.offered_to(view, request) is not None and _from_pm(view, ctx)


def _from_pm(view: Any, ctx: Context) -> bool:
    """Whether the input is the person's own words. A note typed on an item's button is, unless the button relays what
    someone else said or did: that note is content the person reports."""
    request = view.get("request", ctx.inputs.request)
    return (
        request is not None
        and request.data["origin"] == "pm"
        and ctx.inputs.trust == "trusted"
        and not is_reported(_source_data(view, request))
    )


#: Steps with a tier of their own that stay inside the work the person hands in: a project, who runs it, an agenda.
_WITHIN_THE_WORK = frozenset({"project.add", "project.role", "agenda.add"})


def _note_brought(view: Any, ctx: Context) -> bool:
    """Whether the person's note holds words they pasted and handed in as theirs. It is their note for the work itself;
    a step that reaches further, or learning that grants power, waits for their yes all the same."""
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    return request is not None and bool(request.data.get("note_brought"))


def _asked_by_pm(view: Any, ctx: Context) -> bool:
    """Whether the run answers the person's own words: their trusted note, or their Ask whatever record it is opened on
    (words from outside on that record mark the run untrusted, but the asking is still theirs). A note that hands in
    pasted or relayed outside content is not."""
    if _from_pm(view, ctx):
        return True
    request = view.get("request", ctx.inputs.request)
    return (
        request is not None
        and request.data["origin"] == "pm"
        and request.data.get("task") == "ask"
        and not is_reported(_source_data(view, request))
    )


def _source_data(view: Any, request: Any) -> dict[str, Any] | None:
    """The source a request was made from, if it has one."""
    source = view.get("source", request.data["source"]) if request is not None and request.data.get("source") else None
    return source.data if source is not None else None


def _asks(text: str, op: OpModel, ctx: Context) -> int:
    """How many things a question's title or text asks its reader, leaving out the words it quotes."""
    language = ctx.cfg.language
    return asked_questions(
        words_of(text, _quotes_in(op, ctx)),
        language_words(language, "question_marks"),
        language_words(language, "question_words"),
        language_words(language, "choice_words"),
    )


def _quotes_in(op: OpModel, ctx: Context) -> list[str]:
    """The exact words an op quotes from the input: its evidence, its cited passages, and any passage of its text in
    quotation marks that is in the input. Wording checks don't read them."""
    quotes: list[str] = []
    evidence = _evidence(op)
    if evidence is not None:
        quotes.append(evidence.quote)
    quotes += [q for cite in getattr(op, "cites", None) or [] if isinstance(q := getattr(cite, "quote", None), str)]
    for text in _texts(op):
        quotes += [p for p in quoted_passages(text) if ctx.inputs.evidence_source(p) is not None]
    return quotes


def _wording(i: int, text: str, ctx: Context, lint: Any, names: NamesAside, quotes: list[str] | None = None) -> None:
    def read(part: str) -> str:
        return names.aside(words_of(part, quotes or [])).lower()

    lowered = read(text)
    lines = text.splitlines()
    for phrase in language_words(ctx.cfg.language, "blocked_phrases"):
        found = re.compile(r"(?<![a-z])" + re.escape(phrase.lower()) + r"(?![a-z])")
        if found.search(lowered):
            # A field of several lines names the line that tripped it, quoted, so a retry fixes that line only.
            number = next((n for n, line in enumerate(lines, 1) if found.search(read(line))), None)
            where = f" on line {number}" if number is not None and len(lines) > 1 else ""
            lint(
                i,
                "blocked-wording",
                f"avoid {phrase!r}{where}: say what to do, or ask the real question",
                lines[number - 1].strip() if number is not None and len(lines) > 1 else None,
            )
            return


REASONING_WHERE = (
    "a title says what to do or what is asked; put the reasoning in the change's summary, where the person reads it as "
    "the assistant's own"
)


def _item_text(
    i: int, title: str, ctx: Context, lint: Any, names: NamesAside, quotes: list[str], *, asks: bool = False
) -> None:
    """Checks on the words of a to-do's or a question's title (design 6.7): no reasoning clause in it, and a question is
    asked as one. What marks reasoning and what ends a question are language settings; words quoted from the input are
    the sender's, not the assistant's reasoning."""
    reads = names.aside(words_of(title, quotes))
    phrase = next(
        (p for p in language_words(ctx.cfg.language, "reasoning_phrases") if p.strip() and scope.has_word(reads, p)),
        None,
    )
    if phrase is not None:
        lint(i, "reasoning-in-title", f"the title holds reasoning ({phrase!r}): {REASONING_WHERE}")
    if asks and not _asked_as_question(title, ctx):
        lint(
            i,
            "question-is-statement",
            "the question's title is a statement: ask it as a question, and move what it states into the text",
        )


def _changes_nothing(op: QuestionAddOp, view: Any, cs: ChangesetIn | None = None) -> str | None:
    """Why a question is asked with nothing its answer would change (`question-changes-nothing`): it names no field,
    setting or owner, or the record it names isn't there. A question needs a concrete effect; without one, what was
    learned is a fact or a note. A record made in the same change (an id starting "@") can't be looked up yet. One
    question for the dates of the to-dos the same answer adds with none, as `undated-todo` asks for, settles their
    days though it can name only one of them."""
    found = op.would_change
    if (
        found is None
        and op.asks_about == "date"
        and cs is not None
        and any(isinstance(other, ActionAddOp) and other.due is None for other in cs.ops)
    ):
        return None
    if found is None:
        return (
            "the question names nothing its answer would change: say which field of which record, which setting or "
            "whose item it settles (would_change), or record what was learned as a fact or a note and ask nothing"
        )
    if found.record and not found.record.startswith("@") and not _record_exists(view, found.record):
        return f"the question says its answer changes {found.record}, which isn't a record: name the one it changes"
    return None


def _record_exists(view: Any, record_id: str) -> bool:
    return any(view.get(kind, record_id) is not None for kind in _CHANGEABLE_KINDS)


#: The kinds of record a question's answer may change.
_CHANGEABLE_KINDS = ("action", "question", "project", "person", "team", "organization", "event", "series", "fact")


def _vague_question(i: int, op: QuestionAddOp, ctx: Context, lint: Any, names: NamesAside, quotes: list[str]) -> None:
    """A question that asks something wide open ("what should have happened?") with none of what the assistant saw
    quoted and no choices offered goes back once (`vague-question`, a judgment lint): a question says what was seen
    and offers the choices. Only the plainest case is found: a title that holds one of the language's open-question
    phrases, a text with no passage of the input in quotation marks, and no word that offers alternatives. A question
    about one item whose title holds a pointing phrase of `language.unnamed_item_phrases` ("this item") and that
    quotes nothing and links nothing is returned the same way, to name the item. A question
    that asks what a word means (`term`) is written by the app and never vague."""
    if op.term:
        return
    settings = ctx.cfg.language
    title = names.aside(op.title)
    if (
        not quotes
        and not op.links
        and any(p.strip() and scope.has_word(title, p) for p in language_words(settings, "unnamed_item_phrases"))
    ):
        lint(
            i,
            "vague-question",
            "the question points at an item without naming it: give the item's exact title, say what is recorded "
            "about it, and link it",
        )
        return
    if not any(p.strip() and scope.has_word(title, p) for p in language_words(settings, "open_question_phrases")):
        return
    asked = names.aside(f"{op.title} {op.text}")
    if quotes or any(w.strip() and scope.has_word(asked, w) for w in language_words(settings, "choice_words")):
        return
    lint(
        i,
        "vague-question",
        "the question asks something open and says neither what was seen nor what the choices are: quote the words "
        "that were seen, say what is unclear about them, and offer the choices to pick from",
    )


def _asked_as_question(title: str, ctx: Context) -> bool:
    """Whether a title ends in one of the language's question marks, ignoring spaces and the closing quotes and
    brackets after it."""
    ended = title.rstrip().rstrip("\"'\u2019\u201d)]}>").rstrip()
    return any(ended.endswith(mark) for mark in language_words(ctx.cfg.language, "question_marks") if mark)


def _for_reader(i: int, text: str, ctx: Context, lint: Any, names: NamesAside) -> None:
    """Checks on text written for someone else (design 6.35): none of the app's own ids or terms, and no long passage
    quoted back."""
    ids = "|".join(sorted({model.prefix for model in REGISTRY.values()}, key=len, reverse=True))
    found = re.search(rf"(?<![A-Za-z0-9-])(?:{ids})-\d+(?![A-Za-z0-9])", text)
    read = names.aside(text)
    term = next(
        (t for t in language_words(ctx.cfg.language, "internal_terms") if t.strip() and scope.has_word(read, t)), None
    )
    if found is not None:
        lint(i, "bookkeeping", f"{found.group(0)} is the app's own id: name the thing in words the reader knows")
    elif term is not None:
        lint(i, "bookkeeping", f"{term!r} is the app's own word: say it the way the reader would")
    limit = ctx.cfg.checks.tuning.long_quote.max_words
    longest = max((len(p.split()) for p in quoted_passages(text)), default=0)
    if longest > limit:
        lint(i, "long-quote", f"a quote of {longest} words is too long for the reader: link to it or say it in a line")


def _single_out(i: int, texts: Any, group: list[str], ctx: Context, lint: Any) -> None:
    """A draft to several people never names one of them as the cause of a miss (design 6.35): a draft that goes to a
    group of two or more people other than the person is checked for a sentence that blames one of them."""
    if len(group) < 2:
        return
    found = singling_out.singled_out(
        ctx.people, " ".join(texts), group, language_words(ctx.cfg.language, "singling_out_phrases")
    )
    if found is not None:
        who = _shown_name(ctx, found[0])
        lint(
            i,
            "singling-out",
            f"the draft goes to several people and blames {who} ({found[1]!r}): leave {who} out of it and ask "
            f"{who} on their own, in a draft to them alone",
        )


#: Every op that puts an entry on the schedule or changes one, an agenda item or a time away among them: none may come
#: from a deleted invitation.
SCHEDULE_OPS = (
    EventAddOp,
    EventSetOp,
    EventCancelOp,
    EventGuestsOp,
    SeriesAddOp,
    SeriesLinkOp,
    AgendaAddOp,
    PersonAwayOp,
)


def _openable(url: str) -> bool:
    """Whether a link is one another person could open: a public web address, not this computer or a private network."""
    import ipaddress

    if not re.match(r"^https?://", url, re.I):
        return False
    authority = re.sub(r"^https?://", "", url, flags=re.I).split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    authority = authority.rsplit("@", 1)[-1]
    host = (authority[1:].split("]", 1)[0] if authority.startswith("[") else authority.split(":", 1)[0]).lower()
    host = host.rstrip(".")
    try:
        address = ipaddress.ip_address(host.partition("%")[0] if ":" in host else _browser_address(host) or host)
    except ValueError:
        pass
    else:
        return address.is_global
    labels = host.split(".")
    if len(labels) < 2:
        return False  # a bare name (`localhost`, `localhost6`, `nas`) is this computer or the local network
    # No public name ends in a number: a browser reads such a host as an address, and `1.2.3.4.5` is none it can reach.
    if re.fullmatch(r"\d+|0x[0-9a-f]*", labels[-1]):
        return False
    return labels[-1] not in _NOT_PUBLIC_ENDINGS and not re.fullmatch(r"localhost\d*", labels[-1])


def _browser_address(host: str) -> str | None:
    """The dotted address a browser reads a host as when it is all numbers: one to four parts, each decimal, hex
    (`0x7f`) or octal (`0177`), the last part filling the bytes left (`127.1` is 127.0.0.1). None when the host isn't
    one."""
    parts = host.split(".")
    if not 1 <= len(parts) <= 4:
        return None
    numbers: list[int] = []
    for part in parts:
        try:
            if re.fullmatch(r"0[xX][0-9a-fA-F]*", part):
                numbers.append(int(part[2:] or "0", 16))
            elif re.fullmatch(r"0[0-7]*", part):
                numbers.append(int(part or "0", 8))
            elif part.isdecimal() and part.isascii():
                numbers.append(int(part))
            else:
                return None
        except ValueError:
            return None
    *head, last = numbers
    if any(n > 255 for n in head) or last >= 256 ** (4 - len(head)):
        return None
    value = sum(n << (8 * (3 - i)) for i, n in enumerate(head)) + last
    return ".".join(str((value >> shift) & 255) for shift in (24, 16, 8, 0))


_NOT_PUBLIC_ENDINGS = frozenset(
    {
        "localhost",
        "test",
        "invalid",
        "local",
        "localdomain",
        "localdomain6",
        "internal",
        "lan",
        "home",
        "corp",
        "intranet",
        "arpa",
    }
)
_LINK_IN_TEXT = re.compile(r"https?://(?:\[[^\]\s<>\"']+\]|[^\s<>\"'()\[\]])[^\s<>\"'()\[\]]*", re.IGNORECASE)


def _links_in_text(text: str) -> list[str]:
    return [m.group(0).rstrip(".,;:!?") for m in _LINK_IN_TEXT.finditer(text)]


LANGUAGE_TAG = r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*"


def resolve_setting(store: Store, handle: str) -> tuple[Any, str | None]:
    """The setting a handle names among the settings the screens show now, or why there isn't one."""
    import os

    from engine import settings as config_screens
    from engine.help import askable_settings

    config_dir = store.path.parent / "config"  # the workspace's own folder holds its database and its config
    try:
        current = load_config(config_dir, env=dict(os.environ))
    except ConfigError as err:
        return None, f"the settings have a problem to fix first: {err.plain}"
    try:
        setting = config_screens.resolve_handle(handle, askable_settings(current))
    except config_screens.SettingsError as err:
        return None, str(err)
    if not setting.editable:
        return None, "that isn't a setting you can change from the screens"
    return setting, None


def setting_problem(store: Store, handle: str, value: Any) -> str | None:
    """Why a suggested setting can't be offered: not a setting the screens change, or a value its file refuses."""
    import os

    from engine import settings as config_screens

    setting, why = resolve_setting(store, handle)
    if setting is None:
        return why
    if setting.type == "text" and (problem := text_problem(config_screens.screen_name(setting), value)):
        return problem
    if setting.type == "list" and (problem := items_problem(config_screens.screen_name(setting), value)):
        return problem
    config_dir = store.path.parent / "config"
    name, *path = setting.key.split(".")
    source = config_dir / f"{name}.yaml"
    text = source.read_text(encoding="utf-8") if source.exists() else "version: 1\n"
    try:
        config_screens._check_whole(config_dir, {name: set_key(text, path, value)}, dict(os.environ))
    except StoreError as err:
        return f"{config_screens.screen_name(setting)} can't be {value!r}: {err}"
    return None


def parent_problem(view: Any, project: str | None, parent: str) -> str | None:
    """Why `parent` can't hold `project`, or None: it must exist, and never be the project or inside it."""
    seen = set()
    current = view.get("project", parent)
    if current is None:
        return f"there is no project {parent}"
    while current is not None and current.id not in seen:
        if current.id == project:
            return "a project can't be inside itself or one of its own parts"
        seen.add(current.id)
        up = current.data.get("parent")
        current = view.get("project", up) if up else None
    return None


def _text_target(store: Store, view: Any, kind: str, record_id: str, field: str) -> str | None:
    """Why a record's field can't take text, or None."""
    from engine.texts import long_text_fields

    model = store.plugins.records.get(kind)
    if model is None or view.get(kind, record_id) is None:
        return f"there is no {kind} {record_id}"
    if field not in long_text_fields(model):
        return f"{kind}.{field} isn't a long text field"
    return None


def _link_label(cfg: Config, link: str, read: bool) -> str:
    """What a project's link is called: the address's host when a source reads it, else the wording that says it was
    not read."""
    if not read:
        return cfg.language.messages.link_not_read
    from engine.draft_checks import link_key

    return link_key(link)[0] or link


def _evidence(op: OpModel) -> EvidenceIn | None:
    """An op's evidence, when it carries the core's kind; a plugin op's own field of that name is its business."""
    value = getattr(op, "evidence", None)
    return value if isinstance(value, EvidenceIn) else None


def _quote_problem(quote: str, ctx: Context, where: str) -> str:
    """Why a quote justifies nothing, as the assistant is told it: not there, part of a word, or only plain words."""
    if any(in_whole_words(quote, text) for text in ctx.inputs.texts()):
        return f"the quote {quote!r} is only everyday words, which prove nothing; quote the words that say it"
    return f"the quote {quote!r} isn't in the {where}; copy the words exactly, and whole words only"


def _projects_of(op: OpModel) -> list[str]:
    if isinstance(op, (NoteOp, FactOp, EventAddOp, SeriesAddOp, ActionAddOp, QuestionAddOp)) and op.project:
        return [op.project]
    if isinstance(op, (RecordLogOp, ProjectRoleOp)):
        return [op.project]
    return []


def _texts(op: OpModel) -> list[str]:
    out = []
    for key in ("text", "title", "answer", "summary", "reason", "waiting_for", "reply"):
        value = getattr(op, key, None)
        if isinstance(value, str):
            out.append(value)
    return out


_WORD = re.compile(r"[a-z0-9]{4,}")


def _shares_words(a: str, b: str) -> bool:
    return bool(set(_WORD.findall(normalize(without_links(a)))) & set(_WORD.findall(normalize(without_links(b)))))


#: The ops that end an action or change its date: read from what came in, each waits for the person to keep it.
ENDING_OPS = (ActionCloseOp, ActionDropOp, ActionMoveOp, ActionPartOp, ActionUnholdOp)
ENDING_WAITS = "Something that came in says this ended or moved."
REPEAT_WAITS = "Something that came in says this repeats."
PASTED_ENDING_WAITS = "Your note was about another item, and words you pasted into it would end this one."
#: Why a drop, or the end of a project, waits that rests on a hand-in with pasted words in it.
PASTED_DROP_WAITS = "Part of what you handed in was pasted, so ending this waits for your yes."
#: Why an item stays as it is when the person's own note says not to end it, and why one waits that says both.
SAID_NOT_TO = "Your note says not to: “{part}”."
ASKED_ALREADY = (
    "the user answered a question about this input already, and is asked nothing more about it: handle it with their "
    "answer, or leave it"
)
TAKEN_BACK = (
    "sending this message ended {id} and the person has changed it, or answered again, since: it stays as they left it"
)
EITHER_WAY_WAITS = "Your note could mean this either way, so it waits for your yes."


def _persons_own(view: Any, ctx: Context, op: OpModel | None = None) -> bool:
    """Whether a change is the person's own: made on a screen, confirmed by them, read from their own words, or read
    from their own work in a watched source (their edit, or mail they sent). With `op`, a step that rests on words
    standing only in the message quoted below theirs is not: those are someone else's."""
    if ctx.actor == "pm" or ctx.confirmed_by_pm or _from_pm(view, ctx):
        return True
    if not _own_work(view, ctx):
        return False
    evidence = _evidence(op) if op is not None else None
    return evidence is None or not _quotes_only_below(view, ctx, evidence.quote)


def _own_work(view: Any, ctx: Context) -> dict[str, Any] | None:
    """The saved source of an input that is the person's own work in a watched source, or None for any other."""
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    source = _source_data(view, request) if request is not None else None
    return source if ((source or {}).get("watched") or {}).get("by_you") else None


def _quotes_only_below(view: Any, ctx: Context, quote: str) -> bool:
    """Whether a quote stands only in the message quoted below what the person wrote in mail they sent."""
    parts = _own_mail_parts(view, ctx)
    return parts is not None and only_below(quote, *parts)


def _own_mail_parts(view: Any, ctx: Context) -> tuple[str, str] | None:
    """What the person wrote in mail they sent and the message quoted below it; None for any other input, and for one
    that quotes nothing. It is theirs when its source says so or its From line is one of their addresses."""
    head = reply_lines.leading_headers(ctx.inputs.raw_input)
    sender = head[0].get("from") if head is not None else None
    if not (sender and reply_lines.sent_by_me(view, ctx.cfg, sender)) and not _own_work(view, ctx):
        return None
    body = head[1] if head is not None else handed_in(ctx.inputs.raw_input)
    below = quoted_history(body)
    return (split_message(body).new, below) if below else None


def _note_says_not_to(view: Any, ctx: Context, op: OpModel) -> tuple[str, bool] | None:
    """The part of the note the person typed that says not to finish, drop or pause the item an op is on, with whether
    the note says to as well (`sure.says_not_to`); None for any other op, and for a note that doesn't."""
    if ctx.actor != "assistant" or ctx.confirmed_by_pm or not _note_typed_by_person(view, ctx):
        return None
    if isinstance(op, ActionCloseOp) or endings.ends_project(view, op):
        way = "action.close"
    elif isinstance(op, (ActionDropOp, QuestionDropOp)) and op.reason != endings.PROJECT_ENDED:
        way = "action.drop"
    elif isinstance(op, ActionHoldOp):
        way = "action.hold"
    else:
        return None
    target = _own_target(op)
    found = view.get(*target) if target is not None else None
    if found is None:
        return None
    return sure.says_not_to(
        _typed_words(view, ctx)[0],
        way,
        str(next((found.data[f] for f in ("text", "title", "name") if found.data.get(f)), "")),
        ctx.cfg.language,
        lambda part: _reading_of(view, ctx, part).about_another(*target),
    )


def _answers_an_ask(view: Any, ctx: Context, op: ActionCloseOp) -> bool:
    """Whether an ending rests on the answer to what the person asked for by mail, from the one they asked."""
    evidence, found = _evidence(op), view.get("action", op.id)
    return (
        evidence is not None and found is not None and correspondents.answers_what_was_asked(ctx, found, evidence.quote)
    )


def _words_say(view: Any, ctx: Context, op: OpModel) -> bool:
    """Whether the input's own words say this step plainly, so it is done with Undo instead of asked about (design 6.7):
    a to-do finished, partly finished, no longer needed, moved to another day, taken off hold or taken over by someone,
    a repeat, a question nobody needs answered any more (`engine.sure` reads them). Never for a
    record the person made, whatever the words say, but for what they asked a reader for by mail when that reader
    answers (a "no" is an answer: `correspondents.answers_what_was_asked`); nor on the word of a sender nobody knows."""
    evidence = _evidence(op)
    target = _own_target(op)
    if evidence is None or target is None or _quotes_only_below(view, ctx, evidence.quote):
        return False
    found = view.get(*target)
    if found is None or _last_set_by_person(view, *target, "status"):
        return False
    if isinstance(op, ActionCloseOp) and _answers_an_ask(view, ctx, op) and correspondents.answers(ctx, found):
        return True
    # The answer to what they asked by mail ends the wait for it, whoever's to-do it is and whether or not the one they
    # asked is on file: it only puts the to-do back on their list.
    if not _answers_the_wait(view, ctx, op, found):
        if made_by_person(view, found) and not correspondents.answers(ctx, found):
            return False
        if not _sender_has_a_say(view, ctx, found):
            return False
    said = _reader(view, ctx, evidence.quote, target)
    if isinstance(op, ActionCloseOp):
        return said.happened(*target) and said.whole(str(found.data["text"]))
    if isinstance(op, ActionDropOp):
        alone = said.of_it_alone(*target, str(found.data["text"]))
        return said.called_off(*target) and alone and said.on_quote.gives_values(op, target)
    if isinstance(op, QuestionDropOp):
        return said.called_off(*target) and said.of_it_alone(*target, str(found.data["text"]))
    if isinstance(op, ActionPartOp):
        return said.happened(*target) and said.tells(op.delivered) and said.tells(op.left, str(found.data["text"]))
    if isinstance(op, ActionUnholdOp):
        hold = found.data.get("on_hold") or {}
        waited = str(hold.get("waiting_for") or "")
        came = said.happened(*target) or (bool(waited) and said.tells(waited) and said.came())
        # Whoever's words put it on hold may give it a day instead: that day is said as plainly as a move's.
        given = bool(op.due or op.due_words) and said.settled() and said.names(*target)
        came = came or (given and same_sender(ctx, view, hold.get("source"), ctx.inputs.source))
        return came and _gives_new_day(view, ctx, op, said, target)
    if isinstance(op, ActionMoveOp):
        return said.settled() and said.names(*target) and _gives_new_day(view, ctx, op, said, target)
    if isinstance(op, ActionOwnersOp):
        return said.gives(op, target)
    if isinstance(op, ActionRepeatOp):
        return bool(op.words) and said.settled() and said.names(*target)
    if isinstance(op, RecordSetOp):
        return said.gives(op, target)
    if isinstance(op, QuestionDoneOp):
        return said.settled() and said.names(*target) and said.tells(op.answer)
    return False


def _reader(view: Any, ctx: Context, quote: str, target: tuple[str, str]) -> sure.Reader:
    """The words quoted from this run's input, to ask what they plainly say of one record."""
    source = view.get("source", ctx.inputs.source) if ctx.inputs.source else None
    about = _request_data(ctx).get("about") or {}
    return sure.Reader(
        ctx.cfg.language,
        sure.Words(
            quote,
            subject=str(source.data.get("title") or "") if source is not None else "",
            tied=(about.get("kind"), about.get("id")) == target
            or (target[0] == "action" and target[1] in _thread_linked(view, ctx, {target[1]})),
            after=sure.following(ctx.inputs.raw_input or ctx.inputs.note, quote),
        ),
        lambda words: _reading_of(view, ctx, words),
    )


def _says_of_a_person(view: Any, ctx: Context, quote: str, person: str) -> bool:
    """Whether the words quoted plainly say something of this one person and of nobody else, in the person's own words
    or those of a sender on file whom the receiving mail service proved. Only then may a message add to what is kept
    about someone, or a way to reach them; what they wrote of themselves needs no name."""
    if not sure.settled(quote, ctx.cfg.language):
        return False
    named = ctx.people.mentioned_in(quote)
    if _persons_own(view, ctx) and not _quotes_only_below(view, ctx, quote):
        return named == {person}
    source = view.get("source", ctx.inputs.source) if ctx.inputs.source else None
    watched = (source.data.get("watched") if source is not None else None) or {}
    if watched.get("sender_verified") is not True or not watched.get("author"):
        return False
    author = ctx.people.match_entries([str(watched["author"])])
    return len(author) == 1 and (named == {person} or (not named and author == {person}))


def _adds_a_way_to_reach(view: Any, ctx: Context, op: PersonContactOp) -> bool:
    """Whether a way to reach someone is added without asking: the words plainly give it for this one person, who has
    none of that kind yet, and nobody else on file has it. One beside or instead of what is kept is a question, and so
    is one in words the person pasted; one already kept for them changes nothing, so there is nothing to ask."""
    evidence = _evidence(op)
    kind = contact_kind(ctx.cfg, op.kind)
    if kind is not None and (them := view.get("person", op.person)) is not None:
        kept = reach_lists(them.data.get("how_to_reach")).get(kind) or []
        if op.value.casefold() in {v.casefold() for v in kept}:
            return True
    if evidence is None or kind is None or normalize(op.value) not in normalize(evidence.quote):
        return False
    value = op.value.casefold()
    for other in view.list("person"):
        reach = reach_lists(other.data.get("how_to_reach"))
        if reach.get(kind) if other.id == op.person else any(v.casefold() == value for v in all_values(reach)):
            return False
    return not _note_brought(view, ctx) and _says_of_a_person(view, ctx, evidence.quote, op.person)


def _set_for_the_person(view: Any, ctx: Context, op: RecordSetOp, found: Any) -> bool:
    """Whether a value only the person sets is set for them, with Undo (design 6.7): a reminder, since a missed one
    costs more than an extra one; how long a to-do takes, or who someone is to them, when nothing is kept yet and the
    words say it. Whose record it is was asked about before this (`_made_record_holds`)."""
    if op.kind in ("action", "fact") and op.field == "remind_at":
        return True
    evidence = _evidence(op)
    if evidence is None or found.data.get(op.field):
        return False
    if op.kind == "action" and op.field == "effort_minutes":
        return sure.settled(evidence.quote, ctx.cfg.language)
    if op.kind == "person" and op.field == "relation":
        if _from_pm(view, ctx):
            return True
        given = typed_note.drawn_from(str(op.value or ""), evidence.quote, ctx.cfg.language)
        return given and _says_of_a_person(view, ctx, evidence.quote, op.id)
    return op.kind == "project" and _words_say(view, ctx, op)


def _stage_is_said(view: Any, ctx: Context, op: StageMoveOp) -> bool:
    """Whether one sentence the person typed names this item and the stage it goes to, with nothing left open and no
    outside words beside it. Never from anyone else's words: a stage is the person's to move."""
    from engine.stages import record_title

    if not _from_pm(view, ctx) or _outside_beside_note(ctx):
        return False
    record = view.get(op.record.kind, op.record.id)
    settings = ctx.store.plugins.stages.types.get(op.record.kind)
    stage = next((s for s in (settings.stages if settings else None) or [] if s.id == op.to), None)
    if record is None or stage is None:
        return False
    title = record_title(record)
    if any(r.id != record.id and record_title(r) == title for r in view.list(record.kind)):
        return False
    return any(
        endings.has(sentence, [title])
        and endings.has(sentence, [stage.label])
        and sure.settled(sentence, ctx.cfg.language)
        for sentence in sure.sentences(_typed_words(view, ctx)[0])
    )


def _repeat_is_said(view: Any, ctx: Context, op: ActionRepeatOp) -> bool:
    """Whether an input's words plainly say how often a to-do repeats: the to-do this answer reads from the same words
    (`@<n>`), or one the assistant made that they name."""
    if not op.id.startswith("@"):
        return _words_say(view, ctx, op)
    evidence = _evidence(op)
    return bool(op.words) and evidence is not None and sure.settled(evidence.quote, ctx.cfg.language)


def _project_news_waits(cs: ChangesetIn, ctx: Context, view: Any) -> dict[int, tuple[str, str]]:
    """The steps, by position, that say where a project stands and wait for the person, each with its check and why
    (design 6.7): all but what their own typed note says of the one project it names, and closing or pausing one that
    still has open work, whoever's words say so. What an ending brings waits with it."""
    if ctx.actor == "pm" or ctx.confirmed_by_pm:
        return {}
    waits: dict[int, tuple[str, str]] = {}
    ended = {
        (op.op.partition(".")[0], op.id)
        for op in cs.ops
        if isinstance(op, (ActionCloseOp, QuestionDoneOp))
        or (isinstance(op, (ActionDropOp, QuestionDropOp)) and op.reason != endings.PROJECT_ENDED)
    }
    for i, op in enumerate(cs.ops):
        if (project := project_news.about(view, ctx.cfg, op)) is None or _reads_no_input(view, ctx):
            continue
        why = None
        if _typed_alone(view, ctx):
            typed = _typed_words(view, ctx)[0]
            given = project in _handed_for(view, ctx)
            if (
                not project_news.names_only(view, ctx.cfg, typed, project, given=given)
                or (op.field == "target" and not _typed_note(view, ctx).gives_values(op, ("project", project), [typed]))
                or endings.ends_project(view, op)
                and not _says_it_is_over(view, ctx, op)
            ):
                why = project_news.unclear(view, ctx.cfg, project)
        elif _last_set_by_person(view, "project", project, op.field):
            why = SET_BY_YOU_WAITS
        else:
            why = project_news.suggested(view, ctx.cfg, project)
        if project_news.stops(view, op) and (left := project_news.open_work(view, project, ended)):
            why = project_news.left(view, ctx.cfg, project, left)
        if why is None:
            continue
        if not endings.ends_project(view, op):
            waits[i] = (project_news.CHECK, why)
            continue
        waits[i] = (endings.PROJECT_ENDING_CHECK, why)
        for j, other in enumerate(cs.ops):
            if j != i and op.group and other.group == op.group:
                hook = ctx.hook_ops.get(endings.hook_key(other)) == endings.ENDING_HOOK
                if hook or _ends_with(view, other, op.id):
                    waits[j] = (endings.PROJECT_ENDING_CHECK, why)
    return waits


def _says_it_is_over(view: Any, ctx: Context, op: RecordSetOp) -> bool:
    """Whether the words an ending rests on say that the project itself is over, not only a step of it."""
    evidence = _evidence(op)
    return (
        evidence is not None
        and _reader(view, ctx, evidence.quote, ("project", op.id)).over("project", op.id)
        and project_news.says_it_ended(view, ctx.cfg, evidence.quote, op.id)
    )


def _typed_alone(view: Any, ctx: Context) -> bool:
    """Whether the run's words are ones the person typed, with nothing else beside them: not a document or a recording
    saved as theirs, not a message (their own sent back to be read again among them), and not what they report of
    someone else."""
    if not _from_pm(view, ctx) or _outside_beside_note(ctx):
        return False
    typed = _typed_words(view, ctx)[0]
    if not typed.strip() or holds_mail_headers(typed):
        return False
    saved = view.get("source", ctx.inputs.source) if ctx.inputs.source else None
    return saved is None or str(saved.data.get("kind") or "").startswith(NOTE_KIND)


def _handed_for(view: Any, ctx: Context) -> set[str]:
    """The project the person typed the run's words on, or handed them in for."""
    noted = _noted_record(view, ctx)
    return {str(_request_data(ctx).get("project") or ""), noted[1] if noted and noted[0] == "project" else ""} - {""}


def _brought_along(cs: ChangesetIn, ctx: Context, i: int, op: OpModel) -> dict[int, OpModel]:
    """What an add-on closes with a to-do that is called off, by position; empty for any other step."""
    if not op.group or not isinstance(op, ActionDropOp) or op.reason == endings.PROJECT_ENDED:
        return {}
    return {
        j: other
        for j, other in enumerate(cs.ops)
        if j != i and other.group == op.group and ctx.hook_ops.get(endings.hook_key(other)) == endings.DROP_HOOK
    }


def _whole_endings(cs: ChangesetIn, ctx: Context, view: Any, problems: list[Problem]) -> list[Problem]:
    """A question for each step of a called-off to-do that would go through while another step of the same ending
    waits: a to-do and what an add-on closes with it end together or not at all."""
    held = {p.op for p in problems if p.severity == "hold"}
    out = []
    for i, op in enumerate(cs.ops):
        brought = _brought_along(cs, ctx, i, op)
        if brought and not _persons_own(view, ctx, op) and held & {i, *brought}:
            out += [Problem("ending-confirm", "hold", j, ENDING_WAITS) for j in (i, *brought) if j not in held]
    return out


def _said_endings(cs: ChangesetIn, ctx: Context, view: Any) -> frozenset[int]:
    """The steps, by position, of each to-do an input's words plainly call off, with the add-ons' records that go with
    it. One record the person made among them, or one someone was told about and wouldn't know had ended, makes the
    whole ending a question, so an ending is never half done. A project's ending is never one of them: it is the
    person's to say (`_project_news_waits`)."""
    found: set[int] = set()
    for i, op in enumerate(cs.ops):
        brought = _brought_along(cs, ctx, i, op)
        if not brought or not _words_say(view, ctx, op):
            continue
        if _heard_since(view, ctx, op) or _order_unknown(view, ctx, op):
            continue  # an ending read late is asked about, with what an add-on would close along with it
        found_for = [view.get(*key) for other in brought.values() if (key := _own_target(other)) is not None]
        records = [record for record in found_for if record is not None]
        items = [record for record in records if record.kind in ("action", "question")]
        if not any(made_by_person(view, r) for r in records) and not any(
            _leaves_someone_untold(view, ctx, r) for r in items
        ):
            found |= {i, *brought}
    return frozenset(found)


def _ends_with(view: Any, op: OpModel, project_id: str) -> bool:
    """Whether a step is the drop of an open item that goes with this project's ending."""
    if not isinstance(op, (ActionDropOp, QuestionDropOp)) or op.reason != endings.PROJECT_ENDED:
        return False
    found = view.get("action" if isinstance(op, ActionDropOp) else "question", op.id)
    if found is None:
        return False
    return project_id in ([found.data.get("project")] if found.kind == "action" else found.data.get("projects") or [])


def _gives_new_day(view: Any, ctx: Context, op: Any, said: sure.Reader, target: tuple[str, str]) -> bool:
    """Whether the words give the new day a to-do is moved to: as due words that stand in them and that the rules read
    as one certain day, the same as the day the step gives, or as that day itself. True for a step that names none."""
    words = " ".join((op.due_words or "").split())
    if not words:
        return op.due is None or said.on_quote.gives_values(op, target)
    if normalize(words) not in normalize(said.words.quote):
        return False
    reading = _read_due(view, ctx, ctx.inputs.source, words)
    if reading is None or reading.day is None or reading.doubtful:
        return False
    return op.due is None or isinstance(op.due, MonthDay) or op.due == reading.day


def _sender_has_a_say(view: Any, ctx: Context, found: Any) -> bool:
    """Whether a mail that would change what the assistant made may do it on its words: it comes from someone on file
    or from the sender of the mail the record was made from (the same address, or the same domain where that isn't one
    anyone can sign up on), and the receiving service didn't find the sender forged. What the person handed in, and a
    page or a file they have read, has no sender to doubt."""
    source = view.get("source", ctx.inputs.source) if ctx.inputs.source else None
    watched = (source.data.get("watched") if source is not None else None) or {}
    if watched.get("sender_verified") is False:
        return False
    author = str(watched.get("author") or "")
    if not source or not watched or not (source.data.get("sent_at") or "@" in author):
        return True  # not a mail that came by itself: one has a sent time, or at least its sender's address
    if author and ctx.people.match_entries([author]):
        return True
    return same_sender(ctx, view, found.data.get("source"), ctx.inputs.source)


def _answers_the_wait(view: Any, ctx: Context, op: OpModel, todo: Any) -> bool:
    """Whether a step takes a to-do off hold on a mail that answers the very message of the person's own the to-do was
    made from, sent by the address they wrote to: its word that the wait is over ends the wait. Never when the receiving
    service found the sender forged."""
    if not isinstance(op, ActionUnholdOp) or todo.kind != "action":
        return False
    first, now = (view.get("source", s) if s else None for s in (todo.data.get("source"), ctx.inputs.source))
    asked, given = ((s.data.get("watched") or {}) if s is not None else {} for s in (first, now))
    if given.get("automatic") in AUTOMATIC_KINDS:
        return False  # a receipt, somebody's absence or a failed delivery: a program's words end no wait by themselves
    if not asked.get("by_you") or given.get("by_you") or not given or given.get("sender_verified") is False:
        return False
    held = [
        next(iter(view.find("snapshot", {"source": w["source"], "key": w.get("key")})), None) for w in (asked, given)
    ]
    return None not in held and own_conversations.answers(held[0].data, held[1].data)


REPEAT_UNCLEAR = "the repeat in the input isn't clear"
REPEAT_OFF_DAY = "the to-do's day isn't one of the days the repeat in the input names"


def _repeat_ref_problem(ops: Sequence[OpModel], index: int) -> str | None:
    """Why `@<n>` on the repeat at `index` doesn't name a to-do made earlier in the same answer, or None."""
    n = int(ops[index].id[1:])
    if n >= index:
        return f"{ops[index].id} must name an op earlier in the answer"
    if not isinstance(ops[n], ActionAddOp):
        return f"{ops[index].id} must name an action.add, and op {n} is {ops[n].op}"
    return None


def _day_given_earlier(ops: Sequence[OpModel], index: int, action_id: str) -> Any:
    """The day an edit earlier in the same change gives the action a repeat at `index` is for; `SAVED_DAY` when none
    changes it, so the repeat is checked against the day the action will have when its turn comes."""
    from engine import repeats

    day: Any = repeats.SAVED_DAY
    for op in ops[:index]:
        if (
            isinstance(op, RecordEditOp)
            and (op.record.kind, op.record.id) == ("action", action_id)
            and "due" in op.fields
        ):
            day = op.fields["due"] or None
    return day


def _resolved_repeat(
    tx: Any, op: ActionRepeatOp, ctx: Context, earlier: Sequence[tuple[str, Sequence[dict[str, Any]]]]
) -> ActionRepeatOp:
    """A repeat ready to apply: `@<n>` replaced by the to-do op `n` made (`earlier` is each earlier op's name and the
    records it wrote), and the input's words read with the repeat grammar from the to-do's due day, else the day the
    input was received on the person's own clock, into a rule, the words and a first day. An op that names a real
    action by a rule or stops one is returned as it is, checked against the action as the earlier ops left it. Raises
    StoreError, refusing this op alone, when the to-do isn't there, the words aren't clear, or the action can't
    repeat."""
    from engine import repeats

    if not op.id.startswith("@") and op.words is None:
        why = repeats.problem(tx, op)
        if why:
            raise StoreError(why)
        return op
    action_id = op.id
    if op.id.startswith("@"):
        n = int(op.id[1:])
        name, records = earlier[n] if n < len(earlier) else ("", ())
        made = next((r["id"] for r in records if r.get("kind") == "action"), None) if name == "action.add" else None
        if made is None:
            raise StoreError("the to-do this repeat is for isn't there")
        action_id = made
    resolved = op.model_copy(update={"id": action_id})
    found = tx.get("action", action_id)
    if found is None:
        raise StoreError(f"there is no action {action_id}")
    if op.words is not None:
        due = found.data.get("due")
        received = _received_at(tx, ctx, ctx.inputs.source).astimezone(zone(ctx.cfg)).date()
        words = " ".join(op.words.split())
        reading = repeats.read_phrase(words, date.fromisoformat(str(due)) if due else None, received)
        if reading.status == "unclear":
            raise StoreError(REPEAT_UNCLEAR)
        if reading.status == "off_start":
            raise StoreError(REPEAT_OFF_DAY)
        resolved = resolved.model_copy(
            update={"rule": reading.rule, "phrase": words, "start": reading.start, "words": None}
        )
    why = repeats.problem(tx, resolved)
    if why:
        raise StoreError(why)
    return resolved


def action_hold_problem(view: Any, op: Any) -> str | None:
    """Why an action can't be put on hold, dropped, moved, partly delivered or given news, or None. It must exist and be
    open: one waiting for an owner is given one (or folded into another action) where it waits, though it can be dropped
    or given another day meanwhile, and a finished or dropped one is closed already."""
    found = view.get("action", op.id)
    if found is None:
        return f"there is no action {op.id}"
    status = found.data["status"]
    if status == "held" and isinstance(op, (ActionDropOp, ActionMoveOp)):
        return None
    if status == "held":
        return f"action {op.id} is waiting for an owner; pick one or add it to another action first"
    if status != "open":
        return f"action {op.id} is already {status}"
    return None


def _item_sides(view: Any, ctx: Context, op: Any) -> frozenset[str] | None:
    """The sides a new item is on: those of its project, else its input's, else its request's."""
    project = getattr(op, "project", None)
    return provenance.item_sides(view, ctx.cfg, project=project, source=ctx.inputs.source, request=ctx.inputs.request)


def _search_sides(view: Any, ctx: Context, op: Any) -> frozenset[str] | None:
    """The sides a look for what is already known may use for a new item: its own, or, when none can be told, only what
    sits on no side (never every side). None with fewer than two sides."""
    found = _item_sides(view, ctx, op)
    if found or not provenance.has_sides(view, ctx.cfg):
        return found
    return provenance.UNPLACED


class OrganizationAsk(NeedsPerson):
    """A hold on whether a named organization is one already kept: `asks` is what the screen needs to put the question
    (the name, the side and the candidates' ids), when it is one of several."""

    def __init__(self, message: str, asks: dict[str, Any] | None = None):
        super().__init__(message)
        self.asks = asks


def _resolve_org(
    tx: Tx, ctx: Context, w: WriteContext, value: str | None, side: str | None, domains: frozenset[str] = frozenset()
) -> str | None:
    """An organization named for something on `side`: the organization of that name on the side, never one of the same
    name on another. A name never settles who is meant (design 5.1): with evidence beside it (`domains`, the mail
    domains of the person it is for) that the organization of that name does not have, or with two of that name and
    nothing to tell them apart, the step waits and asks (`organizations.match`); the person's yes adds another
    organization on this side, and their naming the one it is (`release(..., organization=)`) links it. The assistant's
    naming of one that exists only on another side makes a new organization on this side; the person's own note asks
    whether it is the same one first, and their yes (or their own change) reuses it."""
    from engine import organizations

    name = value.strip() if isinstance(value, str) else ""
    if side is None or not name or tx.get("organization", name) is not None:
        return organizations.resolve(tx, value, w)
    verdict, found = organizations.match(tx, ctx.cfg, name, side, domains)
    if verdict == "one":
        return found
    if verdict == "candidate":
        # A lone name match needs confirming: the person's own change, or their own words naming the organization,
        # confirm it; a note of theirs that doesn't name it confirms nothing. Their answer that it is another
        # organization (a release) makes one; anything else waits with the question.
        if ctx.confirmed_by_pm:  # the person's yes to the held question: another organization, as it said
            return organizations.create(tx, name, w, side)
        if w.actor == "pm" or (_from_pm(tx, ctx) and _names_it(ctx.inputs.note, name)):
            return found
        there = sides.side_names(tx, ctx.cfg).get(side, side)
        raise OrganizationAsk(
            f"Is {name} the same organization as the one already kept for {there}? Say it is the same one to use "
            "that one, or add it as another organization.",
            {"organization": name, "side": side, "candidates": [found]},
        )
    if verdict == "ambiguous":
        if not (ctx.confirmed_by_pm or w.actor == "pm"):
            there = sides.side_names(tx, ctx.cfg).get(side, side)
            raise OrganizationAsk(
                f"Is {name} the same organization as the one already kept for {there}? Say it is the same one to use "
                "that one, or add it as another organization.",
                {
                    "organization": name,
                    "side": side,
                    "candidates": [o.id for o in organizations.candidates_on(tx, ctx.cfg, name, side)],
                },
            )
        return organizations.create(tx, name, w, side)
    other = organizations.elsewhere(tx, name, side, ctx.cfg)
    if other is not None and organizations.find(tx, name, side, ctx.cfg) is None:
        if w.actor != "pm" and _from_pm(tx, ctx):
            where = ", ".join(
                sides.side_names(tx, ctx.cfg).get(s, s) for s in sorted(organizations.sides_of(tx, ctx.cfg, other))
            )
            raise OrganizationAsk(
                f"Is {name} the same organization as the one kept for {where}? Say yes to use that one; otherwise "
                "name it another way."
            )
        return organizations.resolve(tx, value, w, side=side, cfg=ctx.cfg, same=w.actor == "pm")
    return organizations.resolve(tx, value, w, side=side, cfg=ctx.cfg)


def _names_it(words: str | None, name: str) -> bool:
    """Whether the person's own words name the organization (as a whole phrase, ignoring capitals and spacing)."""
    norm = lambda text: " ".join(re.sub(r"[^\w]+", " ", text or "").lower().split())  # noqa: E731
    return bool(name.strip()) and f" {norm(name)} " in f" {norm(words)} "


def _single_side(sides_of: frozenset[str] | None) -> str | None:
    return next(iter(sides_of)) if sides_of and len(sides_of) == 1 else None


def _person_sides_held(view: Any, ctx: Context, op: Any) -> str | None:
    """Why the assistant's change of a person's role, organization, why they matter or stance waits: the person is on
    two or more sides, where those may differ, so which side it is for is theirs to say. None for any other op or
    person."""
    if isinstance(op, PersonStanceOp):
        person, field = op.id, "stance"
    elif isinstance(op, RecordSetOp) and op.kind == "person" and op.field in person_facts.FIELDS:
        person, field = op.id, op.field
    else:
        return None
    found = view.get("person", person)
    if found is None or not person_facts.on_many(found.data):
        return None
    held = sides.person_sides(view, ctx.cfg, found.data)
    shown = sides.side_names(view, ctx.cfg)
    where = " and ".join(shown.get(s, s) for s in held)
    return (
        f"{_shown_name(ctx, person)} is on {where}, where their {field.replace('_', ' ')} may differ: this change "
        "waits for you, and you say which side it is for"
    )


def _same_promise(view: Any, ctx: Context, op: Any) -> Any | None:
    """The open promise a new one looks like (design 6.33): the same one owner, owed to the same people, in nearly the
    same words. This only flags: whether it is the same promise, and which date is right, is the assistant's to say
    (the `near-duplicate-promise` lint)."""
    if not isinstance(op, ActionAddOp) or not op.promised_to or len(op.owners) != 1:
        return None
    owner = ctx.people.resolve(op.owners[0]).person
    owed = {ctx.people.resolve(name).person for name in op.promised_to}
    if owner is None or None in owed:
        return None
    similarity = ctx.cfg.checks.tuning.near_duplicate_action.similarity
    own = _alike_among(view, ctx, op)
    for existing in view.shared_list("action"):
        data = existing.data
        if not own(existing):
            continue
        if data["status"] != "open" or [o.get("person") for o in data.get("owners") or []] != [owner]:
            continue
        if set(data.get("promised_to") or []) == owed and _similar(op.text, data["text"]) >= similarity:
            return existing
    return None


def _exact_repeat(existing: Any, op: ActionAddOp, source: str | None, due: date | None, ctx: Context) -> bool:
    """Whether a new promise is the very same one already recorded from the very same input: the same source, the same
    words, the same quoted passage and a date within the window. That is the same input read twice, so folding it
    into the record is removing an identical item, not a judgment about two promises."""
    data = existing.data
    same_words = " ".join(op.text.split()).casefold() == " ".join(str(data["text"]).split()).casefold()
    quote = (data.get("evidence") or {}).get("quote")
    return (
        source is not None
        and data.get("source") == source
        and same_words
        and quote == op.evidence.quote
        and _within_window(data.get("due"), due, ctx)
    )


def _identical_open(view: Any, op: ActionAddOp, source: str | None, due: date | None, ctx: Context) -> Any | None:
    """The open (or waiting for an owner) action the same input already made from the same words and quoted passage, or
    None. Found by what it is, whoever owns it and whoever it is owed to: a to-do with no one it is promised to is
    repeated in the same way as one that has someone."""
    if source is None:
        return None
    for existing in view.find("action", {"source": source}):
        if existing.data["status"] in ("open", "held") and _exact_repeat(existing, op, source, due, ctx):
            return existing
    return None


def _alike_among(view: Any, ctx: Context, op: Any) -> Any:
    """A test for the items a new one may be compared with for likeness: those on its own sides
    (`provenance.own_items`), and what the same mail conversation gave that the person has since moved between Personal
    and a business of theirs, so its next message doesn't give the same again. Nothing of a job's is looked at from
    another side, nor anything of another side's from a job's mailbox."""
    own = provenance.own_items(view, ctx.cfg, _item_sides(view, ctx, op))
    if ctx.actor == "pm" or not provenance.has_sides(view, ctx.cfg) or not ctx.inputs.source:
        return own
    of_source = provenance.sides_of_source(view, ctx.cfg, ctx.inputs.source)
    mine = mail_project.own_life(view, ctx.cfg)
    if not of_source or not of_source <= mine:
        return own
    talks: dict[str, bool] = {}  # each message asked about once, however many items it gave

    def of_the_talk(existing: Any) -> bool:
        source = existing.data.get("source")
        if not source:
            return False
        if source not in talks:
            talks[source] = whose.same_conversation(view, ctx.inputs.source, source)
        return talks[source] and (provenance.sides_of_data(view, ctx.cfg, existing.data) or {None}) <= mine

    return lambda existing: own(existing) or of_the_talk(existing)


def _of_another_side(view: Any, ctx: Context, existing: Any) -> bool:
    """Whether an item is on a side that the message being read isn't from."""
    of_source = provenance.sides_of_source(view, ctx.cfg, ctx.inputs.source) if ctx.inputs.source else None
    theirs = provenance.sides_of_data(view, ctx.cfg, existing.data)
    return bool(of_source and theirs and not theirs <= of_source)


def _alike_words(view: Any, ctx: Context, existing: Any, line: str) -> str:
    """How an item a new one looks like is shown to the reading that wrote the new one: by its words, or, when it is on
    a side the message isn't from, by its id alone."""
    if _of_another_side(view, ctx, existing):
        return f"{existing.id}, which is on another side of the user's and says nearly the same"
    return f"{existing.id}: {line}"


def _looks_like_promise(view: Any, existing: Any, ctx: Context) -> str:
    """What the assistant is told when a new promise looks like an open one: the open promise, and the two ways to
    answer. One on a side the message isn't from is told by its id alone, and is not this reading's to change."""
    if _of_another_side(view, ctx, existing):
        return (
            f"This looks like the open promise {_alike_words(view, ctx, existing, '')}. If it is the same promise, "
            "leave this action out; if it is a new one, keep the action.add."
        )
    data = existing.data
    owners = ", ".join(_shown_name(ctx, o["person"]) for o in data.get("owners") or [] if o.get("person"))
    due = f", due {data['due']}" if data.get("due") else ""
    return (
        f"This looks like the open promise {existing.id} '{data['text']}' ({owners}{due}). If it is the same "
        f"promise, answer with action.move / action.news on {existing.id} instead of a new action; if it is a new "
        "one, keep the action.add."
    )


def _asked_already(cs: ChangesetIn, index: int, ctx: Context) -> bool:
    """Whether an earlier step of the same answer already asks the reader this one asks."""
    this = correspondents.reader(ctx, list(cs.ops[index].owners))
    earlier = (o for o in cs.ops[:index] if isinstance(o, ActionAddOp) and o.asked)
    return this is not None and any(correspondents.reader(ctx, list(o.owners)) == this for o in earlier)


def _owed_to_nobody(view: Any, ctx: Context) -> bool:
    """Whether the rules (design 6.35) find that nobody waits for a reply to the input: automatic mail, or mail the
    person sent. A list or bulk mark is only a hint in the packet; a message whose headers can't be read is the
    assistant's reading, and so is one that says no reply is needed (the `reply-not-needed` lint)."""
    source = view.get("source", ctx.inputs.source) if ctx.inputs.source else None
    if reply_ended.act_of(view, source) is not None:
        return True
    received = (source.data.get("sent_at") or source.data["received_at"]) if source is not None else None
    when = datetime.fromisoformat(str(received)) if received else None
    watched = source.data.get("watched") if source is not None else None
    return reply_lines.refusal(view, ctx.cfg, ctx.inputs.raw_input, when, watched) is not None


def _owed_again(view: Any, ctx: Context) -> Any | None:
    """The reply owed that the message being read, sent from here, may only have held off (`reply_ended.owed_again`)."""
    source = view.get("source", ctx.inputs.source) if ctx.inputs.source else None
    return reply_ended.owed_again(view, source, _request_data(ctx).get("may_answer") or [])


def _cited(view: Any, ctx: Context, op: OpModel, quote: str) -> str | None:
    """What a step's quote is cited as: the input that holds the words. A reply still owed after the person's own
    message only held the asker off may quote the ask instead, which the assistant was shown beside that message."""
    if (source := ctx.inputs.evidence_source(quote)) is not None:
        return source
    if not isinstance(op, ActionAddOp) or not op.reply_owed or (again := _owed_again(view, ctx)) is None:
        return None
    ask = again.data["replies_to"]
    text = source_text(Workspace(ctx.store.path.parent), ctx.store, ask)
    return ask if proves(quote, text, ctx.inputs.plain_words) else None


#: What sending a reply writes on the to-do that asked for it (`engine/reply_sent.py`).
_ENDED_BY_SENDING = {"status", "done_by", "reported_by"}


def _taken_back(ctx: Context) -> frozenset[str]:
    """The replies owed that sending the message being read ended and that someone has changed since."""
    view = ctx.store.read()
    source = view.get("source", ctx.inputs.source) if ctx.inputs.source else None
    return reply_ended.by_replies(view, reply_ended.act_of(view, source)).theirs


def _without_a_reply_to_nobody(cs: ChangesetIn, ctx: Context) -> ChangesetIn:
    """The answer with each reply owed that nobody waits for kept as a plain to-do: what there is to do is real, so only
    the reply, who it was to and the message it answered are left out."""
    if not any(isinstance(op, ActionAddOp) and op.reply_owed for op in cs.ops):
        return cs
    view = ctx.store.read()
    if _owed_again(view, ctx) is not None or _taken_back(ctx) or not _owed_to_nobody(view, ctx):
        return cs
    plain = {"reply_owed": False, "reply": None, "reply_from": [], "reply_needs": None}
    ops = [op.model_copy(update=plain) if isinstance(op, ActionAddOp) and op.reply_owed else op for op in cs.ops]
    return cs.model_copy(update={"ops": ops})


def _reply_owed_problem(view: Any, ctx: Context, op: ActionAddOp, earlier: Sequence[Any]) -> str | None:
    """Why an action marked as a reply owed can't be one, or None: it is the person's own to do, and neither an open
    reply owed nor an `earlier` step of the same answer already answers that message. One that nobody waits for was
    made a plain to-do before (`_without_a_reply_to_nobody`)."""
    for name in op.owners:
        found = ctx.people.resolve(name)
        if found.status == "ok" and found.person != ctx.people.pm:
            return "a reply owed is the person's own to do: it can't be owned by someone else"
    if any(isinstance(o, ActionAddOp) and o.reply_owed for o in earlier):
        return "one message is owed one reply: an earlier step of this answer adds it already"
    again = _owed_again(view, ctx)
    message = again.data["replies_to"] if again is not None else ctx.inputs.source
    if message:
        for other in view.find("action", {"replies_to": message}):
            if other.data.get("reply_owed") and other.data["status"] in ("open", "held"):
                return f"{other.id} is already the reply owed for this message"
    return None


def _named_records(view: Any, op: OpModel) -> list[dict[str, Any]]:
    """The facts, actions and questions a draft names by id in its own words (an id in a title is refused elsewhere), as
    the records it draws on."""
    words = " ".join(str(getattr(op, name, None) or "") for name in ("title", "text", "reply", "matters_for"))
    return acts.named_records(view, words)


def _audience_problem(view: Any, ctx: Context, op: QuestionAddOp | QuestionMoveOp | ActionAddOp) -> str | None:
    """Why a draft to someone can't go to them, or None (design 6.35): a source it draws on (the input's own, the one a
    quote of its evidence is from, and for a rerouted question the one it was asked from), or a record it names that
    was made from one, is limited to people the recipient isn't among. The reader of a reply is the input's sender; a
    reply owed answers its own message, whose limit never counts against the one who sent it."""
    evidence = _evidence(op)
    drawn = [ctx.inputs.source, ctx.inputs.evidence_source(evidence.quote) if evidence is not None else None]
    records = _named_records(view, op)
    if isinstance(op, QuestionAddOp):
        return audience.recipient_problem(view, ctx.people, drawn, op.to, records)
    if isinstance(op, QuestionMoveOp):
        asked = view.get("question", op.id)
        return audience.recipient_problem(view, ctx.people, [asked.data.get("source")] if asked else [], op.to, records)
    read = reply_lines.read_message(ctx.inputs.raw_input)
    if read is None:
        return None  # no sender to read it, so no reader to check
    if op.reply_owed:
        drawn = [s for s in drawn if s != ctx.inputs.source]
    reader = reply_lines.asker_of(ctx.people, ctx.inputs.raw_input) or read.sender
    return audience.recipient_problem(view, ctx.people, drawn, reader, records)


def _audience_names(ctx: Context, names: list[str]) -> tuple[list[str], str | None]:
    """People named for an audience, as it keeps them: known people by id, an address as the lowercased address. The
    second value says which name is neither."""
    kept: list[str] = []
    for name in names:
        resolved = ctx.people.resolve(name)
        if resolved.status == "ok":
            who = resolved.person
        elif "@" in name:
            who = mail_addresses.one(name).email.lower() or None
        else:
            return kept, f"{name!r} isn't one known person or an address"
        if who is not None and who not in kept:
            kept.append(who)
    return kept, None


def _message_people(ctx: Context, source: Any) -> list[str]:
    """The people a source's message went to and came from, as its saved text says."""
    text = source_text(Workspace(ctx.store.path.parent), ctx.store, source.id)
    return audience.people_of(text, ctx.people, watched=source.data.get("watched"))


def source_limit_problem(view: Any, ctx: Context, op: SourceLimitOp) -> tuple[str, str] | None:
    """Why the assistant can't narrow a source to a group, as (check, message), or None. It narrows only the message
    this run was given, and only to people already among those it may go to: the limit it has, else the people the
    message went to and came from."""
    found = view.get("source", op.id)
    if found is None:
        return "targets", f"there is no source {op.id}"
    if ctx.actor != "pm" and op.id != ctx.inputs.source:
        return "targets", "the limit can only be set on this input's own message, not on another"
    group, bad = _audience_names(ctx, op.people)
    if bad:
        return "targets", bad
    current = found.data.get("audience")
    allowed = {"people": current["people"] if current else _message_people(ctx, found)}
    outside = [
        who
        for who in group
        if not audience.within(allowed, ctx.people, who if who in ctx.people.records else None, who)
    ]
    if outside:
        names = ", ".join(_shown_name(ctx, who) for who in outside)
        return "audience", f"a limit can only narrow: {names} isn't among the people this message may go to"
    return None


def source_widen_problem(view: Any, ctx: Context, op: SourceWidenOp) -> str | None:
    """Why a source's limit can't be widened, or None: it has to be limited, and the people to add known."""
    found = view.get("source", op.id)
    if found is None:
        return f"there is no source {op.id}"
    if not found.data.get("audience"):
        return f"source {op.id} isn't limited"
    return _audience_names(ctx, op.people)[1]


def accept_copy_problem(view: Any, ctx: Context, op: WatchAcceptCopyOp) -> str | None:
    """Why a source's older copy can't be taken as the one to use from now on, or None: the source has to be there and
    be serving an older copy that nothing was compared with."""
    from engine import watch

    source = next((s for s in ctx.cfg.watch.sources if s.id == op.source), None)
    if source is None:
        return f"there is no source {op.source}"
    found = watch.older_copy(view, source)
    if found is None:
        return f"source {op.source} isn't serving an older copy"
    if found.made_at is None:
        return f"source {op.source} didn't say when its older copy was made"
    return None


def _accept_copy(tx: Tx, op: WatchAcceptCopyOp, ctx: Context, w: WriteContext) -> list[dict[str, Any]]:
    """Make the newest-copy mark of a source the time of the older copy it serves now: recorded on the read that served
    it, with the mark it replaces. Nothing else changes, so Undo puts the earlier state back."""
    from engine import watch

    source = next(s for s in ctx.cfg.watch.sources if s.id == op.source)
    found = watch.older_copy(tx, source)
    run = tx.get("watch_run", found.run)
    was = watch.newest_copy_mark(watch.worked_runs(tx, source.id))
    tx.update(
        "watch_run",
        run.id,
        {"copy_baseline": found.made_at, "copy_baseline_was": was.isoformat() if was else None},
        w,
        read_version=run.version,
    )
    return [{"kind": "watch_run", "id": run.id}]


def _change_audience(tx: Tx, op: SourceLimitOp | SourceWidenOp, ctx: Context, w: WriteContext) -> list[dict[str, Any]]:
    """Narrow or widen a source's audience, or take the limit off. One field changes, so Undo puts the earlier
    audience (or none) back."""
    cur = tx.get("source", op.id)
    old = cur.data.get("audience")
    if isinstance(op, SourceLimitOp):
        group, _ = _audience_names(ctx, op.people)
        why = (old or {}).get("why") or op.evidence.quote[: audience.WHY_MAX]
        new: dict[str, Any] | None = {
            "marking": None,
            "widened_by": None,
            **(old or {}),
            "why": why,
            "people": group,
            "group": op.group,
        }
    elif op.open:
        new = None
    else:
        added, _ = _audience_names(ctx, op.people)
        new = {
            **old,
            "people": [*old["people"], *(who for who in added if who not in old["people"])],
            "widened_by": ctx.people.pm,
        }
    tx.update("source", op.id, {"audience": new}, w, read_version=cur.version)
    return [{"kind": "source", "id": op.id}]


def _input_project(tx: Any, request_id: str | None, source_id: str | None) -> str | None:
    """The project an input is about when the person (or the watched source) settled it: the request's project, else
    the source's only one. None when the input isn't about exactly one project."""
    request = tx.get("request", request_id) if request_id else None
    if request is not None and request.data.get("project"):
        return request.data["project"]
    source = tx.get("source", source_id) if source_id else None
    projects = source.data.get("projects") if source is not None else None
    return projects[0] if projects and len(projects) == 1 else None


def _guessed_recipient(ctx: Context, view: Any, op: QuestionAddOp | ActionAddOp) -> bool:
    """Whether a question or action names someone as the recipient of something the input says was already sent, with
    nobody in the input's words to say it went to them. The person themselves is never a guessed recipient."""
    from engine.unnamed_recipient import guessed_recipient

    if isinstance(op, QuestionAddOp):
        names, text = [op.to], f"{op.title} {op.text}"
    else:
        names, text = list(op.owners), op.text
    recipients = []
    for name in names:
        resolved = ctx.people.resolve(name)
        if resolved.status != "ok" or resolved.person == ctx.people.pm:
            continue
        person = view.get("person", resolved.person)
        if person is not None:
            recipients.append([person.data["full_name"], *person.data.get("aliases", [])])
    return guessed_recipient(
        f"{ctx.inputs.raw_input}\n{ctx.inputs.note}",
        text,
        recipients,
        language_words(ctx.cfg.language, "already_sent_phrases"),
    )


def action_tie_problem(view: Any, op: ActionTieOp) -> str | None:
    """Why an action can't be tied to a calendar entry, or None. The action must be open, the entry must exist and not
    be called off, and the action isn't tied to it already."""
    if (why := action_hold_problem(view, op)) is not None:
        return why
    entry = view.get("event", op.event)
    if entry is None:
        return f"there is no calendar entry {op.event}"
    if entry.data.get("cancelled"):
        return f"calendar entry {op.event} is called off, so nothing is due at it"
    if view.get("action", op.id).data.get("due_event") == op.event:
        return f"action {op.id} is tied to calendar entry {op.event} already"
    return None


def event_guests_problem(view: Any, ctx: Context, op: EventGuestsOp) -> str | None:
    """Why the people on a calendar entry can't be recorded, or None. The entry must exist and not be called off, and
    each name must be one known person other than the person themselves."""
    entry = view.get("event", op.id)
    if entry is None:
        return f"there is no calendar entry {op.id}"
    if entry.data.get("cancelled"):
        return f"calendar entry {op.id} is called off"
    for name in op.people:
        who = ctx.people.resolve(name)
        if who.status != "ok":
            return f"{name} isn't one known person, so they can't be recorded as on the entry"
        if who.person == ctx.people.pm:
            return "the person themselves is on every entry of theirs; leave them out"
    return None


def event_cancel_problem(view: Any, ctx: Context, op: EventCancelOp) -> str | None:
    """Why the assistant can't call a calendar entry off, or None. The entry must exist, not be called off already, and
    be one the assistant made from a mail message that no one has changed (`engine.entry_origin`)."""
    entry = view.get("event", op.id)
    if entry is None:
        return f"there is no calendar entry {op.id}"
    if entry.data.get("cancelled"):
        return f"calendar entry {op.id} is called off already"
    return not_from_mail_problem(view, entry)


def action_unhold_problem(view: Any, op: ActionUnholdOp) -> str | None:
    """Why an action can't be taken off hold, or None. It must exist, be open or still waiting for an owner (a separate
    state: the hold lifts and it keeps waiting for one), and be on hold."""
    found = view.get("action", op.id)
    if found is None:
        return f"there is no action {op.id}"
    status = found.data["status"]
    if status not in ("open", "held"):
        return f"action {op.id} is already {status}"
    if not found.data.get("on_hold"):
        return f"action {op.id} isn't on hold"
    return None


def question_correction_problem(ctx: Context, view: Any, op: OpModel) -> str | None:
    """Why the person's correction of a question can't apply, or None. The question must exist and still be open or
    sent; one that holds something until it is answered (who a name is, who owns an action) is answered where the item
    waits, so it isn't reworded, moved or dropped here. A reroute goes to one known person other than the one it is
    for, and a question can only be marked sent while it is open, on a day that isn't in the future."""
    qid = op.id  # type: ignore[attr-defined]
    found = view.get("question", qid)
    if found is None:
        return f"there is no question {qid}"
    if isinstance(op, QuestionAskAgainOp):
        return None if found.data["status"] == "dropped" else f"question {qid} wasn't dropped"
    reopens = (
        isinstance(op, QuestionUpdateOp) and found.data["status"] == "answered" and _judging_answer(view, ctx, qid)
    )
    if found.data["status"] not in ("open", "sent") and not reopens:
        return f"question {qid} is already closed"
    if ctx.actor != "pm" and only_the_person_closes(found):
        return ONLY_THE_PERSON_CLOSES
    ended = isinstance(op, QuestionDropOp) and op.reason == endings.PROJECT_ENDED
    if found.data.get("resolves") and not (
        isinstance(op, QuestionDropOp)
        and (ended or ("drop" in may_change(view, found) if ctx.actor == "pm" else waits_on_nothing(view, found)))
    ):
        return "something waits for the answer to this one, so it stays until it is answered"
    if isinstance(op, QuestionMoveOp):
        resolved = ctx.people.resolve(op.to)
        if resolved.status != "ok":
            return f"{op.to!r} isn't one known person"
        if resolved.person == found.data["to"]:
            return f"question {qid} is already for that person"
    if isinstance(op, QuestionMarkSentOp):
        if found.data["status"] != "open":
            return f"question {qid} is already marked as sent"
        if op.on is not None and op.on > local_day(datetime.fromisoformat(ctx.store.clock()), zone(ctx.cfg)):
            return "a question can't have been sent on a day that hasn't come"
    return None


_KEY_WORD = re.compile(r"[a-z0-9]{2,}")


def question_key(to: str | None, title: str) -> str:
    """A question's key: whom it is for and its subject (the words of its title, without links, in any order)."""
    words = sorted(set(_KEY_WORD.findall(normalize(without_links(title)))))
    return f"{to or ''}|{' '.join(words)}"


def _closed_question_problem(ctx: Context, view: Any, op: QuestionAddOp, to: str | None) -> str | None:
    """Why a question can't be asked: the person was asked the same thing before (the same key), and it was answered or
    dropped. The earlier answer is quoted. A newer source that contradicts the answer is asked as a conflict
    (`asks_about` mistake, naming what changed in its sides), which this never refuses."""
    from engine import follow_on

    if to is None or op.term or ctx.actor == "pm":
        return None
    key = question_key(to, op.title)
    own = provenance.own_items(view, ctx.cfg, _item_sides(view, ctx, op))
    for question in view.shared_list("question"):
        data = question.data
        if data["status"] not in ("answered", "dropped") or data["to"] != to or not own(question):
            continue
        if follow_on.was_replaced(data) or ended_questions.closed_with_todo(data):
            continue  # nobody answered or dropped it: it asked about a day, or a to-do, that is no longer the one
        if (data.get("key") or question_key(to, data["title"])) != key:
            continue
        if op.asks_about == "mistake" and _newer_than_close(ctx, view, question):
            continue
        if data["status"] == "answered":
            said = f"it was answered: {data.get('answer') or '(no words)'!r}"
        else:
            reason = data.get("dropped_reason") or "no reason given"
            said = f"it was dropped ({reason}) and stays dropped unless the person asks again"
        return (
            f"{question.id} already asked this of the same person, and {said}. Don't ask it again. If a newer source "
            "contradicts that answer, ask it as a conflict (asks_about mistake) and name in the sides what changed"
        )
    return None


def _newer_than_close(ctx: Context, view: Any, question: Any) -> bool:
    """Whether the input this change is made from reached the workspace after the question was answered or dropped."""
    source = view.get("source", ctx.inputs.source) if ctx.inputs.source else None
    if source is None:
        return False
    closed = [
        e["at"]
        for e in view.ledger(kind="question", record_id=question.id)
        if e["field"] == "status" and e["after"] in ("answered", "dropped")
    ]
    return bool(closed) and datetime.fromisoformat(str(source.data["received_at"])) > datetime.fromisoformat(closed[-1])


def _reworded_closed_question(ctx: Context, view: Any, op: QuestionAddOp, to: str | None) -> str | None:
    """The words that tell the assistant a new question may be one already answered or dropped, asked again in other
    words (`_closed_question_problem` refuses only the same key): an answered or dropped question to the same person, of
    any age, whose title is as alike as `closed_similarity`, or half of it when both name the same ticket or record.
    None when there is none. A rule that only points; what the question means stays the assistant's call, which stands
    after the return (`JUDGMENT_LINTS`)."""
    from engine import follow_on

    if to is None or op.term or ctx.actor == "pm":
        return None
    tuning = ctx.cfg.checks.tuning.near_duplicate_question
    own = set(id_words.ID.findall(f"{op.title} {op.text}"))
    on_side = provenance.own_items(view, ctx.cfg, _item_sides(view, ctx, op))
    for question in view.shared_list("question"):
        data = question.data
        if (
            data["status"] not in ("answered", "dropped")
            or data["to"] != to
            or not on_side(question)
            or follow_on.was_replaced(data)
            or ended_questions.closed_with_todo(data)
        ):
            continue
        if (data.get("key") or question_key(to, data["title"])) == question_key(to, op.title):
            continue  # the same key is the invariant's
        if op.asks_about == "mistake" and _newer_than_close(ctx, view, question):
            continue
        shares = bool(own & set(id_words.ID.findall(f"{data['title']} {data.get('text') or ''}")))
        if _similar(op.title, data["title"]) < tuning.closed_similarity * (0.5 if shares else 1):
            continue
        if data["status"] == "answered":
            said = f"answered: {data.get('answer') or '(no words)'!r}"
        else:
            why = data.get("dropped_reason") or "no reason given"
            said = f"dropped ({why}) and stays dropped unless the person asks again"
        return (
            f"this looks like {question.id} ({data['title']!r}), already {said}. Don't ask it again in other words; "
            "if it is a different question, say what is different in its text"
        )
    return None


def _near_duplicate_question(
    ctx: Context, view: Any, title: str, to: str | None, own: Callable[[Any], bool]
) -> Any | None:
    """The open question, or the one answered within the configured days, to the same person, among those `own` lets
    through, whose title is as alike as the configured similarity to `title`; None when there is none."""
    from engine import follow_on

    tuning = ctx.cfg.checks.tuning.near_duplicate_question
    since = datetime.fromisoformat(ctx.store.clock()) - timedelta(days=tuning.days)
    for question in view.shared_list("question"):
        if question.data["to"] != to or not own(question):
            continue
        status = question.data["status"]
        if status not in ("open", "sent", "dropped", "answered") or follow_on.was_replaced(question.data):
            continue
        if _similar(title, question.data["title"]) < tuning.similarity:
            continue
        if status == "answered":
            # When it was answered is in its own entries, read only for a question that is alike.
            answered = [
                e["at"]
                for e in ctx.store.read().ledger(kind="question", record_id=question.id, fields=("status",))
                if e["after"] == "answered"
            ]
            if not answered or datetime.fromisoformat(answered[-1]) < since:
                continue
        return question
    return None


def compare_words(text: str) -> frozenset[str]:
    """The words two texts are compared by: links left out, normalized."""
    return frozenset(_WORD.findall(normalize(without_links(text))))


def similar_words(wa: frozenset[str], wb: frozenset[str]) -> float:
    """How alike two texts are from their words (`compare_words`): the words they share over all their words."""
    return len(wa & wb) / len(wa | wb) if wa and wb else 0.0


def _similar(a: str, b: str) -> float:
    return similar_words(compare_words(a), compare_words(b))


def needs_another_round(problems: list[Problem], *, judgment_asked: bool = False) -> bool:
    """Whether the answer goes back. A judgment lint (`JUDGMENT_LINTS`) is a question put to the assistant once: after
    it was put, the answer the assistant gives to it stands, so it never sends the answer back again."""
    return any(
        p.severity in ("refuse", "return") and not (judgment_asked and p.check in JUDGMENT_LINTS) for p in problems
    )


def asks_judgment(problems: list[Problem]) -> bool:
    """Whether a judgment lint is among the findings the answer goes back with."""
    return any(p.severity in ("refuse", "return") and p.check in JUDGMENT_LINTS for p in problems)


#: The judgment lints that guard what the person's own note asked for (a hold, a choice left open): still failing after
#: their return round, the answer goes once to the stronger model, whose answer then stands.
ESCALATING_NETS = frozenset(
    {"hold-as-note", "undecided-as-note", "guess-not-applied", "own-note-kept-nothing", "promise-left-out"}
)


def still_netted(problems: list[Problem]) -> bool:
    """Whether a net on the person's own note (`ESCALATING_NETS`) still finds the answer missing what the note asked."""
    return any(p.severity in ("refuse", "return") and p.check in ESCALATING_NETS for p in problems)


def needs_escalation(problems: list[Problem]) -> bool:
    """Whether problems still left after the last round call for a stronger model: not the ones whose answer stands
    once the assistant has had its say (`JUDGMENT_LINTS`), except the nets on the person's own note
    (`ESCALATING_NETS`), which go once to the stronger model; its answer stands."""
    return any(p.severity in ("refuse", "return") and p.check not in JUDGMENT_LINTS for p in problems) or still_netted(
        problems
    )


def feedback(problems: list[Problem]) -> str:
    lines = [
        (f"- op {p.op}: {p.message}" if p.op is not None else f"- {p.message}")
        + (f' (the passage: "{p.passage}")' if p.passage else "")
        + (f" {p.guidance}" if p.guidance else "")
        for p in problems
        if p.severity in ("refuse", "return")
    ]
    return (
        "Your previous answer had these problems:\n"
        + "\n".join(lines)
        + ("\nAnswer again with the complete corrected JSON object.")
    )


# ---- apply -----------------------------------------------------------------------------------------------------------


@dataclass
class OpOutcome:
    index: int
    op: dict[str, Any]
    status: Literal["applied", "held", "refused", "undone"]
    group: str
    records: list[dict[str, Any]] = field(default_factory=list)
    reason: str | None = None
    question: str | None = None
    problems: list[dict[str, Any]] = field(default_factory=list)
    label: str | None = None
    reporter: str | None = None  # for a held ending: who the input says reported it, credited when it is kept
    answer_group: str | None = None  # the label its task kind gave it, so the review shows the answer by group
    read_back: dict[str, Any] | None = None  # for a rule: what it applies to, leaves alone, overlaps and would change
    waits_for: int | None = (
        None  # the earlier step whose record this one names ($new:<n>) and that waits for the person
    )
    then: str | None = None  # with `waits_for`: why it still waits for the person once that step is in
    by_kind: dict[str, Any] | None = None  # what was learned, applied here only because the item is of its kind
    asks: dict[str, Any] | None = None  # for a hold that asks which of the records kept a name means: what to ask
    lapsed: dict[str, Any] | None = None  # for a step closed with no answer of its own: when, and why it had waited
    side_open: dict[str, Any] | None = None  # for an item made before its side was known: the links left off it


def _read_back(op: OpModel, view: Any, ctx: Context) -> dict[str, Any] | None:
    """The read-back of a rule being added, worked out before it is applied so its overlaps and its count are what the
    person's words would change (design 6.7). Nothing for any other op."""
    if not isinstance(op, RuleAddOp):
        return None
    replaced_by_it = _rules_it_replaces(view, ctx, op)
    return read_back.read_back(
        ctx.store,
        view,
        op.applies_to,
        op.constrains,
        replaces=replaced_by_it,
        people=ctx.people,
        pauses=op.pauses,
        until=op.until,
        check=op.check,
    )


def _rules_it_replaces(view: Any, ctx: Context, op: RuleAddOp) -> list[Any]:
    """The rules in force that a rule takes the place of: those it contradicts, when it is what the person said in their
    own words, with no outside words beside them, and covers all that each older one does. Otherwise none."""
    if not op.contradicts or ctx.confirmed_by_pm or not _from_pm(view, ctx) or _outside_beside_note(ctx):
        return []
    if learn.is_learning(view.get("request", ctx.inputs.request).data["task"]):
        return []  # worded by the assistant from a correction, so it waits for the person's yes
    against = rule_contradiction.contradicted(view, op)
    return against if all(rule_contradiction.takes_the_place(op, rule) for rule in against) else []


def _label(op: OpModel, view: Any = None, store: Store | None = None) -> str | None:
    """An op's own one-line label, the one place every screen's label for an op is made (design 7.14): it names each
    record by its title in quotes, or by its kind in words when it has no title, never by its id. A plugin op's
    `describe` may take a read view, to name the records it changes."""
    import inspect

    if isinstance(op, PersonStanceOp) and view is not None:
        found = view.get("person", op.id)
        if found is not None:
            return f"Change who {found.data['full_name']} is to you: {STANCE_PLAIN[op.stance]}"
    if isinstance(op, AgendaAddOp) and view is not None:
        meeting = view.get(*agenda_module.meeting_of(op))
        item = view.get(*agenda_module.item_of(op))
        if meeting is not None and item is not None:
            return " ".join(f"Put '{agenda_module.words_of(item)}' on the agenda of {meeting.data['title']}".split())[
                :200
            ]
    if isinstance(op, PersonContactOp) and view is not None:
        found = view.get("person", op.person)
        if found is not None:
            return " ".join(f"Add {op.kind} for {found.data['full_name']}: {op.value}".split())[:200]
    try:
        takes_view = len(inspect.signature(op.describe).parameters) >= 1
        if "/" in op.op:  # a plugin's op reads records through its own view of them
            if takes_view and view is not None and store is not None:
                from engine.plugin_api import ReadView

                text = op.describe(store.plugins._with_files(ReadView(view, op.op.split("/", 1)[0])))
            else:
                text = op.describe() if not takes_view else None
        else:  # a core op names its records by title through the view, and without one by their kind in words
            text = op.describe(view) if takes_view else op.describe()
    except Exception:
        return None
    if not isinstance(text, str) or not text.strip():
        return None
    words = " ".join(text.split())[:200]
    return words[:1].upper() + words[1:]


def is_confirm(kind: str, current: dict[str, Any], fields: dict[str, Any]) -> bool:
    """Whether a change is the person confirming an inferred fact: its basis becomes theirs and nothing else changes.
    It is the only change to a fact's basis, and it comes only from the person's own edit."""
    return kind == "fact" and current.get("basis") == "inferred" and fields == {"basis": "person"}


def _on_personal(view: Any, cfg: Any, project: str | None) -> bool:
    """Whether a project is on the Personal side: the personal project or one inside it."""
    from engine import sides

    personal = sides.personal_project(view, cfg)
    return personal is not None and sides.side_of_project(view, cfg, project) == personal


def _side_problem(view: Any, cfg: Any, op: Any) -> str | None:
    from engine import sides

    return sides.person_write(view, cfg, {op.field: op.value})[1] if op.field in ("side", "sides") else None


def _project_set_problem(view: Any, ctx: Context, op: Any) -> str | None:
    """Why a `record.set` can't change a project's field: a side keeps only what a group has (design 6.32), and the
    personal project and areas have no target day."""
    fields = {op.field: op.value}
    return (
        (None if ctx.side_removal else sides.side_field_problem(view, ctx.cfg, op.id, fields))
        or sides.no_target_problem(view, ctx.cfg, op.id, fields)
        or _project_name_problem(view, ctx, op.id, fields)
    )


def _project_name_problem(view: Any, ctx: Context, project_id: str, fields: dict[str, Any]) -> str | None:
    """Why a rename or a move of a project is refused: its name is taken in the side it would be in (the one name rule,
    `engine/project_names.py`). A change that leaves the name and the place as they are always passes."""
    from engine.project_names import changed_problem

    if changed_problem(view, ctx.cfg, project_id, fields) is None:
        return None
    name = fields.get("name") or view.get("project", project_id).data["name"]
    return f"there is already a project called {name}"


def _forgotten_problem(view: Any, op: Any) -> str | None:
    """Why an op that changes a forgotten person is refused, or None. Forgetting is the last change to a person: the
    ops that edit, set, add to or move a person's record all name them by id."""
    from engine.people_forget import forgotten_problem

    if isinstance(op, PersonForgetOp):
        return None
    record = getattr(op, "record", None)
    if record is not None and getattr(op, "op", "") == "record.edit":
        return forgotten_problem(view, record.kind, record.id)
    if isinstance(op, RecordSetOp):
        return forgotten_problem(view, op.kind, op.id)
    if getattr(op, "op", "").startswith("person."):
        return forgotten_problem(view, "person", getattr(op, "person", None) or getattr(op, "id", None) or "")
    return None


_TIME_WORDS = re.compile(r"\d{1,2}:\d{2}|\d{1,2}\s*(?:a\.?m\.?|p\.?m\.?)(?!\w)|\bnoon\b|\bmidnight\b|o'clock", re.I)


def _needed_by_problem(op: RecordSetOp, target: Any, ctx: Context) -> str | None:
    """Why a set of a question's Needed by can't apply, or None. The assistant sets it only from words that say when
    (a time only when the words give one), never over a value already there, and never clears it: the person sets,
    corrects and clears it."""
    if ctx.actor == "pm":
        return None
    if op.value is None:
        return "only you clear Needed by"
    if target.data.get("needed_by"):
        return "Needed by is already set; only you correct it"
    if isinstance(op.value, str) and "T" in op.value:
        quote = op.evidence.quote if op.evidence is not None else ""
        if not _TIME_WORDS.search(quote):
            return "the words give a day, not a time: set the day alone"
    return None


def _yes_written(current: Any, op: Any) -> str | None:
    """Why an edit may not touch a yes: an outward act's approval, state, target and account, and a standing yes, change
    only by their own ops, which check what the person was shown. An edit reaches the words of an act still a draft and
    nothing else, so no edit, whoever proposed it, can write a yes the person never gave."""
    if op.record.kind == "standing_yes":
        return "a standing yes changes only where you gave it"
    if op.record.kind != "act" or (current.data["status"] == "draft" and set(op.fields) == {"parts"}):
        return None
    return "only the words of a draft can be changed this way; its own buttons approve it, send it or take it back"


def edit_problem(store: Store, view: Any, op: Any) -> str | None:
    """Why a record.edit can't apply, or None: the fields must exist, be ordinary fields, and leave the record valid,
    its unique groups unique and its references pointing at records that exist."""
    from engine.records import path_field, ref_fields, soft_ref_paths, values_at
    from engine.texts import long_text_fields

    model = store.plugins.records.get(op.record.kind)
    current = view.get(op.record.kind, op.record.id)
    if model is None or current is None:
        return f"there is no {op.record.kind} {op.record.id}"
    if not op.fields:
        return "nothing to change"
    if (why := _yes_written(current, op)) is not None:
        return why
    closed = {"id", "stage", "ext"} | set(long_text_fields(model)) | set(getattr(model, "fixed_fields", ()))
    if knowledge.is_keep(op.record.kind, current.data, dict(op.fields)):
        closed -= {"trust"}  # keeping a proposal makes the person its author, so its content is theirs
    if is_confirm(op.record.kind, current.data, dict(op.fields)):
        closed -= {"basis"}  # confirming what the assistant inferred makes it the person's own word
    for name in op.fields:
        if name not in model.model_fields:
            return f"{op.record.kind} has no field {name}"
        if name in closed:
            return f"{name} can't be changed this way"
    if op.record.kind == "person":
        from engine import sides

        _, why = sides.person_write(view, store.plugins.cfg, dict(op.fields))
        if why:
            return why
        if "facts_side" in op.fields:
            merged_sides = dict(current.data)
            merged_sides.update({k: v for k, v in op.fields.items() if k in ("sides", "side")})
            if why := person_facts.problem(view, store.plugins.cfg, merged_sides, op.fields["facts_side"]):
                return why
    if op.record.kind == "rule" and "text" in op.fields and isinstance(op.fields["text"], str):
        from engine import sender_rules

        if why := sender_rules.reworded(view, store.plugins.cfg, current.data, op.fields["text"])[1]:
            return why
    merged = {**current.data, **op.fields}
    try:
        model.model_validate(merged)
    except ValidationError as err:
        first = err.errors()[0]
        return error_problem(first, f"{op.record.kind}.{first['loc'][0]}") or (
            f"{'.'.join(str(p) for p in first['loc'])}: {first['msg']}"
        )
    for group in model.unique:
        if set(group) & set(op.fields):
            equals = {f: merged.get(f) for f in group}
            if any(s.id != current.id for s in view.find(op.record.kind, equals)):
                if len(group) == 1 and group[0] == "name":
                    return f"there is already a {op.record.kind} called {equals['name']}"
                return f"there is already a {op.record.kind} with " + ", ".join(f"{f}={v}" for f, v in equals.items())
    soft = soft_ref_paths(model)
    for path, target in ref_fields(model):
        if path_field(path) in op.fields:
            # An id the record held already stays, where the record it names may have been removed since.
            held = values_at(current.data, path) if path in soft else []
            for value in values_at(op.fields, path):
                if value is not None and value not in held and view.get(target, value) is None:
                    where = path.replace("[]", "").replace("{}", "")
                    return f"{where} refers to {target} {value}, which doesn't exist"
    return None


def _without_guess(cur: Any, changes: dict[str, Any]) -> dict[str, Any]:
    """A change of a to-do's owners ends the guess from what was learned that set them: the owners are no longer the
    guess, so taking it back can never put the guessed owner over the ones given since."""
    if cur is None or not cur.data.get("by_kind") or "owners" not in changes:
        return changes
    return {**changes, "by_kind": None}


def write_worded(
    tx: Tx, kind: str, record_id: str, fields: dict[str, Any], w: WriteContext, outside: frozenset[str], version: int
) -> None:
    """Write fields of a record as `w`, those in `outside` as words from outside: the person moved them, and whose
    words they are doesn't change by that."""
    own = {k: v for k, v in fields.items() if k not in outside}
    theirs = {k: v for k, v in fields.items() if k in outside}
    if own or not theirs:
        version = tx.update(kind, record_id, own, w, read_version=version).version
    if theirs:
        tx.update(kind, record_id, theirs, replace(w, trust="untrusted"), read_version=version)


def edit_record(store: Store, tx: Tx, op: Any, w: WriteContext, *, outside: frozenset[str] = frozenset()) -> None:
    """Apply an edit of a record's own fields. `outside` names the fields whose words are somebody else's."""
    why = edit_problem(store, tx, op)
    if why:
        raise StoreError(why)
    fields = dict(op.fields)
    if op.record.kind == "person":
        from engine import person_memberships, sides

        cfg = store.plugins.cfg
        fields = sides.person_write(tx, cfg, fields)[0]  # `side` and `sides` are kept in step
        current = tx.get("person", op.record.id)
        try:  # a side's own fields land on the side they are for, and are refused when more than one fits
            fields = person_memberships.edited(
                dict(current.data) if current else {}, fields, sides.personal_project(tx, cfg)
            )
        except person_memberships.MembershipProblem as problem:
            raise StoreError(str(problem)) from None
    before_due = None
    if op.record.kind == "action" and "due" in fields and "text" not in fields:
        was = tx.get("action", op.record.id)
        before_due = was.data.get("due") if was is not None else None
    if op.record.kind == "action" and (was := tx.get("action", op.record.id)) is not None:
        fields = _without_guess(was, fields)
        if "due" in fields and "due_event" not in fields and fields["due"] != was.data.get("due"):
            fields = called_off.own_day(was.data, fields, w.actor == "pm")
        fields = called_off.off_the_entry(was.data, fields)
    if op.record.kind == "event" and fields.get("start") and "exceptions" not in fields:
        # The dates of a repeating entry that were moved or called off go along when the whole entry moves.
        entry = tx.get("event", op.record.id)
        cfg = store.plugins.cfg
        now = datetime.fromisoformat(store.clock())
        # With no date named, the start changed here is the one the record holds, so it is that date that moves.
        moves = op.moves or str(entry.data["start"])
        here, week, start = zone_of(cfg), own_repeats.week_starts(cfg), str(fields["start"])
        along = own_repeats.carried(entry.data, start, here, now, week, moves, worked_out=op.moves_earlier)
        meeting_prep.carry_notes(tx, w, cfg, entry, str(fields["start"]), now, moves)
        fields = {**along, **fields}
    named = tx.get(op.record.kind, op.record.id) if "name" in fields else None
    about_sender = False
    if op.record.kind == "rule" and "text" in fields and (rule := tx.get("rule", op.record.id)) is not None:
        from engine import sender_rules

        # A rule about a sender does what its new words say: its address and its side change with them.
        says = sender_rules.reworded(tx, store.plugins.cfg, rule.data, fields["text"])[0]
        about_sender = any(rule.data.get(k) != v for k, v in says.items())
        fields = {**fields, **says}
    write_worded(tx, op.record.kind, op.record.id, fields, w, outside, op.read_version)
    if about_sender:
        sender_rules.one_side_only(tx, op.record.id, w)
    if before_due is not None and fields["due"] != before_due:
        # The words that ended in the old day lose it: the new due date alone says the day. Written under its own op
        # name, so it is not counted as the person correcting the assistant's wording.
        now = tx.get("action", op.record.id)
        tidied = stale_day.without_day(now.data["text"], str(before_due))
        if tidied != now.data["text"]:
            own = replace(w, op="record.tidy" + (f"#{w.op.partition('#')[2]}" if "#" in w.op else ""))
            tx.update("action", op.record.id, {"text": tidied}, own, read_version=now.version)
    if "name" in fields:
        from engine.organizations import keep_names_together

        was = named.data.get("name") if named is not None else None
        keep_names_together(tx, store.plugins.cfg, op.record.kind, op.record.id, was, fields["name"], w)
    if op.record.kind == "event" and "start" in op.fields:
        follow_event(tx, op.record.id, w, store.plugins.cfg)
    if op.record.kind == "event" and op.fields.keys() & {"start", "cancelled", "dropped"}:
        called_off.sync(tx, op.record.id, w, store.plugins.cfg)


def follow_event(tx: Tx, event_id: str, w: WriteContext, cfg: Any = None) -> list[str]:
    """Move every open promise due at a calendar entry to the entry's day: a date-only move, with no news. Returns the
    actions moved."""
    day = _event_day(tx, event_id, cfg)
    moved = []
    for action in tx.find("action", {"due_event": event_id}):
        if action.data["status"] in ("open", "held") and action.data.get("due") != (day.isoformat() if day else None):
            tx.update("action", action.id, {"due": day.isoformat() if day else None}, w, read_version=action.version)
            moved.append(action.id)
    return moved


def _event_day(tx: Tx, event_id: str, cfg: Any = None) -> date | None:
    entry = tx.get("event", event_id)
    start = entry.data.get("start") if entry is not None else None
    if not start:
        return None
    return day_of(start, zone_of(cfg))


def _within_window(existing: Any, due: date | None, ctx: Context) -> bool:
    """Whether a new promise's date is close enough to an open one's to be the same promise; a missing date on either
    side matches."""
    if not existing or due is None:
        return True
    window = ctx.cfg.checks.tuning.near_duplicate_action.date_window_days
    return abs((date.fromisoformat(str(existing)) - due).days) <= window


def _merge_promise(
    tx: Tx,
    cur: Any,
    op: Any,
    ctx: Context,
    w: WriteContext,
    due: date | None,
    check: bool,
    ev: dict,
    today: date,
    source: str | None,
    urgent: dict[str, Any] | None = None,
) -> None:
    """Fold an identical repeat of an input into the open promise it already made (design 6.33): the same source, words
    and quote, so there is nothing to decide. A date that still differs (inside the window) is shown on the promise as
    news, never dropped silently; the person's own date stays. `urgent` is what the repeat says about it not waiting,
    when the promise kept none."""
    data = cur.data
    changes: dict[str, Any] = {"also_said": [*data.get("also_said", []), ev]}
    if urgent:
        changes["cant_wait"] = urgent
    own = _day_is_theirs(tx, ctx, op)
    words = " ".join(op.due_words.split()) if op.due_words else None
    if due is not None and due.isoformat() != data.get("due"):
        said = words or due.isoformat()
        if not own and data.get("due") and (data.get("due_by_person") or _date_the_person_set(tx, cur, "due")):
            note = f"Another source gives {said}; your date stays"
        else:
            earlier = data.get("due_words") or data.get("due")
            changes |= {"due": due.isoformat(), "due_words": words, "due_check": check}
            changes = called_off.own_day(data, changes, own)
            note = f"Said before: {earlier}" if earlier else None
        if note:
            entry = {"on": today.isoformat(), "text": note, "quote": ev["quote"], "source": source, "delivered": False}
            changes["news"] = [*data.get("news", []), entry]
    tx.update("action", cur.id, changes, w, read_version=cur.version)


def _bring_back(tx: Tx, cur: Any, op: ActionAddOp, ctx: Context, w: WriteContext, due: Any, check: bool) -> None:
    """Put back the reply owed that the person's own reply only held off, saying what is still owed: the same to-do,
    still tied to its message and its asker, so there is never a second one. The reply that went out is no longer its
    draft."""
    changes: dict[str, Any] = {
        "status": "open",
        "done_by": [],
        "reported_by": None,
        "text": op.text,
        "secret_left_out": False,
        **_drafted(tx, op),
    }
    if to := [p for n in op.promised_to if (p := ctx.people.resolve(n).person) is not None]:
        changes["promised_to"] = to
    if due is not None:
        words = " ".join(op.due_words.split()) if op.due_words else None
        day = {"due": due.isoformat(), "due_words": words, "due_check": check, "due_event": None}
        changes |= day | {"due_by_person": _day_is_theirs(tx, ctx, op)}
    tx.update("action", cur.id, changes, w, read_version=cur.version)
    ended_questions.bring_back(tx, cur.id, w)


def _drafted(tx: Tx, op: ActionAddOp) -> dict[str, Any]:
    """The drafted reply of a to-do as it is kept. Where the answer comes from and what it lacks are said beside the
    draft, to the person alone."""
    needs = " ".join((op.reply_needs or "").split()).rstrip(".") or None
    return {
        "reply": op.reply,  # a draft: it stays unreviewed until the person approves or rewords it
        "reply_reviewed": False,
        "reply_from": [f for f in dict.fromkeys(op.reply_from) if tx.get("fact", f)] if op.reply else [],
        "reply_needs": needs if not op.reply else None,
    }


def moved_with(problems: list[Problem], before: Sequence[Any], after: Sequence[Any]) -> list[Problem]:
    """The problems found in an answer once steps were taken out of it or added to it: each names the step it was found
    on, wherever that step stands now, and one found on a step that is gone goes with it."""
    place = {id(op): i for i, op in enumerate(after)}
    now = {i: place.get(id(op)) for i, op in enumerate(before)}
    return [
        p if p.op is None else replace(p, op=now[p.op]) for p in problems if p.op is None or now.get(p.op) is not None
    ]


def apply_changeset(
    cs: ChangesetIn,
    problems: list[Problem],
    ctx: Context,
    *,
    run: str | None,
    now: datetime | None = None,
    extra: dict[str, Any] | None = None,
    all_or_nothing: bool = False,
    labeler: Any = None,
    finish: Callable[[Tx, str], None] | None = None,
) -> str:
    """Apply what passed, hold what needs the PM, record refusals. Returns the changeset id. With `all_or_nothing`,
    one refused op rolls everything back, and the changeset is recorded as rejected with every op refused. A `labeler`
    (a task kind's grouping of its answer, `PluginHost.answer_labels`) gives each op its group for the review; if it
    fails on any op, none is grouped. `finish` is called with the transaction and the changeset id inside the same
    transaction that records the change, so what marks the work done is kept or lost with the change itself."""
    now = now or datetime.now(UTC)
    ctx.run = run
    cs = _owed_by_the_writer(_without_a_reply_to_nobody(_as_people_are_now(cs, ctx), ctx), ctx)
    cs = endings.wind_down(restatements(with_years(cs, ctx, now), ctx), ctx)
    ctx.asked_here = _questions_named(cs)
    # A value still written down after the return is left out here, before anything is kept or logged; what was said
    # about the step with it in is checked again without it.
    cs, no_secret = secrets_kept.leave_out(cs, ctx)
    problems = [p for p in problems if p.check != secrets_kept.CHECK and p.op not in no_secret]
    problems += [secrets_kept.left_out(i) for i in no_secret]
    cs, undated = without_unstated_days(cs, ctx)
    cs, unsaid = without_unsaid_urgency(cs, ctx)
    problems = [p for p in problems if (p.op, p.message) not in undated | unsaid]
    # Recheck at the write boundary: callers cannot bypass plugin validators or tiers.
    problems = list(dict.fromkeys([*problems, *check(cs, ctx)]))
    # The day an op is written under is the person's own day, not the server's: a to-do's news, log line or hold is
    # dated where they are.
    today = local_day(now, zone(ctx.cfg))
    by_op: dict[int, list[Problem]] = {}
    for p in problems:
        if p.op is not None:
            by_op.setdefault(p.op, []).append(p)
    # A refusal of the answer as a whole (it lacks an op its task kind requires) refuses every op in it.
    whole = [p for p in problems if p.op is None and p.severity == "refuse"]

    try:
        with ctx.store.transaction() as tx:
            tx.edit_signals = ctx.edit_signals
            if ctx.still is not None and (why := ctx.still(tx)) is not None:
                whole.append(Problem("record-changed", "refuse", None, why))
            cs_id = tx.new_id("changeset")
            outcomes: list[OpOutcome] = []
            removed: set[tuple[str, str]] = set()  # what earlier steps of this change already removed
            seen = dict(ctx.reads)  # the version of each record the run read, as this change's own steps leave it
            news = NewRefs()  # the records earlier steps made, for the `$new:<n>` values of the steps after them
            guesses = {g.op: g.entry for g in cs.by_kind}  # steps decided by what was learned for a kind of work
            # The step that asks whether the sender is the person of that name: what names them waits on its answer.
            sender_step = next(
                (
                    i
                    for i, op in enumerate(cs.ops)
                    if any(p.message == SENDER_WAITS for p in by_op.get(i, []))
                    and not any(p.severity == "refuse" for p in by_op[i])
                ),
                None,
            )
            for i, op in ctx.steps(cs.ops):
                mine = list(by_op.get(i, [])) + [replace(p, op=i) for p in whole]
                waits_for = open_name = asks_org = None
                op = cs.ops[i] = _naming_who(op, outcomes)
                try:
                    op = news.resolve(op, i, ctx.store)
                except StoreError as err:
                    # A step that names what an earlier step makes, when that step waits for the person, waits with it
                    # and comes in when the person says yes to it (`_release_waiting_on`); anything else is refused.
                    held_before = [
                        n
                        for n, dropped in referenced(op.model_dump(mode="json", exclude_none=True))
                        if not dropped and n < i and (outcomes[n].status == "held" or outcomes[n].lapsed)
                    ]
                    if held_before and (unfiled := _made_unfiled(op, held_before, outcomes)) is not None:
                        # Work under a project that is still a question is made now, on no project: the answer files it.
                        op = cs.ops[i] = news.resolve(unfiled, i, ctx.store)
                        mine = [p for p in mine if p.check != "new-reference" and "$new:" not in p.message]
                    elif held_before:
                        waits_for = held_before[0]
                        # What the checks found only because the reference isn't filled in yet goes; the step is
                        # checked in full when it comes in.
                        mine = [p for p in mine if p.check != "new-reference" and "$new:" not in p.message]
                    elif not any(p.check == "new-reference" for p in mine):
                        mine.append(Problem("new-reference", "refuse", i, str(err)))
                if _splits_what_it_corrects(tx, ctx, cs, op) and any(
                    isinstance(other, _TAKES_ITS_PLACE) and any(p.severity == "refuse" for p in by_op.get(n, []))
                    for n, other in enumerate(cs.ops)
                ):
                    # One of those that take its place couldn't be added: the one that holds them all stays meanwhile.
                    mine.append(Problem("split-incomplete", "hold", i, sides.word(ctx.cfg, "hold.split_incomplete")))
                known = {p.message for p in mine if p.check == "plugin-validator"}
                mine += [
                    Problem("plugin-validator", "refuse", i, message)
                    for message in ctx.store.plugins.validators(op, view=tx, origin=origin_of(ctx))
                    if message not in known
                ]
                edited = _edited_since_read(tx, op, seen)
                if edited is GONE:
                    mine.append(Problem("record-changed", "hold", i, _changed_meanwhile(ctx)))
                if waits_for is None and _waits_for_an_answer(mine):
                    # A step that would change two things is two questions: each part waits, and is answered, alone.
                    op, *rest = held_steps.parts(op)
                    cs.ops[i] = op
                    for part in rest:
                        by_op[len(cs.ops)] = [replace(p, op=len(cs.ops)) for p in by_op.get(i, [])]
                        cs.ops.append(part)
                op, side_open = cross_side.made_open(op, mine)
                if side_open:
                    # The item is made now, with the side left open; one question on the run asks which it is for.
                    cs.ops[i], mine = op, [p for p in mine if p.check != cross_side.WAITING]
                outcome = OpOutcome(
                    i,
                    op.model_dump(mode="json", exclude_none=True),
                    "applied",
                    op.group or f"op{i}",
                    side_open=side_open,
                    problems=[asdict(p) for p in mine],
                    label=secrets_kept.label(_label(op, tx, ctx.store), ctx),
                    read_back=_read_back(op, tx, ctx),
                )
                if any(p.severity == "refuse" for p in mine) or _left_out_after_return(mine):
                    outcome.status = "refused"
                    outcome.reason = "; ".join(
                        p.message for p in mine if p.severity == "refuse" or p.check == reply_lines.QUOTED_BELOW
                    )
                elif waits_for is not None and outcomes[waits_for].lapsed is not None:
                    # What it names was not added and is not asked about, so it goes with that step.
                    outcome.status, outcome.waits_for, outcome.reason = "held", waits_for, outcomes[waits_for].reason
                elif any(p.severity == "hold" for p in mine) or _held_after_return(op, mine, ctx):
                    outcome.status = "held"
                    if isinstance(op, ProjectAddOp):
                        outcome.asks = project_side.asks(cs.ops, i, tx, ctx)
                    if isinstance(op, RuleAddOp) and any(p.check == typed_rule.CHECK for p in mine):
                        outcome.asks = typed_rule.asks(op.text, _typed_words(tx, ctx)[0])
                    outcome.reason = "; ".join(p.message for p in _for_the_person(mine))
                    if isinstance(op, EventAddOp) and op.delivery is not None:
                        about = _delivery_kept(tx, ctx, op)
                        if about is not None and not about.data.get("cancelled"):
                            outcome.asks = {"delivery": about.id}  # the one on the schedule: never asked as a new one
                    who = _needs_person_choice(op, ctx) if isinstance(op, ActDraftOp) else None
                    if who is not None and who.startswith("who-is"):
                        # Who a draft goes to is asked first; the draft still waits for the yes once it is known.
                        outcome.reason = who
                else:
                    hold = _needs_person_choice(op, ctx)
                    asked_first = sender_step not in (None, i) and _asks_who_sent(hold, ctx)
                    if (
                        (hold or "").startswith("who-is")
                        and isinstance(op, ActionAddOp)
                        and not asked_first
                        # What somebody owes the person waits until it is known who: it is never a to-do nobody owns.
                        and not _promised_to_person(op, ctx)
                    ):
                        # A to-do is made with the part nobody could place left open, and one question asks for it.
                        open_name, hold = hold, None
                        op = cs.ops[i] = _named_as_written(op, ctx)
                        outcome.op = op.model_dump(mode="json", exclude_none=True)
                    if hold is not None:
                        outcome.status = "held"
                        outcome.reason = hold
                    elif waits_for is not None:
                        # Nothing of its own to ask: it comes in when the step it names does.
                        outcome.status, outcome.waits_for = "held", waits_for
                        outcome.reason = COMES_IN_WITH.format(outcomes[waits_for].label or outcomes[waits_for].op["op"])
                if (
                    outcome.status == "held"
                    and sender_step not in (None, i)
                    and _asks_who_sent(_needs_person_choice(op, ctx), ctx)
                ):
                    # Who the sender is comes first and is asked once; a question of its own is asked after the yes.
                    if any(p.severity == "hold" for p in mine) and not (outcome.reason or "").startswith("who-is"):
                        outcome.then = outcome.reason
                    outcome.waits_for, outcome.reason = sender_step, _sender_step_waits(ctx)
                if waits_for is not None and outcome.status == "applied":
                    outcome.status = "held"  # never applied with an unfilled reference
                gone = _removal_key(op)
                earlier = (
                    None if ctx.actor == "pm" or ctx.confirmed_by_pm else older_news.newer(tx, op, ctx.inputs.source)
                )
                if earlier is not None:
                    pass  # said below
                elif outcome.status == "applied" and gone is not None and gone in removed:
                    # Removing again what an earlier step of this change removed changes nothing: it is skipped.
                    outcome.reason = REPEATED_REMOVAL
                elif outcome.status == "applied":
                    wctx = _wctx(ctx, cs_id, i, op)
                    # Each op in its own savepoint: one that fails is refused alone and leaves nothing behind.
                    tx.sql("SAVEPOINT plugin_op")
                    pending = len(tx.pending)
                    # Who owed a to-do before a step handed it over, for a guess mark that takes the step back.
                    owed_before = (
                        [o["person"] for o in handed.data.get("owners") or [] if o.get("person")]
                        if isinstance(op, ActionOwnersOp) and (handed := tx.get("action", op.id)) is not None
                        else []
                    )
                    try:
                        ready = (
                            _resolved_repeat(tx, op, ctx, [(o.op["op"], o.records) for o in outcomes])
                            if isinstance(op, ActionRepeatOp)
                            else op
                        )
                        try:
                            outcome.records, question = _apply_op(tx, ready, ctx, wctx, today)
                        except OrganizationAsk:
                            # Someone or something new is made with its organization left open, and one question asks.
                            if (unplaced := _without_organization(op)) is None:
                                raise
                            tx.sql("ROLLBACK TO plugin_op")
                            del tx.pending[pending:]
                            outcome.records, question = _apply_op(tx, unplaced, ctx, wctx, today)
                            asks_org, op = op, unplaced
                            cs.ops[i], outcome.op = op, op.model_dump(mode="json", exclude_none=True)
                        if no_secret.get(i):
                            secrets_kept.note_beside(tx, outcome.records, wctx)
                        outcome.question = question
                        made = created_in(tx.pending[pending:], op.op)
                        stopped = _rule_problems(tx, ctx, i, op, outcome.records)
                        if edited and _writes_over(op, edited, _changed_in_dry_run(tx.pending, pending)):
                            # Both changed the same thing: which one stands is the person's to say.
                            stopped.append(Problem("record-changed", "hold", i, _changed_meanwhile(ctx)))
                        if stopped:
                            # What the op wrote breaks a rule the earlier check didn't see: none of it is kept.
                            tx.sql("ROLLBACK TO plugin_op")
                            del tx.pending[pending:]
                            outcome.records, outcome.question = [], None
                            outcome.problems += [asdict(p) for p in stopped]
                            refused = any(p.severity == "refuse" for p in stopped)
                            outcome.status = "refused" if refused else "held"
                            outcome.reason = "; ".join(p.message for p in stopped)
                    except NeedsPerson as err:
                        tx.sql("ROLLBACK TO plugin_op")
                        del tx.pending[pending:]
                        outcome.status, outcome.reason = "held", str(err)
                        outcome.asks = getattr(err, "asks", None)
                    except StoreError as err:
                        tx.sql("ROLLBACK TO plugin_op")
                        del tx.pending[pending:]
                        outcome.status, outcome.reason = "refused", str(err)
                        outcome.problems.append(asdict(Problem(not_added.NOT_SAVED, "refuse", i, str(err))))
                    finally:
                        tx.sql("RELEASE plugin_op")
                    if outcome.status == "applied" and gone is not None:
                        removed.add(gone)
                    if outcome.status == "applied" and seen:
                        for kind, record_id, *_ in tx.pending[pending:]:
                            if (kind, record_id) in seen and (now_there := tx.get(kind, record_id)) is not None:
                                seen[(kind, record_id)] = now_there.version  # this change's own step, not the person's
                    if outcome.status == "applied":
                        news.made(i, op.op, made)
                        if open_name is not None and made is not None:
                            outcome.question = _routing_question(tx, op, i, cs_id, ctx, open_name, action=made[1])
                elif outcome.status == "held" and outcome.reason and outcome.reason.startswith("who-is"):
                    outcome.question = _routing_question(tx, op, i, cs_id, ctx, outcome.reason)
                    outcome.reason = WHO_WAITS
                if outcome.status == "held" and isinstance(op, ENDING_OPS):
                    outcome.reporter = _reporter(ctx)
                if outcome.status in ("applied", "held") and earlier is not None:
                    # A newer message already said otherwise: what an older one says is kept here, not done or asked.
                    outcome.lapsed = {"at": now.isoformat(), "reason": outcome.reason, "with": None, "newer": earlier}
                    outcome.status, outcome.reason, outcome.asks = "undone", held_lapse.SAID_EARLIER, None
                elif outcome.status == "held" and outcome.reason in held_lapse.NOT_ADDED:
                    # Nobody is asked about someone the person never wrote to; a to-do that names them asks who it is.
                    outcome.lapsed = {"at": now.isoformat(), "reason": NEW_PERSON_WAITS, "with": None, "again": True}
                    outcome.status = "undone"
                elif (
                    outcome.status == "held"
                    and ctx.actor == "assistant"
                    and not _typed_note_evidence(ctx, op)
                    and held_lapse.day_over(tx, ctx.cfg, outcome.op, now)
                ):
                    outcome.lapsed = {"at": now.isoformat(), "reason": outcome.reason, "with": None, "again": True}
                    outcome.status, outcome.reason, outcome.asks = "undone", held_lapse.DAY_OVER, None
                elif outcome.status == "held":
                    _not_asked_again(
                        tx, outcome, outcomes, now, ctx.inputs.request, typed=bool(_typed_note_evidence(ctx, op))
                    )
                if labeler is not None:
                    outcome.answer_group = labeler.label(op)
                outcomes.append(outcome)
                if outcome.status != "applied":
                    news.failed(
                        i,
                        op.op,
                        "is waiting for you" if outcome.status == "held" else f"was refused: {outcome.reason}",
                    )
                elif i not in news.names:
                    news.made(i, op.op, None)
                if outcome.status == "applied" and (
                    entry := guesses.get(i) or _guess_given(tx, ctx, op, outcome.records)
                ):
                    outcome.by_kind = _mark_by_kind(tx, ctx, cs_id, i, op, outcome.records, entry, owed_before)
                if outcome.status == "applied" and asks_org is not None:
                    cs.ops.append(_organization_step(asks_org, outcome.records[0]))  # the one question, as a step
                if outcome.status == "applied":
                    proposed = _proposed_reminder(tx, op, outcome.records, ctx, now)
                    if proposed is not None:
                        cs.ops.append(proposed)  # read as the next op, with its own Undo
            if labeler is not None and not labeler.ok:
                for outcome in outcomes:
                    outcome.answer_group = None
            project_news.together(outcomes, COMES_IN_WITH)
            status = "held" if any(o.status == "held" for o in outcomes) else "applied"
            if whole or (outcomes and all(o.status == "refused" for o in outcomes)):
                status = "rejected"  # nothing went through: it never reads as applied
            refused = [o for o in outcomes if o.status == "refused"]
            if all_or_nothing and refused:
                raise _AllOrNothing(outcomes)  # rolls back everything applied above
            _record_changeset(tx, cs_id, cs, outcomes, status, problems, ctx, run, now, extra)

            side_needed.keep_proposed(tx, ctx, cs_id, outcomes)
            if finish is not None:
                finish(tx, cs_id)
    except _AllOrNothing as stopped:
        why = "; ".join(o.reason for o in stopped.outcomes if o.status == "refused" and o.reason)
        for outcome in stopped.outcomes:
            if outcome.status != "refused":
                outcome.status, outcome.records, outcome.question = "refused", [], None
                outcome.reason = f"{REFUSED_WITH}{why}"
        with ctx.store.transaction() as tx:
            cs_id = tx.new_id("changeset")
            _record_changeset(tx, cs_id, cs, stopped.outcomes, "rejected", problems, ctx, run, now, extra)
            if finish is not None:
                finish(tx, cs_id)
        return cs_id
    except StoreError:
        raise  # a write refused with a plain reason: the caller says why
    except (Exception, SystemExit) as err:
        # Any other failure in a step, an exit included, has rolled the whole change back with its transaction.
        # It is recorded as rejected, with why, and the caller sends the work back to be done again.
        why = f"{STEP_FAILED} ({type(err).__name__})"
        failed = [
            OpOutcome(i, op.model_dump(mode="json", exclude_none=True), "refused", op.group or f"op{i}", reason=why)
            for i, op in enumerate(cs.ops)
        ]
        with ctx.store.transaction() as tx:
            cs_id = tx.new_id("changeset")
            _record_changeset(tx, cs_id, cs, failed, "rejected", problems, ctx, run, now, extra)
        raise ChangeFailed(cs_id, why) from err
    # A new person from outside content whose name is a business on file is never put to the person as someone to add:
    # it is set aside as a no would set it aside, so a to-do naming it comes in without it and a question to it goes.
    businesses = _businesses_held_as_people(outcomes, ctx)
    if businesses:
        # One that can't be set aside stays held for the person, who can still say it is a business.
        with contextlib.suppress(StoreError):
            decline_held_many(ctx.store, cs_id, businesses, now=now, reason=BUSINESS_ON_FILE, signals=False)
    ctx.store.plugins.publish("changeset.applied", applied_payload(ctx.store, cs_id), follows=cs_id)
    for done in outcomes:
        if done.status == "applied" and done.op.get("op") == "request.pick_side":
            # The person's pick of a side settles the steps that waited for it, each against the side they picked.

            side_needed.settle(ctx.store, ctx.cfg, done.op["id"])
    if not ctx.answering:
        added_settles.settle(ctx.store, ctx.cfg, cs_id, now=now)
    return cs_id


#: Why a step that asks nothing of its own waits: the step whose yes brings it in.
COMES_IN_WITH = "Comes in with: {}"
#: Why a step that removes what an earlier step of the same change removed was skipped.
REPEATED_REMOVAL = "Already removed by an earlier step of this change"
#: Why a change was rolled back when one of its steps failed unexpectedly.
STEP_FAILED = "Not applied: one step failed, so nothing in this change was kept"


class ChangeFailed(StoreError):
    """A change rolled back because a step failed unexpectedly; `changeset` is the id it was recorded as rejected
    under."""

    def __init__(self, changeset: str, why: str):
        super().__init__(why)
        self.changeset = changeset


BUSINESS_ON_FILE = "A business on file, not a person."


def _businesses_held_as_people(outcomes: list[OpOutcome], ctx: Context) -> list[int]:
    """The held adds of a new person whose name is an organization on file and no person on file: a business."""
    from engine import organizations

    view = ctx.store.read()
    found: list[int] = []
    for done in outcomes:
        if done.status != "held" or done.op.get("op") != "person.add":
            continue
        name = str(done.op.get("full_name") or "").strip()
        if name and organizations.find(view, name) is not None and ctx.people.resolve(name).status != "ok":
            found.append(done.index)
    return found


def _removal_key(op: OpModel) -> tuple[str, str] | None:
    """What a removing op removes, as (kind, id), so a repeat in one change can be skipped; None for other ops."""
    if isinstance(op, RecordDeleteOp):
        return op.record.kind, op.record.id
    if isinstance(op, ActionDropOp):
        return "action", op.id
    if isinstance(op, QuestionDropOp):
        return "question", op.id
    if isinstance(op, RuleRetireOp):
        return "rule", op.id
    if op.op == "knowledge.retire":
        return "knowledge", op.id  # type: ignore[attr-defined]
    if op.op == "list.retire":
        return "list", f"{op.list}/{op.value}"  # type: ignore[attr-defined]
    return None


#: How the reason of an op that was fine itself starts, when its change was applied together or not at all.
REFUSED_WITH = "not applied, because another change in it was refused: "


class _AllOrNothing(Exception):
    def __init__(self, outcomes: list[OpOutcome]):
        self.outcomes = outcomes


def _record_changeset(
    tx: Tx,
    cs_id: str,
    cs: ChangesetIn,
    outcomes: list[OpOutcome],
    status: str,
    problems: list[Problem],
    ctx: Context,
    run: str | None,
    now: datetime,
    extra: dict[str, Any] | None,
) -> None:
    tx.create(
        "changeset",
        {
            "request": ctx.inputs.request,
            "summary": cs.summary,
            "topic": cs.topic,
            "ops": [asdict(o) for o in outcomes],
            "status": status,
            "problems": [asdict(p) for p in problems if p.op is None],
            "trust": ctx.inputs.trust,
            "run": run,
            "created_at": now.isoformat(),
            **(extra or {}),
        },
        WriteContext(actor="engine", trust="trusted", op="changeset.record"),
        record_id=cs_id,
    )


WORDING_LINTS = frozenset({"blocked-wording", "run-on-list"})
#: A day given to a to-do that stays on hold.
HELD_GETS_A_DAY = "held-gets-a-day"
#: Lints that ask the assistant to decide something only it can (is this the same promise, which reading is right). They
#: are put once: whatever the assistant answers on the return round stands, and never costs another round or a stronger
#: tier.
JUDGMENT_LINTS = frozenset(
    {
        "near-duplicate-promise",
        "due-reading-differs",
        "undated-todo",
        "message-as-todo",
        "senders-own-project",
        "hold-as-note",
        "undecided-as-note",
        "kind-is-the-item",
        "asked-draft-missing",
        "owner-asked-after-given",
        "guess-not-applied",
        "own-note-kept-nothing",
        "promise-left-out",
        "due-on-day-off",
        "ending-reading",
        "reply-not-needed",
        "fact-from-notice",
        "fact-repeated",
        "project-unfiled",
        "vague-question",
        "question-reworded-before",
        "summary-first-person",
        "summary-loses-stop",
        "holds-secret",
        "another-order",
        "goes-with-it",
        "number-as-written",
        "question-unanswered",
        "sender-not-confirmed",
        "answer-part-unbacked",
        ask_steps.CHECK,
        correspondents.ANSWER_IS_HERE,
        HELD_GETS_A_DAY,
    }
)
#: Wording lints on an action, which reach whoever owns it: they are told it, in a message worded from its text.
OWNER_WORDING_LINTS = frozenset({"action-stands-alone", "reasoning-in-title"})


def _reaches_someone_else(op: OpModel, ctx: Context) -> bool:
    """Whether the op's item will be put in front of another person: a question to someone other than the PM, or a draft
    with a recipient other than the PM."""
    if isinstance(op, QuestionAddOp):
        return ctx.people.resolve(op.to).person != ctx.people.pm
    if isinstance(op, ActDraftOp):
        return any(ctx.people.resolve(who).person != ctx.people.pm for who in acts.op_recipients(op))
    return False


def _facts_stated_problem(op: ActDraftOp, view: Any) -> str | None:
    """Why the facts a draft states can't go to its readers, or None: a fact named that doesn't exist, or one the
    assistant only inferred (named, or whose words the content states). The person confirms an inference first."""
    for fact_id in op.facts:
        if view.get("fact", fact_id) is None:
            return f"{fact_id} isn't the id of a fact, so the draft can't state it"
    guessed = fact_use.inferred(view, op.facts, op.parts.values())
    if guessed:
        return (
            f"{guessed[0].id} ({guessed[0].data['text']}) was only inferred, and what is only inferred is never stated "
            "to anyone else: leave it out, ask the person, or let them confirm it first"
        )
    return None


def _owned_by_someone_else(op: OpModel, ctx: Context) -> bool:
    """Whether an action will be put in front of another person, as one of its owners is someone other than the PM."""
    return isinstance(op, ActionAddOp) and any(ctx.people.resolve(name).person != ctx.people.pm for name in op.owners)


# A word, for counting how many an action has: each character of a script written without spaces between words (Chinese,
# Japanese kana, Thai) counts as one, so an action in such a script is not read as a single word.
_UNSPACED = "\u0e00-\u0e7f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
_WORDS = re.compile(rf"[{_UNSPACED}]|[^\W{_UNSPACED}]+(?:['’-][^\W{_UNSPACED}]+)*")


def _stands_alone(text: str, ctx: Context) -> bool:
    """Whether an action's words (without links; the words quoted from the input count, being the action) can be read
    with nothing else in front of the reader: it has the fewest words the setting asks for, and no word that points at
    something unseen stands where its object belongs (right after its first word and any lead words, or last after a
    lead word) or sits in a phrase that does so anywhere."""
    words = _WORDS.findall(text.lower())
    if len(words) < ctx.cfg.checks.tuning.action_stands_alone.min_words:
        return False
    language = ctx.cfg.language
    pointers = [p.lower().split() for p in language_words(language, "unanchored_words")]
    single = {p[0] for p in pointers if len(p) == 1}
    phrases = [p for p in pointers if len(p) > 1]
    joined = " " + " ".join(words) + " "
    if any(" " + " ".join(p) + " " in joined for p in phrases):
        return False
    leads = {w.lower() for w in language_words(language, "unanchored_lead_words")}
    # The thing it is done to is the word right after its first word and any lead words ("follow up on that").
    at = 1
    while at < len(words) - 1 and words[at] in leads:
        at += 1
    if at < len(words) and words[at] in single:
        return False
    # Or the last word, when it stands where that word would ("ask the editor about it"); one that ends a clause about
    # something already named ("unless she withdraws it") is not that.
    return not (words[-1] in single and (len(words) - 2 == 0 or words[-2] in leads))


def _waits_for_an_answer(mine: Sequence[Problem]) -> bool:
    """Whether the checks hold a step for the person, and refuse nothing about it."""
    return any(p.severity == "hold" for p in mine) and not any(p.severity == "refuse" for p in mine)


def _not_asked_again(
    tx: Tx, outcome: OpOutcome, earlier: Sequence[OpOutcome], now: datetime, request: str | None, *, typed: bool
) -> None:
    """Close a step that would wait when the same words asked the same thing before and the person said no, or are
    still asking it, and one that waits for such a step: what the person has stands (design 6.7). `request` is the
    request the step comes from. A step that rests on what the person typed for it (`typed`) is asked anew. The question
    of who a sender is stays out of this, with what waits for it: a no to it is kept as a fact, which it is checked
    against before it is asked, and the steps that name the sender would be lost with it."""
    if sender_link.is_offer(asdict(outcome)):
        return
    dropped = [o for o in earlier if outcome.group and o.group == outcome.group and o.op.get("op") == "action.drop"]
    if len(dropped) == 1 and dropped[0].lapsed is not None and dropped[0].op.get("reason") != endings.PROJECT_ENDED:
        # What an add-on closes with a to-do is not asked about on its own once the to-do's ending is settled.
        with_step: int | None = dropped[0].index
        reason = dropped[0].reason
    elif outcome.waits_for is not None:
        if outcome.waits_for >= len(earlier):
            return  # the sender question, which comes after the steps that wait for it
        if (before := earlier[outcome.waits_for]).lapsed is None:
            return
        with_step = before.index
        reason = before.reason
    else:
        reason = held_lapse.settled_before(tx, asdict(outcome), request, typed=typed)
        if reason is None and not typed:
            reason = held_lapse.old_ending_declined(tx, asdict(outcome), request)
        with_step = None
        if reason is None:
            return
    outcome.lapsed = {"at": now.isoformat(), "reason": outcome.reason, "with": with_step, "again": True}
    outcome.status, outcome.reason = "undone", reason


#: The ops that make work which can be on no project until the person says which.
_FILED_LATER = (ActionAddOp, QuestionAddOp, NoteOp, FactOp, EventAddOp)


def _made_unfiled(op: OpModel, held: list[int], outcomes: list[OpOutcome]) -> OpModel | None:
    """The op with no project, when all it waits for is a new project the person hasn't said yes to, so the work is
    made now; None when it needs more than that."""
    if not isinstance(op, _FILED_LATER) or any(outcomes[n].op.get("op") != "project.add" for n in held):
        return None
    unfiled = op.model_copy(update={"project": None})
    waiting = {n for n, _ in referenced(unfiled.model_dump(mode="json", exclude_none=True))}
    return None if waiting & set(held) else unfiled


#: The field that holds the organization of each kind of record an op makes.
_ORG_FIELDS = {"person": "org", "project": "organization"}


def _without_organization(op: OpModel) -> OpModel | None:
    """A new person or project with its organization left open; None for any other op."""
    if isinstance(op, PersonAddOp):
        return op.model_copy(update={"org": None})
    return op.model_copy(update={"organization": None}) if isinstance(op, ProjectAddOp) else None


def _organization_step(op: OpModel, made: dict[str, str]) -> OpModel:
    """The step that sets the organization a new person or project was named with, for the person to settle."""
    field_name = _ORG_FIELDS[made["kind"]]
    return RecordSetOp(op="record.set", field=field_name, value=getattr(op, field_name), **made)


def _proposed_reminder(
    tx: Tx, op: OpModel, records: list[dict[str, str]], ctx: Context, now: datetime
) -> OpModel | None:
    """The `record.set` that proposes a reminder for the dated fact or the to-do an op just made (`engine.dated_facts`),
    or None. It is added to the changeset as one more op, so the reminder is set, shown and undone on its own; the
    person's own changes never get one."""
    if ctx.actor == "pm" or not records:
        return None
    stored = tx.get(records[0]["kind"], records[0]["id"])
    if deleted_reminders.refused(_request_data(ctx), stored.data if stored is not None else None):
        return None

    made = records[0]["id"]
    found: dict[str, Any] | None = None
    if isinstance(op, FactOp) and op.on is not None and records[0]["kind"] == "fact":
        stored = tx.get("fact", made)
        if stored is not None:
            found = dated_facts.fact_reminder(
                ctx.cfg, {**stored.data, "quote": op.evidence.quote, "on": op.on}, made, now, tx
            )
    elif isinstance(op, ActionAddOp) and records[0]["kind"] == "action":
        stored = tx.get("action", made)
        due = stored.data.get("due") if stored is not None else None
        if stored is not None and due:
            found = dated_facts.action_reminder(
                ctx.cfg,
                ctx.inputs.raw_input,
                made,
                date.fromisoformat(str(due)),
                stored.data.get("remind_at"),
                now,
                tx,
            )
    return RecordSetOp.model_validate(found) if found is not None else None


#: What `_edited_since_read` says of a record that is no longer there.
GONE: dict[tuple[str, str], set[str]] = {("", ""): set()}


def _edited_since_read(tx: Tx, op: OpModel, seen: dict[tuple[str, str], int]) -> dict[tuple[str, str], set[str]]:
    """The fields changed since the run read them on the records an op overwrites (an edit the person made while the
    run was working), by record; `GONE` when one of them was removed. Empty for an op that doesn't overwrite, a record
    the run never read, or a change that isn't a run's (`seen` is empty). The run's own earlier steps are allowed for
    in `seen`."""
    found: dict[tuple[str, str], set[str]] = {}
    for key in overwritten_by(op):
        if key not in seen:
            continue
        current = tx.get(*key)
        if current is None:
            return GONE
        if current.version != seen[key]:
            rows = tx.ledger(kind=key[0], record_id=key[1])
            found[key] = {
                name
                for row in rows
                if row["version"] > seen[key] and row.get("field")
                for name in _field_names(key[0], row["field"], row["before"], row["after"])
            }
    return found


#: Fields a step works from without writing them: how a to-do repeats is worked out from its day, and a run of
#: meetings from when each one is.
WORKED_FROM = {"action.repeat": {"due"}, "series.add": {"start", "end"}}


def _writes_over(
    op: OpModel, edited: dict[tuple[str, str], set[str]], written: dict[tuple[str, str], set[str]]
) -> bool:
    """Whether a step wrote, or worked from, a field that someone changed since the run read it."""
    leans = WORKED_FROM.get(op.op, set())
    return any((fields - BOOKKEEPING_FIELDS) & (written.get(key, set()) | leans) for key, fields in edited.items())


def _changed_meanwhile(ctx: Context) -> str:
    from engine.sides import word

    name = (ctx.cfg.workspace.assistant_name or "").strip()
    key = "run.changed_meanwhile" if name else "run.changed_meanwhile.unnamed"
    return word(ctx.cfg, key).format(assistant=name)


#: Why no step of the assistant's closes the question about items that couldn't be read.
ONLY_THE_PERSON_CLOSES = "this one says what couldn't be read, so it stays until the person puts it away themselves"
#: The check on a question the person said not to ask, asked again in other words.
REJECTED_ASK = "rejected-ask"
#: A step on a to-do that names other order, parcel or case numbers than the to-do's: asked about, never added.
ANOTHER_ORDER = "another-order"


def _left_out_after_return(mine: list[Problem]) -> bool:
    """Whether a lint still returned after the fix round leaves the step out: someone else's quoted words, which were
    read when their message came, are never recorded as the person's, and there is nothing to ask."""
    return any(p.check == reply_lines.QUOTED_BELOW and p.severity == "return" for p in mine)


def _held_after_return(op: OpModel, mine: list[Problem], ctx: Context) -> bool:
    """Whether a lint still returned after the fix round holds the op: one of the scope checks, a rule's check, an ask
    the person said not to make, a step that names another order than its to-do's, one a question didn't ask for, or any
    on a message to someone else, which waits for the person's yes on its exact words as it is. The wording of what
    stays in the workspace (a question to someone, a to-do they own) never stops it: it is made, and the person reads
    the words before any go out."""
    returned = _returned(mine)
    goes_out = isinstance(op, ActDraftOp) and _reaches_someone_else(op, ctx)
    return bool(returned) and (
        goes_out or any(p.check in scope.HELD_LINTS | {RULE_CHECK, REJECTED_ASK} | ASKED_ABOUT for p in returned)
    )


#: The judgment lints whose message is a question to the person, which a step waits under.
ASKED_ABOUT = frozenset({ANOTHER_ORDER, ask_steps.CHECK})


def _returned(mine: list[Problem]) -> list[Problem]:
    """The lints still returned after the fix round that can hold a step: not those that only put something to the
    assistant's judgment."""
    return [p for p in mine if p.severity == "return" and p.check not in JUDGMENT_LINTS - ASKED_ABOUT]


def _for_the_person(mine: list[Problem]) -> list[Problem]:
    """What a step that waits says it waits for: what holds it, without what was only put to the assistant."""
    return [p for p in mine if p.severity == "hold" or p in _returned(mine)]


def _as_written(person: str | None, ctx: Context) -> tuple[str, tuple[str, ...]] | None:
    """A person the answer named in full (or by id) whom the input names only by a name others share: that name and the
    people it could be. The input's own words decide who is meant, never the answer's choice of one of them."""
    data = ctx.people.records.get(person or "")
    if data is None:
        return None
    text = normalize(f"{ctx.inputs.raw_input} {ctx.inputs.note}").lower()
    if data["full_name"].lower() in text:
        return None
    # A first name inside someone else's full name names that other person, not this one.
    for other in ctx.people.records.values():
        if other["full_name"].strip():
            text = text.replace(other["full_name"].lower(), " ")
    words = data["full_name"].split()
    for form in [*data.get("aliases", []), *words[:1]]:
        if not re.search(rf"(?<!\w){re.escape(form.lower())}(?!\w)", text):
            continue
        again = ctx.people.resolve(form)
        # A name of two words or more says who by itself, so with one person to pick it is held back for their side.
        held_back = len(form.split()) > 1 and person not in (ctx.people.unsure_sender, ctx.people.other_sender)
        if again.status == "ambiguous" and (len(again.candidates) > 1 or held_back) and person in again.candidates:
            return form, again.candidates
    return None


def _needs_person_choice(op: OpModel, ctx: Context) -> str | None:
    names: list[str] = []
    if isinstance(op, ActionAddOp):
        names = [*op.owners, *op.promised_to]
    elif isinstance(op, ActionOwnersOp):
        names = list(op.owners)
    elif isinstance(op, QuestionAddOp):
        names = [op.to]
    elif isinstance(op, ActDraftOp):
        # A recipient named but not on file waits for the user to say who they are, as a to-do's owner does.
        names = [r.person for r in op.target.recipients if (r.person or "").strip() and not (r.address or "").strip()]
    for name in names:
        r = ctx.people.resolve(name)
        if r.status != "ok":
            if isinstance(op, ActionAddOp) and name in op.owners and _correspondent(ctx, op, name) is not None:
                continue  # the message's own address says who it is
            return f"who-is:{name}:{','.join(r.candidates)}"
        if (written := _as_written(r.person, ctx)) is not None:
            form, candidates = written
            return f"who-is:{form}:{','.join(candidates)}"
    if sender_link.is_about(op, ctx.people.unsure_sender):
        return SENDER_WAITS
    if isinstance(op, PersonAddOp) and _named_by_outside(ctx) and not _vouches_for_sender(ctx, op.full_name):
        from engine import contact_tally, organizations, person_look

        if organizations.find(ctx.store.read(), op.full_name) is not None:
            return BUSINESS_ON_FILE
        known = contact_tally.written_to(ctx.store, ctx.cfg, op.full_name, _named_sender(ctx, op.full_name))
        if known is None or known.address in person_look.taken_back(ctx.store.read()):
            return held_lapse.NOT_WRITTEN if known is None else held_lapse.TAKEN_OUT
        words = {w.strip().lower() for w in ctx.cfg.ui.walkthrough.not_people_names if w.strip()}
        if contact_tally.is_a_business(op.full_name, known.address, words):
            return held_lapse.A_BUSINESS
    if companies.puts_under(op) and ctx.actor != "pm" and not ctx.confirmed_by_pm:
        if whose.forged(ctx.store.read(), ctx.inputs.source):
            return sides.word(ctx.cfg, "companies.forged")
        if companies.unsure(ctx.store.read(), ctx.cfg, op):
            return companies.UNSURE
    if _unasked(ctx) and _borrowed_from_found(ctx, op):
        return sides.word(ctx.cfg, "ask.from_found")
    outside = ctx.actor != "pm" and ctx.inputs.trust != "trusted" and not ctx.confirmed_by_pm
    if isinstance(op, ActionOwnersOp) and outside and not _words_say(ctx.store.read(), ctx, op):
        # Outside content that doesn't plainly name the to-do and who takes it over only suggests it.
        return "Outside content says someone else owes this now: change who owes it?"
    return None


def _correspondent(ctx: Context, op: ActionAddOp, name: str) -> correspondents.Correspondent | None:
    """Who a to-do's owner is by the addresses of the message being read: the reader the person asked, or the writer."""
    return correspondents.reader(ctx, [name]) if op.asked else correspondents.writer(ctx, name)


def _promised_to_person(op: OpModel, ctx: Context) -> bool:
    """Whether a step is something somebody else owes the person, by what they read or what was said to them."""
    return (
        isinstance(op, ActionAddOp)
        and not op.reply_owed
        and ctx.actor != "pm"
        and ctx.inputs.trust == "untrusted"
        and ctx.people.pm is not None
        and any(ctx.people.resolve(n).person == ctx.people.pm for n in op.promised_to)
    )


def _owed_by_the_writer(cs: ChangesetIn, ctx: Context) -> ChangesetIn:
    """What a message promises the person and says of nobody by name is owed by whoever wrote it, so that it is
    followed up with them and never a to-do nobody owns."""
    if not any(_promised_to_person(op, ctx) and not op.owners for op in cs.ops):
        return cs
    message = correspondents.read(ctx)
    sender = message.sender if message is not None and len(message.senders) < 2 else None
    if sender is None or not (sender.email or sender.name) or reply_lines.sent_by_me(ctx.store.read(), ctx.cfg, sender):
        return cs
    by = [sender.email or sender.name]
    ops = [
        op.model_copy(update={"owners": by}) if _promised_to_person(op, ctx) and not op.owners else op for op in cs.ops
    ]
    return cs.model_copy(update={"ops": ops})


def _keep_correspondents(
    tx: Tx, op: ActionAddOp, ctx: Context, w: WriteContext
) -> tuple[ActionAddOp, list[tuple[str, str]]]:
    """The to-do with each owner the message's addresses say named by their id, and what was kept for it, as (kind,
    id): somebody the person has written to who isn't on file yet, and the organization a company is."""
    from engine import companies, person_look

    kept: list[tuple[str, str]] = []
    owners: list[str] = []
    for name in op.owners:
        found = None
        if ctx.actor != "pm" and (op.asked or ctx.people.resolve(name).status != "ok"):
            found = _correspondent(ctx, op, name)
        if found is None:
            owners.append(name)
            continue
        person = found.person
        entry = tx.get("person", person) if person is not None and found.listed else None
        if entry is not None and waits_for_a_name(entry.data):
            # The message says whose address it is: the entry kept for it is somebody's now.
            named = {"full_name": found.name, "unlisted": False}
            tx.update("person", entry.id, named, w, read_version=entry.version)
            ctx.people.add(entry.id, tx.get("person", entry.id).data)
            kept.append(("person", entry.id))
        kind = contact_kind(ctx.cfg, "email")
        away = found.address in person_look.taken_back(tx)
        if person is None and found.company and kind and not away:
            there = companies.entry_at(tx, ctx.cfg, found.address, _item_sides(tx, ctx, op))
            if there is not None:  # another desk of a company there is: one entry, with both addresses
                companies.join_address(tx, there.id, kind, found.address, w)
                person = there.id
        if person is None:
            data: dict[str, Any] = {
                "full_name": found.name or found.address,
                "how_to_reach": {kind: [found.address]} if kind else {},
                "unlisted": not found.listed or away,
                "added_after": _written_by_person(ctx, found.address),
            }
            if (side := _single_side(_item_sides(tx, ctx, op))) is not None:
                data |= sides.person_write(tx, ctx.cfg, {"sides": [side]})[0]
            person = tx.create("person", data, w).id
            kept.append(("person", person))
        if found.company and not found.listed and not away and tx.get("person", person).data.get("unlisted"):
            org = companies.place(tx, ctx.cfg, person, w)
            if org is not None:
                kept.append(("organization", org))
        ctx.people.add(person, tx.get("person", person).data)
        owners.append(person)
    return op.model_copy(update={"owners": owners}), kept


def _written_by_person(ctx: Context, address: str) -> int:
    """How many messages the person has sent to an address."""
    from engine import contact_tally

    found = next((c for c in contact_tally.tally(ctx.store, ctx.cfg) if c.address == address.casefold()), None)
    return found.to_them if found is not None else 0


#: Why a step that names someone nobody can tell waits.
WHO_WAITS = "Waiting for you to say who this is"


def _asks_who_sent(reason: str | None, ctx: Context) -> bool:
    """Whether what a step waits for is who the sender of the input is: it names, or is about, the person whose name
    the sender has."""
    unsure = ctx.people.unsure_sender
    if unsure is None or not reason:
        return False
    return reason == SENDER_WAITS or (reason.startswith("who-is:") and reason.rsplit(":", 1)[-1] == unsure)


def _sender_step_waits(ctx: Context) -> str:
    """Why a step waits when it waits for the person to say who the sender is."""
    name = ctx.people.name(ctx.people.unsure_sender) if ctx.people.unsure_sender else ""
    return sides.word(ctx.cfg, "sender.step_waits").format(name=name)


def _unasked(ctx: Context) -> bool:
    """Whether a step is the assistant's own, of a run a search brought older things to, before the person's yes."""
    return ctx.actor == "assistant" and not ctx.confirmed_by_pm and bool(ctx.inputs.found)


def _not_asked_for(view: Any, ctx: Context, op: OpModel, evidence: EvidenceIn | None) -> str | None:
    """Why a step beside the answer to a question waits, as the wording that says it, or None when the person asked for
    it. They didn't when it rests on words that are saved here or that a search brought, or, for a to-do or a question,
    on words of theirs that only ask, or on ones from an earlier message that this one doesn't complete. A value set
    with no quote is theirs when they typed it, for a to-do or a question in words that do more than ask. The step goes
    back once and then waits for them (design 6.25)."""
    if ctx.actor != "assistant" or ctx.confirmed_by_pm or origin_of(ctx).get("task") != "ask":
        return None
    language, theirs = ctx.cfg.language, ask_steps.on_their_work(op)
    if evidence is None:
        if not isinstance(op, RecordSetOp) or view.get(op.kind, op.id) is None:
            return None
        if not _typed_note(view, ctx).gives_values(op, (op.kind, op.id)):
            return ask_steps.NOT_ASKED
        wanted = ask_steps.asks_for(ctx.inputs.note, language) if theirs else ctx.inputs.note
        said = _reading_of(view, ctx, wanted, about=_noted_record(view, ctx)).gives_values(op, (op.kind, op.id))
        return None if said else ask_steps.ONLY_ASKED
    if ctx.inputs.evidence_source(evidence.quote) is None:
        return None  # refused already
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    from engine import conversation

    completed, others = conversation.typed_before(view, request) if request is not None else ([], [])
    for words, is_now in [(w, True) for w in (ctx.inputs.note, *completed)] + [(w, False) for w in others]:
        if not proves(evidence.quote, words, ctx.inputs.plain_words):
            continue
        if theirs and ask_steps.only_asks(evidence.quote, words, language):
            return ask_steps.ONLY_ASKED
        return None if is_now else ask_steps.ASKED_EARLIER
    return ask_steps.NOT_ASKED


def _borrowed_from_found(ctx: Context, op: Any) -> bool:
    """Whether what a step would write is worded from outside words a search brought: two or more of its words are
    theirs and none of the person's. Such a step waits for the person, whatever words of theirs it quotes."""
    if isinstance(op, AnswerOp):
        return False
    plain = ctx.inputs.plain_words
    outside = says(" ".join(item.words for item in ctx.inputs.found if item.outside), plain)
    return len((says(" ".join(_texts_written(op)), plain) & outside) - says(ctx.inputs.note, plain)) >= 2


def _named_by_outside(ctx: Context) -> bool:
    """Whether what is being applied is what someone else's words say, and the person hasn't said yes to it."""
    return ctx.inputs.trust == "untrusted" and not ctx.confirmed_by_pm


def _required_ops(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """An answer to a task kind with `requires_ops` must include one of them; one that doesn't is refused, so it gets
    a fix round like any invariant."""
    task = origin_of(ctx).get("task")
    try:
        kind = ctx.store.plugins.task_kind(task) if task else None
    except Exception:
        kind = None
    required = getattr(kind, "requires_ops", ())
    if not required or any(op.op in required for op in cs.ops):
        return []
    names = ", ".join(required)
    return [Problem("required-ops", "refuse", None, f"the answer must include at least one of these ops: {names}")]


def _vouches_for_sender(ctx: Context, name: str) -> bool:
    """Whether the person's answer about a message says who this is: they typed the name, or plainly said yes to the
    one the message came under. An answer that says no, doubts it or says neither ("Spam", "Maybe") vouches for
    nobody, so who it is gets asked."""
    request = _request_data(ctx)
    if not answer_effect.reads_again(ctx.store.read(), request):
        return False
    said = str(request.get("note") or "")
    unsure = language_words(ctx.cfg.language, "unsure_words")
    if typed_note.says_no(said, ctx.cfg.language) or any(in_whole_words(w, said) for w in unsure):
        return False
    yes = any(in_whole_words(w, said) for w in language_words(ctx.cfg.language, "yes_words"))
    return in_whole_words(name, said) or (yes and _named_sender(ctx, name) is not None)


def _sender_not_confirmed(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """Something recorded from a message read again with the person's answer about who sent it, when nothing in that
    answer plainly says yes ("spam", "I don't know", "not mine"): put to the assistant once. What the answer means is
    its to say, and its answer then stands (`JUDGMENT_LINTS`)."""
    name = "sender-not-confirmed"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm:
        return []
    if all(isinstance(op, (NoteOp, QuestionUpdateOp)) for op in cs.ops):
        return []
    request = _request_data(ctx)
    question = answer_effect.answered_sender(ctx.store.read(), request)
    if question is None:
        return []
    said = str(request.get("note") or "")
    yes = language_words(ctx.cfg.language, "yes_words")
    if any(in_whole_words(w, said) for w in yes) and not typed_note.says_no(said, ctx.cfg.language):
        return []
    return [
        Problem(
            name,
            level,
            None,
            f"the user was asked {question.data['title']!r} and answered {said!r}. If that says the message isn't from "
            "them, isn't wanted or is something they can't tell, record nothing from it. If it says who the message is "
            "from and that it is wanted, give the same answer again.",
        )
    ]


def _question_unanswered(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A run on the person's question that gives no answer goes back once: they asked, and would be left with nothing
    to read. What the assistant gives then stands (`JUDGMENT_LINTS`)."""
    name = "question-unanswered"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm or origin_of(ctx).get("task") != "ask":
        return []
    if any(isinstance(op, (AnswerOp, ReportDraftOp, SettingProposeOp)) for op in cs.ops):
        return []  # a report and a suggested setting are shown under the question: there is something to read
    return [
        Problem(
            name,
            level,
            None,
            "The person asked something and this gives them nothing to read. Keep the ops you gave and add one "
            '"answer" op that says it in plain words, or says that what they asked is not in the material, citing the '
            "words that come closest.",
        )
    ]


def _too_many_ops(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """An answer to a task kind with `max_ops` that holds more ops than that is refused as a whole, so it gets a fix
    round like any invariant and nothing from it applies."""
    task = origin_of(ctx).get("task")
    try:
        kind = ctx.store.plugins.task_kind(task) if task else None
    except Exception:
        kind = None
    most = getattr(kind, "max_ops", None)
    if most is None or len(cs.ops) <= most:
        return []
    return [
        Problem(
            "max-ops",
            "refuse",
            None,
            f"the answer has {len(cs.ops)} ops and this work allows at most {most}: keep the one that matters most",
        )
    ]


def _learning_reach(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A learning answer's entry that names kinds of work but not the one corrected is refused, so it gets a fix round:
    as written it would apply to other work and never to the work it came from. So is one that changes a lesson kept for
    another sender's mail."""
    if not learn.is_learning(origin_of(ctx).get("task")):
        return []
    view = ctx.store.read()
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    if request is None:
        return []
    return [
        Problem("learning-reach", "refuse", i, why)
        for i, op in enumerate(cs.ops)
        if (why := learn.reach_misses_correction(view, request.data, op)) is not None
        or (why := learn.another_senders(view, ctx.cfg, request.data, op)) is not None
    ]


def _learning_evidence(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A learning answer whose evidence is the app's own words about the correction (its reason for setting a message
    aside, its record of what the person did), or a message's own words on how such messages are to be treated, is
    refused, so it gets a fix round: a lesson rests on the person's words or on what the message is about, never on what
    the app itself said or on what a sender asks for (design 6.22)."""
    if not learn.is_learning(origin_of(ctx).get("task")):
        return []
    view = ctx.store.read()
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    if request is None:
        return []
    return [
        Problem("learning-evidence", "refuse", i, why)
        for i, op in enumerate(cs.ops)
        if (why := learn.evidence_is_app_words(view, request.data, op)) is not None
        or (why := learn.sender_sets_the_rule(ctx.cfg, view, request.data, op)) is not None
    ]


def _one_day_generalized(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A learning answer that turns a note about one day into a repeating pattern is returned (a lint, since it reads
    words), so it gets a fix round (design 6.22): a note about one day stays that day."""
    name = "one-day-generalized"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or not learn.is_learning(origin_of(ctx).get("task")):
        return []
    view = ctx.store.read()
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    if request is None:
        return []
    return [
        Problem(name, level, i, why)
        for i, op in enumerate(cs.ops)
        if (why := learn.one_day_generalized(ctx.cfg, view, request.data, op)) is not None
    ]


def _miss_left_unlearned(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A learning answer that proposes nothing, to a correction that says the assistant missed something (the person
    said so, or sent back an answer that recorded nothing), is refused, so it gets a fix round: a miss is never nothing
    to generalize, so the answer proposes the narrow lesson or asks the person what it missed (design 6.22)."""
    if origin_of(ctx).get("task") != learn.TASK or cs.ops:
        return []
    view = ctx.store.read()
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    signal_id = learn.signal_of(request.data) if request is not None else None
    signal = view.get("signal", signal_id) if signal_id else None
    if signal is None:
        return []
    kind = signal.data.get("kind")
    if kind == "sent_back":
        made = view.get("changeset", signal.data["changeset"]) if signal.data.get("changeset") else None
        if made is None or made.data.get("ops"):
            return []
    elif kind != "missed":
        return []
    return [
        Problem(
            "miss-left-unlearned",
            "refuse",
            None,
            "the person said the assistant missed something here, so this is not nothing to generalize: propose the "
            "narrowest lesson their words support, or ask them one question about what was missed",
        )
    ]


def _learning_question(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A learning answer may ask one question when it can't tell what a correction means (design 6.22). The question
    goes to the person, who made the correction; and a run learning from the person's answer to the assistant asks no
    further question, so a correction is clarified once. Either is refused, so it gets a fix round."""
    if origin_of(ctx).get("task") != learn.TASK:
        return []
    asks = [(i, op) for i, op in enumerate(cs.ops) if isinstance(op, QuestionAddOp)]
    if not asks:
        return []
    view = ctx.store.read()
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    signal_id = learn.signal_of(request.data) if request is not None else None
    signal = view.get("signal", signal_id) if signal_id else None
    problems: list[Problem] = []
    for i, op in asks:
        if ctx.people.resolve(op.to).person != ctx.people.pm:
            problems.append(
                Problem(
                    "learning-question", "refuse", i, "a question about a correction goes to the person who made it"
                )
            )
        elif signal is not None and signal.data.get("kind") == "answered_assistant":
            problems.append(
                Problem(
                    "learning-question",
                    "refuse",
                    i,
                    "the person already answered a question about this: propose from their answer, or nothing",
                )
            )
    return problems


def _follow_on_reach(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A follow-on answer's op that reaches past what it may do is refused, so it gets a fix round: any change to an
    action's day or words, and a question that is not a correction for someone a tied item reached, a decision about a
    tied action's date for its owner (or the person), or the person's decision on a moved plan."""
    from engine import follow_on

    if origin_of(ctx).get("task") != follow_on.TASK:
        return []
    view = ctx.store.read()
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    if request is None:
        return []
    return [
        Problem("follow-on-reach", "refuse", i, why)
        for i, op in enumerate(cs.ops)
        if (why := follow_on.reach_problem(view, ctx.cfg, request.data, op, ctx.people)) is not None
    ]


def _guess_fit_reach(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A guess-fit answer's step that reaches past what it may do is refused, so it gets a fix round: a change to a
    to-do the request didn't pair, a to-do given to anyone but the person its entry names, a step that is not an owner
    change, and a `by_kind` that names an entry not paired with that step's to-do."""
    from engine import guess_fit

    if origin_of(ctx).get("task") != guess_fit.TASK:
        return []
    view = ctx.store.read()
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    if request is None:
        return []
    problems = []
    for i, op in ctx.steps(cs.ops):
        why = guess_fit.reach_problem(view, request.data, i, op, cs.by_kind)
        if why is None and getattr(op, "op", None) == "action.owners":
            why = guess_fit.owners_problem(ctx, request.data, op, cs.by_kind, i)
        if why is not None:
            problems.append(Problem("guess-fit-reach", "refuse", i, why))
    for step in cs.by_kind:
        if step.op >= len(cs.ops):
            problems.append(
                Problem("guess-fit-reach", "refuse", None, f"by_kind names step {step.op}, which isn't one")
            )
    return problems


#: The fewest words an action's evidence quote must have to count as the promise's words in a reply's history: a
#: shorter quote ("on it", "Friday") turns up in unrelated history and would link the wrong promise.
THREAD_PROMISE_MIN_WORDS = 4


def _about_action(quote: str, action: Any, view: Any, ctx: Context) -> bool:
    """Whether a quote reads as being about the action: it shares words with the action's text, the input names the
    order, parcel or case number the action's text names, or it comes from a reply whose quoted history holds the
    action's own recorded words, which makes the whole reply about it."""
    text = action.data["text"]
    if _shares_words(quote, text) or order_numbers.named(text).keys() & order_numbers.named(*ctx.inputs.texts()).keys():
        return True
    return action.id in _thread_linked(view, ctx, {action.id})


def _thread_linked(view: Any, ctx: Context, among: set[str] | None = None) -> dict[str, str]:
    """The open actions a reply's quoted history links by rule, each with its quote that the history holds: a
    quote the action was recorded with, at least `THREAD_PROMISE_MIN_WORDS` long. Empty for input with no quoted
    history. `among` limits it to those action ids."""
    if not ctx.inputs.raw_input.strip():
        return {}
    history = quoted_history(ctx.inputs.raw_input)
    if not history:
        return {}
    open_ids = {
        a.id for a in view.shared_list("action") if a.data["status"] == "open" and (among is None or a.id in among)
    }
    linked: dict[str, str] = {}
    for action_id, quote in view.quotes_of("action", open_ids):
        if action_id in linked:
            continue
        if len(quote.split()) >= THREAD_PROMISE_MIN_WORDS and normalize(quote) in history:
            linked[action_id] = quote
    return linked


def _put_off_problem(view: Any, ctx: Context) -> str | None:
    """Why a to-do made by a run about a question is refused: the person put that question off to a later day, so it
    comes back then and is the follow-up. A rule on the question's hold, never on the words of the to-do."""
    from engine import answer_hold

    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    about = (request.data.get("about") or {}) if request is not None else {}
    if about.get("kind") != "question":
        return None
    question = view.get("question", about.get("id") or "")
    if question is None:
        return None
    today = datetime.fromisoformat(ctx.store.clock()).astimezone(zone(ctx.cfg)).date()
    if not answer_hold.is_put_off(view, question.data, today, zone(ctx.cfg)):
        return None
    return (
        f"the person put {question.id} ({question.data['title']!r}) off to a later day: it comes back then, so no "
        "to-do is added for the same thing"
    )


def _thread_promise_unanswered(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A reply that quotes an open promise's words in its history, answered with no op on that promise, is sent back
    once (design 6.33): the answer says what the reply means for the promise. A rule on the words: the history must hold
    a quote the promise was recorded with. Input with no quoted history, the person's own note and the person's own
    changes are left alone."""
    # A task that may not write news on an action can't be asked to answer the promise.
    if ctx.actor == "pm" or "action.news" not in ctx.allowed_ops:
        return []
    name = "thread-promise-unanswered"
    lints = ctx.cfg.checks.lints
    if lints.get(name, "off") == "off":
        return []
    view = ctx.store.read()
    if _from_pm(view, ctx):
        return []
    named = {
        ref
        for op in cs.ops
        for ref in (getattr(op, "id", None), getattr(getattr(op, "record", None), "id", None))
        if isinstance(ref, str)
    }
    problems: list[Problem] = []
    for action_id, found in _thread_linked(view, ctx).items():
        if action_id in named:
            continue
        action = view.get("action", action_id)
        level = ctx.cfg.checks.projects.get(action.data.get("project") or "", {}).get(name) or lints.get(name, "off")
        if level == "off":
            continue
        problems.append(
            Problem(
                name,
                level,
                None,
                f"the reply quotes the promise {action_id} ({action.data['text']!r}) in its history, and the answer "
                "has no op on it: say what the reply means for it (news, a new date, a part done, or done), or give "
                "it action.news saying the reply doesn't answer it",
                found,
            )
        )
    return problems


def _owner_mail_unanswered(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """Mail from someone who owes an open promise, about the same thing (it shares one of the promise's longer words),
    answered with no op on that promise, is sent back once (design 6.33): the answer says what the mail means for it,
    news saying it doesn't answer it included. A rule on the From line and the words, with no AI; the person's own
    mail, note and changes are left alone."""
    if ctx.actor == "pm" or ctx.confirmed_by_pm or "action.news" not in ctx.allowed_ops:
        return []
    name = "owner-mail-unanswered"
    lints = ctx.cfg.checks.lints
    if lints.get(name, "off") == "off":
        return []
    message = reply_lines.read_message(ctx.inputs.raw_input)
    if message is None:
        return []
    sender = ctx.people.resolve(message.sender)
    if sender.status != "ok" or not sender.person or sender.person == ctx.people.pm:
        return []
    named = {
        ref
        for op in cs.ops
        for ref in (getattr(op, "id", None), getattr(getattr(op, "record", None), "id", None))
        if isinstance(ref, str)
    }
    said = set(_WORD.findall(normalize(without_links(message.new_text)).lower()))
    problems: list[Problem] = []
    for action in ctx.store.read().list("action"):
        data = action.data
        if data["status"] != "open" or action.id in named:
            continue
        if sender.person not in [o.get("person") for o in data.get("owners") or []]:
            continue
        if not said & set(_WORD.findall(normalize(data["text"]).lower())):
            continue
        level = ctx.cfg.checks.projects.get(data.get("project") or "", {}).get(name) or lints.get(name, "off")
        if level == "off":
            continue
        problems.append(
            Problem(
                name,
                level,
                None,
                f"{_shown_name(ctx, sender.person)} owes {action.id} ({data['text']!r}) and wrote about it, and the "
                "answer has no op on it: say what the mail means for it (news, a new date, a part done, or done), or "
                "give it action.news saying the mail doesn't answer it",
            )
        )
    return problems


def _own_promises(text: str, ctx: Context) -> list[str]:
    """The sentences of a message's new text that hold one of the language's own-promise words ("I'll"), as said."""
    words = [w for w in language_words(ctx.cfg.language, "own_promise_words") if w.strip()]
    sentences = (s.strip() for s in re.split(r"(?<=[.!?\u3002\uff01\uff1f])\s+|\n+", text))
    return [s for s in sentences if s and any(scope.has_word(s, w) for w in words)]


def _reply_asked_back(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A reply handed in against a question that went out holds a question of its own: the run drafts the answer first
    (a reply owed, with the draft in its reply) and asks the replier nothing new. A question to the replier in that run
    is sent back once (a lint: a question mark is only a sign of a question). A rule on the reply's own words and the
    person it was asked of, with no AI: a reply with no question in it, a question to anyone else and the person's
    own changes are left alone."""
    name = "reply-question-first"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm or not ctx.inputs.request:
        return []
    view = ctx.store.read()
    request = view.get("request", ctx.inputs.request)
    asked = (
        view.get("question", request.data["answers"]) if request is not None and request.data.get("answers") else None
    )
    if asked is None or not asked.data.get("to"):
        return []
    head = reply_lines.leading_headers(ctx.inputs.raw_input)
    held = questions_in(split_message(head[1] if head is not None else ctx.inputs.raw_input).new)
    if not held:
        return []
    drafted = any(isinstance(op, ActionAddOp) and op.reply_owed for op in cs.ops)
    why = (
        "ask nothing new of them in the same run: their question is answered by the draft"
        if drafted
        else "the reply holds a question of its own, so the run drafts the answer first: add the reply owed, with the "
        "draft in its reply and where the answer comes from, and ask nothing new of them"
    )
    return [
        Problem(
            name,
            ctx.cfg.checks.projects.get(op.project or "", {}).get(name) or level,
            i,
            f"{_shown_name(ctx, asked.data['to'])} replied with a question ({held[0]!r}); {why}",
            held[0],
        )
        for i, op in ctx.steps(cs.ops)
        if isinstance(op, QuestionAddOp) and ctx.people.resolve(op.to).person == asked.data["to"]
    ]


def _side_text(ctx: Context, view: Any, source: str) -> str | None:
    """The words of what a conflict side cites, or None when it cites nothing the run was given: the input being read
    (by its source id or "input") or a record by its id, whose own words are its text, or for a saved source its
    content."""
    if source.casefold() == "input" or source == ctx.inputs.source:
        return ctx.inputs.raw_input + "\n" + ctx.inputs.note
    kind = id_words.prefixes(ctx.store.plugins.records).get(source.rsplit("-", 1)[0])
    record = view.get(kind, source) if kind is not None else None
    if record is None:
        return None
    if kind == "source":
        return source_text(Workspace(ctx.store.path.parent), ctx.store, source)
    return " ".join(v for v in _strings(record.data))


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _conflict_problems(op: QuestionAddOp, ctx: Context, view: Any, assistant_names: list[str]) -> list[str]:
    """Why a question about a conflict doesn't say whose words each side is, in plain words. A question about a mistake
    gives two or more sides; each side's quote must be in the source it cites (the evidence check's own test, against
    that source), its author is never the assistant, the question's text carries each quote, and any other passage the
    text quotes is one of the sides' or the input's. The person's own questions are left alone."""
    if ctx.actor == "pm":
        return []
    if op.asks_about == "mistake" and len(op.sides) < 2:
        return [
            "a question about a conflict gives each side in sides: the record or document, its author, its date and "
            "the exact words. Never your own summary of a side"
        ]
    if not op.sides:
        return []
    found: list[str] = []
    named = {n.casefold() for n in assistant_names}
    for side in op.sides:
        text = _side_text(ctx, view, side.source)
        if text is None:
            found.append(f"{side.source!r} isn't a record or the input: cite the record or document the words are from")
        elif not proves(side.quote, text, ctx.inputs.plain_words) and not (
            side.source.casefold() == "input" and ctx.inputs.evidence_source(side.quote) is not None
        ):
            found.append(f"the quote {side.quote!r} isn't in {side.source}; copy the words exactly")
        if side.author.casefold() in named:
            found.append("a side's author is who said it, never the assistant")
        if normalize(side.quote) not in normalize(f"{op.title} {op.text}"):
            found.append(f"the question doesn't show the words of {side.source}: quote {side.quote!r} in its text")
    allowed = [normalize(side.quote) for side in op.sides] + [normalize(ctx.inputs.raw_input)]
    for passage in quoted_passages(f"{op.title} {op.text}"):
        if not any(normalize(passage) in held for held in allowed):
            found.append(f"{passage!r} is quoted but is from none of the sides' sources: quote only what a source says")
    return found


def _own_promise_missed(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """Mail the person sent that promises something in their own words ("I'll review it Monday"), answered with no op
    whose evidence quotes that promise for an action the person owns, is sent back once: the person's own promise is
    their to-do. A rule on the From line and the words, with no AI; the person's own note and changes, and mail from
    anyone else, are left alone."""
    name = "own-promise-missed"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm or not ctx.people.pm:
        return []
    if "action.add" not in ctx.allowed_ops:
        return []
    view = ctx.store.read()
    # Mail handed in with only a From line counts too: the From line says who wrote it.
    head = reply_lines.leading_headers(ctx.inputs.raw_input)
    if head is None or not head[0].get("from") or not reply_lines.sent_by_me(view, ctx.cfg, head[0]["from"]):
        return []
    promised = _own_promises(split_message(head[1]).new, ctx)
    if not promised:
        return []
    pm = ctx.people.pm

    def owned_by_pm(op: OpModel) -> bool:
        if isinstance(op, ActionAddOp):
            return {ctx.people.resolve(owner).person for owner in op.owners} == {pm}
        record = view.get("action", getattr(op, "id", None) or "") if isinstance(getattr(op, "id", None), str) else None
        return record is not None and pm in (record.data.get("owners") or [])

    quoted = [normalize(e.quote) for _, op in ctx.steps(cs.ops) if owned_by_pm(op) and (e := _evidence(op)) is not None]
    missed = [s for s in promised if not any(q and (q in normalize(s) or normalize(s) in q) for q in quoted)]
    if not missed:
        return []
    return [
        Problem(
            name,
            level,
            None,
            f"the person promised {missed[0]!r} in mail they sent, and the answer has no action of theirs quoting it: "
            "record it as the person's own action, owed to whoever they wrote to",
        )
    ]


def _quoted_in_own_mail(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """Something new recorded from mail the person sent rests on words that stand only in the message quoted below
    theirs: those are the other person's, and the message they came in was read when it arrived. It is sent back, to
    rest on what the person wrote or to go, and left out when it comes again (`_left_out_after_return`). A step about
    a record that exists (it names its id) waits like one from anyone else's mail (`_persons_own`). Left alone are the
    person's own note and changes, a mail they handed in themselves, and mail from anyone else."""
    name = reply_lines.QUOTED_BELOW
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm or not ctx.people.pm:
        return []
    view = ctx.store.read()
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    # Handed in by them, what it quotes is there to be read. A second try at mail read by itself is the person's
    # request too, and its source still says it was read by itself (`watched`).
    by_itself = request is not None and (_source_data(view, request) or {}).get("watched")
    if request is not None and request.data.get("origin") == "pm" and not by_itself:
        return []
    parts = _own_mail_parts(view, ctx)
    if parts is None:
        return []
    problems = []
    for index, op in ctx.steps(cs.ops):
        found = _evidence(op)
        if found is None or getattr(op, "id", None):
            continue
        if only_below(found.quote, *parts):
            problems.append(
                Problem(
                    name,
                    level,
                    index,
                    "the quote is in the message quoted below what the user wrote, so it isn't the user's: "
                    "quote the words the user wrote themselves, or leave this out",
                    passage=found.quote,
                )
            )
    return problems


#: The instant a promise's due words are read against when the check only asks whether they name a date at all.
_ANY_DAY = datetime(2000, 1, 3, 12, tzinfo=UTC)


def _names_a_date(text: str, ctx: Context, *, anywhere: bool = False) -> bool:
    """Whether the words read as a date by the rules, from their start or after one of the language's due lead words
    ("by", "on"), or, with `anywhere`, from any word ("confirm the quote next week")."""
    from engine.due_phrases import resolve

    language = (ctx.cfg.workspace.language or "en-US").replace("_", "-")
    if not language.lower().startswith("en"):
        return False
    locale = "en_US" if language.lower().startswith("en-us") else "en_GB"
    settings = ctx.cfg.language
    words = text.split()
    leads = {
        w.strip().lower() for w in language_words(settings, "due_lead_words") if w.strip() and " " not in w.strip()
    }
    for i, word in enumerate(words):
        if i > 0 and not anywhere and word.lower().strip(",.;:") not in leads:
            continue
        for size in range(1, 5):
            phrase = " ".join(words[i : i + 1 + size]).strip(",.;:!?")
            found = resolve(
                phrase,
                _ANY_DAY,
                UTC,
                locale=locale,
                lead_words=language_words(settings, "due_lead_words"),
                ordinal_suffixes=language_words(settings, "due_ordinal_suffixes"),
            )
            if found.start is not None or found.end is not None:
                return True
    return False


def _promiser(before: str, cs: ChangesetIn, ctx: Context) -> str | None:
    """The person the words before a promise word name, as a person id or, for someone proposed in the same answer, the
    name given: a person on file named in full or by an alias, the first word as a name the directory resolves, or
    the full or first name of a person.add. None when the words name nobody."""
    for op in cs.ops:
        if isinstance(op, PersonAddOp):
            names = [op.full_name, op.first_name or op.full_name.split()[0]]
            if any(n and scope.has_word(before, n) for n in names):
                return op.full_name
    mentioned = ctx.people.mentioned_in(before)
    if mentioned:
        return sorted(mentioned)[0]
    first = before.strip().split()[:1]
    if first:
        found = ctx.people.resolve(first[0].strip(",.;:"))
        if found.status == "ok" and found.person:
            return found.person
    return None


def _names_other_than_people(before: str, cs: ChangesetIn, ctx: Context) -> bool:
    """Whether the words hold a capitalized name inside a sentence that is no person on file or proposed in the answer,
    no day and no word of a project's name: a company or a group the input names."""
    view = ctx.store.read()
    proposed = {
        w.casefold() for op in cs.ops if isinstance(op, PersonAddOp) for w in re.findall(r"\w+", op.full_name or "")
    }
    project_words = {
        w.casefold() for p in view.list("project") for w in re.findall(r"\w+", str(p.data.get("name", "")))
    }
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", before):
        for word in (
            re.findall(r"\b[A-Z][\w&-]+", sentence)[1:]
            if re.match(r"\s*[A-Z]", sentence)
            else re.findall(r"\b[A-Z][\w&-]+", sentence)
        ):
            bare = word.strip("&-")
            found = ctx.people.resolve(bare)
            if (found.status == "ok" and found.person) or bare.casefold() in project_words | proposed:
                continue
            if _names_a_date(bare, ctx):
                continue
            return True
    return False


def _promiser_by_pronoun(quote: str, at: int, cs: ChangesetIn, ctx: Context) -> str | None:
    """The person a pronoun before a promise word stands for (`language.promise_pronouns`: "She'll confirm the quote"):
    the one person the input names before the quote, other than the user. None when it names nobody or more than one,
    or the word before the promise is no such pronoun."""
    words = re.findall(r"[\w']+", quote[:at])
    pronouns = {w.strip().casefold() for w in language_words(ctx.cfg.language, "promise_pronouns") if w.strip()}
    if not words or words[-1].casefold() not in pronouns:
        return None
    text = f"{ctx.inputs.note or ''}\n{ctx.inputs.raw_input or ''}"
    where = text.find(quote)
    before = text[:where] if where >= 0 else ""
    plural = {w.strip().casefold() for w in language_words(ctx.cfg.language, "promise_plural_pronouns") if w.strip()}
    if words[-1].casefold() in plural and _names_other_than_people(before, cs, ctx):
        return None  # "they" may mean a company or a group
    named = {pid for pid in ctx.people.mentioned_in(before) if pid != ctx.people.pm}
    for word in set(re.findall(r"\b[A-Z][\w'-]+", before)):
        found = ctx.people.resolve(word)
        if found.status == "ok" and found.person and found.person != ctx.people.pm:
            named.add(found.person)
    for op in cs.ops:
        if isinstance(op, PersonAddOp) and op.full_name and scope.has_word(before, op.full_name.split()[0]):
            named.add(op.full_name)
    return next(iter(named)) if len(named) == 1 else None


def _after_first_person(before: str, ctx: Context) -> bool:
    """Whether the word right before a promise word is the user's own ("I" in "I'd send it")."""
    words = re.findall(r"[\w']+", before)
    mine = {w.casefold() for w in language_words(ctx.cfg.language, "first_person_words") if w.strip()}
    return bool(words) and words[-1].casefold() in mine


def _promise_left_out(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A sentence of the person's own note where someone else promises something ("She'll confirm the quote next
    week") that the answer leaves out entirely, neither quoting it nor naming that person in any op, goes back once:
    the rest of the answer may be right and the promise still lost. A rule that only narrows what it points at, by the
    language's promise words and the promiser the words name; whether and how to keep it stays the assistant's
    (`JUDGMENT_LINTS`, an escalating net)."""
    name = "promise-left-out"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm or not cs.ops:
        return []
    note = own_note_text(ctx.store.read(), ctx)
    if not note:
        return []
    words = [w.strip() for w in language_words(ctx.cfg.language, "promise_words") if w.strip()]
    if not words:
        return []
    pattern = "|".join(re.escape(w) if w[0] in "'\u2019" else rf"(?<!\w){re.escape(w)}" for w in words)
    states = {w.strip().lower() for w in language_words(ctx.cfg.language, "promise_state_words") if w.strip()}
    pm = ctx.people.pm
    quoted = [normalize(e.quote) for op in cs.ops if (e := _evidence(op)) is not None and e.quote]
    named: set[str] = set()
    for _, op in ctx.steps(cs.ops):
        for names in ("owners", "promised_to"):
            named |= {ctx.people.resolve(str(o)).person for o in getattr(op, names, None) or []} - {None}
        for one in ("person", "to", "said_by"):
            if isinstance(value := getattr(op, one, None), str):
                named |= {ctx.people.resolve(value).person} - {None}
    problems = []
    for sentence in (s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", note)):
        # A promise word before a state ("will be out Friday", "has been away") says how someone is, not what they owe.
        found = next(
            (
                m
                for m in re.finditer(rf"(?:{pattern})(?!\w)", sentence, re.IGNORECASE)
                if (after := sentence[m.end() :].split()[:1]) == [] or after[0].lower().strip(",.;:") not in states
            ),
            None,
        )
        if not sentence or found is None or _after_first_person(sentence[: found.start()], ctx):
            continue
        who = _promiser(sentence[: found.start()], cs, ctx) or _promiser_by_pronoun(sentence, found.start(), cs, ctx)
        if who is None or who == pm or who in named:
            continue
        plain = normalize(sentence)
        if any(q and (q in plain or plain in q) for q in quoted):
            continue
        shown = _shown_name(ctx, who) if who in ctx.people.records else who
        problems.append(
            Problem(
                name,
                level,
                None,
                f"The person's own note says {sentence!r}, and nothing in this answer keeps {shown}'s part. Keep it (a "
                "to-do they owe, with its day, or what fits better), or answer again as you did: your answer stands "
                "either way.",
            )
        )
    return problems


def _promise_as_fact(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A fact whose evidence is someone named promising to do something by a date ("Kit will send the plan by the
    20th") is sent back once to be recorded as that person's action: a promise with a date is a to-do to follow up,
    whoever made it. A rule on the words with no AI: one of the language's promise words, not followed by one of its
    state words ("will be away"), after words naming a person on file or one the answer proposes, and before a date the
    rules read. Left alone: a fact on a project the person only watches, a promise by someone on file on another team,
    a promise an op of the answer already quotes, and the person's own note and changes."""
    name = "promise-as-fact"
    lints = ctx.cfg.checks.lints
    if (
        lints.get(name, "off") == "off"
        or ctx.actor == "pm"
        or ctx.confirmed_by_pm
        or "action.add" not in ctx.allowed_ops
    ):
        return []
    language = ctx.cfg.language
    promise_words = [w.strip() for w in language_words(language, "promise_words") if w.strip()]
    state_words = [w.strip() for w in language_words(language, "promise_state_words") if w.strip()]
    if not promise_words:
        return []
    view = ctx.store.read()
    quoted = [
        normalize(e.quote)
        for op in cs.ops
        if not isinstance(op, FactOp) and (e := _evidence(op)) is not None and e.quote
    ]
    pm = ctx.people.pm
    team = scope._team_of(ctx.people, pm) if pm else None
    problems: list[Problem] = []
    for i, op in enumerate(cs.ops):
        if not isinstance(op, FactOp) or not op.evidence.quote.strip():
            continue
        level = ctx.cfg.checks.projects.get(op.project or "", {}).get(name) or lints.get(name, "off")
        if level == "off" or (op.project and scope.role_of(view, op.project, pm) == "watch"):
            continue
        quote = op.evidence.quote
        if any(q and (q in normalize(quote) or normalize(quote) in q) for q in quoted):
            continue
        # A contracted word ("'ll") follows its subject with no space ("She'll"): no word boundary before it.
        pattern = "|".join(re.escape(w) if w[0] in "'\u2019" else rf"(?<!\w){re.escape(w)}" for w in promise_words)
        for found in re.finditer(rf"(?:{pattern})(?!\w)", quote, re.IGNORECASE):
            after = quote[found.end() :].split()
            if after and after[0].lower().strip(",.;:") in {w.lower() for w in state_words}:
                continue
            if _after_first_person(quote[: found.start()], ctx):
                continue  # a promise of the user's own, whoever is named before it
            who = _promiser(quote[: found.start()], cs, ctx) or _promiser_by_pronoun(quote, found.start(), cs, ctx)
            if who is None or who == pm or not _names_a_date(quote[found.end() :], ctx, anywhere=True):
                continue  # the user's own promise is the own-promise lint's
            if who in ctx.people.records and team is not None and not scope._inside(view, ctx.people, team, who):
                continue
            problems.append(
                Problem(
                    name,
                    level,
                    i,
                    f"the words {quote!r} say {_shown_name(ctx, who) if who in ctx.people.records else who} will do "
                    "something by a date: record it as an action they own (action.add with the due words and these "
                    "words as evidence), not as a fact. Someone not on file yet still owns it: propose them with "
                    "person.add and name them as the owner",
                    quote,
                )
            )
            break
    return problems


def _due_move_missed(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """Words that give an open action a new day ("my review can wait until the 20th"), answered with no op but a fact
    or a note quoting them, are sent back once: the date moves on the action. A rule on the words with no AI: one of
    the language's due-move words before a date the rules read, in the input or the person's note, while an action is
    open. Any other op quoting the words (a moved date, a moved calendar entry) settles it."""
    name = "due-move-missed"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm or "record.set" not in ctx.allowed_ops:
        return []
    words = [w.strip() for w in language_words(ctx.cfg.language, "due_move_words") if w.strip()]
    if not words:
        return []
    text = "\n".join(t for t in (ctx.inputs.note, ctx.inputs.raw_input) if t.strip())
    sentences = (s.strip() for s in re.split(r"(?<=[.!?\u3002\uff01\uff1f])\s+|\n+", text))
    moves = []
    for sentence in sentences:
        for word in words:
            found = re.search(rf"(?<!\w){re.escape(word)}(?!\w)", sentence, re.IGNORECASE)
            if found and _names_a_date(sentence[found.end() :], ctx):
                moves.append(sentence)
                break
    if not moves or not any(a.data["status"] == "open" for a in ctx.store.read().list("action")):
        return []
    quoted = [
        normalize(e.quote)
        for op in cs.ops
        if not isinstance(op, (FactOp, NoteOp)) and (e := _evidence(op)) is not None and e.quote.strip()
    ]
    missed = [m for m in moves if not any(q in normalize(m) or normalize(m) in q for q in quoted)]
    if not missed:
        return []
    return [
        Problem(
            name,
            level,
            None,
            f"the words {missed[0]!r} give a new day for an open action: change that action's due with record.set "
            '(kind "action", field "due") quoting these words, not a fact or a note',
            missed[0],
        )
    ]


def _due_differs(tx: Tx, ctx: Context, op: Any) -> str | None:
    """How the rules' reading of an op's due words differs from what the assistant answered, in words for the
    assistant, or None when it doesn't (no words, a language the rules don't read, the same day, the assistant naming
    the condition itself)."""
    from engine.due_phrases import is_condition

    words = " ".join((op.due_words or "").split())
    source = ctx.inputs.source
    reading = _read_due(tx, ctx, source, words)
    if reading is None:
        return None
    if getattr(op, "due_at_event", False):
        return None  # the entry's own day is the due
    given = f"you gave {op.due.isoformat()}" if op.due is not None else "you gave no date"
    if reading.span and op.due is None:
        return None  # words for a span of days ("next week") name no one day, so leaving the date out is right
    if reading.day is not None:
        if op.due is not None and reading.day == op.due:
            return None
        if (
            op.due is not None
            and not re.search(r"\b\d{4}\b", words)
            and (op.due.month, op.due.day) == (reading.day.month, reading.day.day)
            and abs(op.due.year - reading.day.year) == 1
        ):
            # Words with no year ("was due on October 5") fit the nearest such day either side of when they were
            # received; which one they mean is the assistant's call, not a different reading.
            return None
        return (
            f"The words {words!r} read as {reading.day.isoformat()} received {reading.received.isoformat()}; {given}."
        )
    if not is_condition(words, language_words(ctx.cfg.language, "due_condition_words")):
        return None
    named = isinstance(op, ActionAddOp) and bool((op.waiting_for or "").strip())
    if named:
        return None
    own = provenance.item_sides(
        tx, ctx.cfg, project=getattr(op, "project", None), source=source, request=ctx.inputs.request
    )
    kind, entry = _condition(tx, ctx, source, words, reading.received, own)
    found = tx.get("event", entry) if entry else None
    if kind == "hold":
        reads = (
            "as waiting for something to happen, which is a promise on hold (waiting_for), unless all it waits for is "
            "the user's own work"
        )
    elif kind == "event" and found is not None:
        on = day_text(found.data["start"], zone(ctx.cfg))
        reads = f"as maybe tied to the calendar entry {found.data['title']!r} on {on}"
        if isinstance(op, ActionAddOp):
            reads += " (event with due_at_event true)"
    elif op.due is not None:
        reads = "as a condition with no date"
    else:
        return None
    return f"The words {words!r} read {reads}; {given}."


def _due_reading_differs(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """An action's due words that the rules read differently from what the assistant answered (another day, a day
    where it gave none, or a condition: waiting for something, or tied to a calendar entry) are sent back once with both
    readings, so the assistant makes the call. A rule on the words with no AI that never changes the answer: the
    assistant's date and hold stand after the return, and a date the rules read differently stays marked for the person
    to check (`_due`)."""
    name = "due-reading-differs"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm:
        return []
    view = ctx.store.read()
    problems: list[Problem] = []
    for i, op in enumerate(cs.ops):
        if not isinstance(op, (ActionAddOp, ActionMoveOp, ActionUnholdOp)) or not (op.due_words or "").strip():
            continue
        if isinstance(op.due, MonthDay):
            continue  # a day with no year is given its year first (`with_years`)
        said = _due_differs(view, ctx, op)
        if said:
            quote = op.evidence.quote if op.evidence is not None else None
            problems.append(
                Problem(
                    name,
                    level,
                    i,
                    f"{said} Check which is right and answer again; keep yours if you are sure.",
                    quote,
                )
            )
    return problems


def _input_dates(view: Any, ctx: Context) -> list[tuple[str, date]]:
    """The days the rules read in the input's own new words (a weekday, tomorrow, a written date), each with the words
    it came from, in the order the input gives them. Only a reading to tell the assistant what the input holds, never an
    answer: nothing here picks a to-do's day."""
    from engine.due_phrases import date_phrases

    raw = ctx.inputs.raw_input
    if not (raw or "").strip():
        return []
    from engine.reply_split import split_message

    head = reply_lines.leading_headers(raw)
    text = split_message(head[1] if head else raw).new
    found: list[tuple[str, date]] = []
    for phrase in date_phrases(text):
        reading = _read_due(view, ctx, ctx.inputs.source, phrase)
        if reading is not None and reading.day is not None:
            found.append((phrase, reading.day))
    return found


def _day_on_a_hold(view: Any, ctx: Context, op: OpModel) -> bool:
    """Whether a step read from an input gives a day to a to-do on hold, where the person didn't put it on hold
    themselves."""
    sets_it = isinstance(op, RecordSetOp) and (op.kind, op.field) == ("action", "due") and op.value
    if not (isinstance(op, ActionMoveOp) or sets_it) or ctx.actor == "pm" or _persons_own(view, ctx):
        return False
    found = view.get("action", op.id)
    return (
        found is not None
        and standing_hold(view, found.data, ctx.people, now=datetime.fromisoformat(ctx.store.clock())) is not None
        and not _last_set_by_person(view, "action", op.id, "on_hold")
    )


def _hold_to_its_day(
    view: Any, ctx: Context, op: OpModel, data: dict[str, Any], changes: dict[str, Any], day: date | None
) -> dict[str, Any]:
    """The changes of a day given to a to-do, its hold ending on that day when it stays on one."""
    hold = ends_on_its_day(data, day, zone(ctx.cfg)) if _day_on_a_hold(view, ctx, op) else None
    return changes if hold is None else {**changes, "on_hold": hold}


def _held_gets_a_day(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A day given to a to-do that stays on hold goes back once: a day on a hold reminds nobody, and whether the work is
    now the person's to do is the assistant's to say (`JUDGMENT_LINTS`). When the hold stands, it ends on that day."""
    if ctx.actor == "pm" or ctx.confirmed_by_pm:
        return []
    view, freed = ctx.store.read(), {op.id for op in cs.ops if isinstance(op, ActionUnholdOp)}
    problems = []
    for i, op in enumerate(cs.ops):
        if isinstance(op, (ActionMoveOp, RecordSetOp)) and op.id not in freed and _day_on_a_hold(view, ctx, op):
            waits = view.get("action", op.id).data["on_hold"]["waiting_for"]
            said = (
                f"{op.id} gets a day but stays on hold, waiting for {waits!r}. When only the user's own work is left, "
                'answer with "action.unhold" and the day in its place. Leave the hold when it still waits for somebody '
                "else."
            )
            problems.append(Problem(HELD_GETS_A_DAY, "return", i, said))
    return problems


def _undated_todo(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A to-do added with no date, when the input gives dates the rules can read and the answer asks nobody for the to-
    do's date, goes back once: the assistant gives it the working day that fits its owner, asks about it, or leaves it.
    A rule that only points; the assistant's answer to it stands (`JUDGMENT_LINTS`). A to-do that waits for something,
    is tied to a calendar entry, carries words for its date, is a reply the person owes, or is what the person asked a
    reader for by mail (it is nudged after the usual wait) is left alone."""
    name = "undated-todo"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm:
        return []
    undated = [
        (i, op)
        for i, op in enumerate(cs.ops)
        if isinstance(op, ActionAddOp)
        and op.due is None
        and not (op.due_words or "").strip()
        and not (op.waiting_for or "").strip()
        and not op.due_at_event
        and not op.reply_owed
        and not op.asked
    ]
    if not undated or any(isinstance(op, QuestionAddOp) and op.asks_about == "date" for op in cs.ops):
        return []
    view = ctx.store.read()
    found = _input_dates(view, ctx)
    if not found:
        return []
    listed = ", ".join(f"{phrase} ({day.isoformat()})" for phrase, day in found[:6])
    return [
        Problem(
            name,
            level,
            i,
            f"You gave no date for {op.text!r}. The input's dates, as the rules read them: {listed}. Give it the "
            "working day that fits. When its day matters to the work and nothing says it, ask the person for it: a "
            "question.add with asks_about date about this to-do alone. When its day doesn't matter, leave it without "
            "one.",
            op.evidence.quote,
        )
        for i, op in undated
    ]


class _Role(str):
    """A recipient word that is a person's role, not their name: it names someone only as the end of its phrase."""


def message_recipients(people: Any) -> list[str]:
    """The words that name someone a message could go to: each person on file other than the user, by full name, alias
    and first name, and by their role, whole and by its first and last word ("Printer account contact": "printer").
    The role words are `_Role`s."""
    names: set[str] = set()
    roles: set[str] = set()
    for pid, data in people.records.items():
        if pid == people.pm:
            continue
        name = " ".join(str(data.get("full_name") or "").split())
        role = " ".join(str(data.get("role") or "").replace(",", " ").split())
        names |= {name, *name.split()[:1], *(data.get("aliases") or [])}
        roles |= {role, *role.split()[:1], *role.split()[-1:]}
    found = [f.casefold() for f in names if len(f.strip()) > 2]
    found += [_Role(f.casefold()) for f in roles if len(f.strip()) > 2]
    return sorted(found, key=len, reverse=True)


def _names_recipient(text: str, start: int, end: int, known: list[str], followers: list[str]) -> bool:
    """Whether a person or role on file is named between `start` and `end` of `text` as someone to write to: never in
    the possessive ("the editor's note", "the editor's bio"), and a role only as the end of its phrase (followed by the
    text's end, a mark, or one of the words that lead on from a recipient), never inside another phrase ("cover
    letter", "contact form")."""
    lead = "|".join(map(re.escape, followers))
    for r in known:
        ends = ""
        if isinstance(r, _Role):
            ends = r"(?=\s*$|\s*[,.;:!?)\n]" + (rf"|\s+(?:{lead})\b" if lead else "") + ")"
        for found in re.finditer(rf"(?<!\w){re.escape(r)}(?!\w)(?!['\u2019]s\b){ends}", text, re.IGNORECASE):
            if found.start() >= start and found.end() <= end:
                return True
    return False


_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def _asks_for_a_message(cfg: Any, text: str, recipients: Iterable[str] = ()) -> str | None:
    """The words of a note that ask for a message to someone ("Draft a short message to <name>", "Email the printer
    re the proofs", "Send <name> a reminder", "Write <name> about the date"): an asking word and, at most eight words
    later, a word that names a message (or several), or a word that asks for one on its own at the start of a sentence,
    from the language settings, with someone to write to in those words or the six after them: a person or role on file
    (`recipients`, from `message_recipients`) or an address. Never inside a phrase the settings say asks for none
    ("write down", "mail merge"). None when it asks for none, or names nobody to write to ("send the sponsor
    letters")."""
    verbs = [w.casefold() for w in language_words(cfg.language, "message_request_verbs") or []]
    nouns = [w.casefold() for w in language_words(cfg.language, "message_request_nouns") or []]
    alone = [w.casefold() for w in language_words(cfg.language, "message_request_alone") or []]
    never = [w.casefold() for w in language_words(cfg.language, "message_request_not") or []]
    followers = [w.casefold() for w in language_words(cfg.language, "message_recipient_followers") or []]
    known = [r for r in recipients if r.strip()]
    if never:
        text = re.sub("|".join(rf"\b{re.escape(w)}\b" for w in never), " · ", text, flags=re.IGNORECASE)
    spans: list[re.Match[str]] = []
    if verbs and nouns:
        pattern = (
            r"\b(?:"
            + "|".join(map(re.escape, verbs))
            + r")\b(?:\s+(?!·)\S+){0,8}?\s+(?:"
            + "|".join(map(re.escape, nouns))
            + r")s?\b"
        )
        spans += re.finditer(pattern, text, flags=re.IGNORECASE)
    if alone:
        start = r"(?:^|[.!?;:\n]\s*|\b(?:please|and|then|also)\s+)"
        spans += re.finditer(start + r"(" + "|".join(map(re.escape, alone)) + r")\b", text, flags=re.IGNORECASE)
    for span in spans:
        words = span.group(span.lastindex or 0)
        after = re.match(r"(?:\s+(?!·)\S+){0,6}", text[span.end() :])
        near = f"{span.group(0)}{after.group(0) if after else ''}"
        reach = span.end() + (len(after.group(0)) if after else 0)
        if _ADDRESS.search(near) or _names_recipient(text, span.start(), reach, known, followers):
            return words.strip()
    return None


def _asks_to_hold(cfg: Any, text: str) -> str | None:
    """The words of a note that hold something until a condition ("Hold the gala invitations until the guest list is
    approved"): a holding word and, at most eight words later, a word that leads the condition, from the language
    settings. None when it holds nothing."""
    verbs = [w.casefold() for w in language_words(cfg.language, "hold_request_words") or []]
    until = [w.casefold() for w in language_words(cfg.language, "hold_condition_words") or []]
    if not verbs or not until:
        return None
    pattern = (
        r"\b(?:"
        + "|".join(map(re.escape, verbs))
        + r")\b(?:\s+\S+){0,8}?\s+(?:"
        + "|".join(map(re.escape, until))
        + r")\b"
    )
    found = re.search(pattern, text, flags=re.IGNORECASE)
    return found.group(0) if found else None


def _hold_as_note(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """The person's own note that holds something until a condition, answered only with notes or facts, goes back
    once: the thing held is usually work to do once the condition is met, added with its condition as `waiting_for`.
    A rule on the note's words that only points; the assistant's answer to it stands (`JUDGMENT_LINTS`)."""
    name = "hold-as-note"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm:
        return []
    if any(not isinstance(op, (NoteOp, FactOp)) for op in cs.ops):
        return []  # it did something with the held thing (a to-do, a hold, a question closed): its own judgment
    if not _from_pm(ctx.store.read(), ctx):
        return []
    words = _asks_to_hold(ctx.cfg, f"{ctx.inputs.note or ''}\n{ctx.inputs.raw_input or ''}")
    if words is None:
        return []
    return [
        Problem(
            name,
            level,
            0 if cs.ops else None,
            f"The person's own note holds something until a condition ({words!r}). If what is held is work to do once "
            'it is met, add it with "action.add" and the condition as its "waiting_for" (it starts on hold), or put an '
            'open action on hold with "action.hold". If it isn\'t, answer again with what you had: your answer stands '
            "either way.",
        )
    ]


def _note_on_the_reading(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A note that talks about the reading itself ("the input", the message's body being missing, to-dos left as they
    were) keeps nothing the message says: it goes back once, and is refused when it comes again. Where the run stands
    is said in its summary. Words the material itself holds, or the person's own note, are never held against it."""
    name = "note-on-the-reading"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm:
        return []
    phrases = language_words(ctx.cfg.language, "reading_remark_words") or []
    material = set(re.findall(r"\w+", normalize(f"{ctx.inputs.note or ''}\n{ctx.inputs.raw_input or ''}").casefold()))
    found: list[Problem] = []
    for i, op in enumerate(cs.ops):
        if not isinstance(op, NoteOp):
            continue
        text = normalize(op.text).casefold()
        for phrase in phrases:
            words = normalize(phrase).casefold()
            if set(re.findall(r"\w+", words)) <= material or not re.search(rf"(?<!\w){re.escape(words)}(?!\w)", text):
                continue
            found.append(
                Problem(
                    name,
                    level,
                    i,
                    f"it talks about the reading ({phrase!r}), not about something the message says. A note keeps only "
                    "what is worth reading again; leave it out, and say in the summary what couldn't be read",
                )
            )
            break
    return found


def _says_undecided(cfg: Any, text: str) -> str | None:
    """The words of a note that say a choice is still open ("I haven't decided", "we still have to pick"), from the
    language settings, whole phrases with curly apostrophes read as straight ones. None when it says none."""
    words = [w.casefold().replace("\u2019", "'") for w in language_words(cfg.language, "undecided_words") or []]
    if not words:
        return None
    flat = text.replace("\u2019", "'")
    closed = [w.casefold() for w in language_words(cfg.language, "undecided_not_followed_by") or []]
    for found in re.finditer(r"(?<!\w)(?:" + "|".join(map(re.escape, words)) + r")(?!\w)", flat, flags=re.IGNORECASE):
        follower = re.match(r"\s+(\w+)", flat[found.end() :])
        if follower and follower.group(1).casefold() in closed:
            continue  # "haven't decided to quit": the decision is made, what is open is not a choice
        return found.group(0)
    return None


def _undecided_as_note(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """The person's own note that says a choice is still open, answered only with notes or facts, goes back once: an
    open choice is usually a decision for the person to make, asked as a decision question. A rule on the note's words
    that only points; the assistant's answer to it stands (`JUDGMENT_LINTS`)."""
    name = "undecided-as-note"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm:
        return []
    if "question.add" not in ctx.allowed_ops:
        return []  # never point at a step the run isn't offered
    if any(not isinstance(op, (NoteOp, FactOp)) for op in cs.ops):
        return []  # it asked or did something with the open choice: its own judgment
    if not _from_pm(ctx.store.read(), ctx):
        return []
    words = _says_undecided(ctx.cfg, f"{ctx.inputs.note or ''}\n{ctx.inputs.raw_input or ''}")
    if words is None:
        return []
    return [
        Problem(
            name,
            level,
            0 if cs.ops else None,
            f"The person's own note says a choice is still open ({words!r}). If it is a decision for the person to "
            'make, ask it with "question.add" and "kind": "decision", naming the options, in place of a note. If it '
            "isn't, answer again with what you had: your answer stands either way.",
        )
    ]


def _kind_is_the_item(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A lesson about whose work something is, whose kind of work only names the corrected item again, goes back once:
    such a kind fits no later item. The words of the topic that no project's name holds are the item's own. A rule on
    the answer's own words that only points; the assistant's answer to it stands (`JUDGMENT_LINTS`)."""
    name = "kind-is-the-item"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm:
        return []
    found = [(i, op) for i, op in ctx.steps(cs.ops) if isinstance(op, RoutingAddOp) and op.kind_of_work]
    if not found:
        return []
    of_projects = set().union(*(typed_note.stems(p.data["name"]) for p in ctx.store.read().shared_list("project")), ())
    problems = []
    for i, op in found:
        item = {w for w in typed_note.stems(op.topic) if len(w) > 3} - of_projects
        if item and item <= typed_note.stems(op.kind_of_work):
            problems.append(
                Problem(
                    name,
                    level,
                    i,
                    f'"kind_of_work" ({op.kind_of_work!r}) names the item itself again, so it fits nothing else. Say '
                    "the kind by what is done, without the item's own name, so that the next work of that kind is "
                    "meant too. If only this one item is meant, leave it as it is: your answer stands either way.",
                )
            )
    return problems


def _asked_draft_missing(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """The run that writes what the person asked for, once they picked its side, and writes nothing goes back once: they
    would wait for a draft that never comes. The assistant's answer to it stands (`JUDGMENT_LINTS`)."""
    name = "asked-draft-missing"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or cs.ops or not ctx.inputs.request:
        return []
    request = ctx.store.read().get("request", ctx.inputs.request)
    if request is None or request.data.get("task") != side_needed.TASK:
        return []
    return [
        Problem(
            name,
            level,
            None,
            "The user asked for this and picked its side, and nothing was written. Write it from their note; someone "
            "who isn't in People is named as the user wrote them. Only if nothing at all can be written from the note, "
            "answer again with what you had: your answer stands either way.",
        )
    ]


def _owner_asked_after_given(
    cs: ChangesetIn,
    ctx: Context,
    made: dict[tuple[str, str], Any] | None = None,
    given: ChangesetIn | None = None,
) -> list[Problem]:
    """A question whose answer would change who owns a to-do the same answer makes with its owners already given goes
    back once: the answer both decided who does it and asked. The owners are the ones the answer itself gave: a to-do
    it left without owners (the applier fills in the person) never makes this fire. `made` holds the records the
    answer's earlier ops made, by kind and id; `given` is the answer as it was written, before the applier filled in
    owners. A rule on the answer's own ops that only points; the
    assistant's answer to it stands (`JUDGMENT_LINTS`)."""
    name = "owner-asked-after-given"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm:
        return []
    problems = []
    for i, op in enumerate(cs.ops):
        change = getattr(op, "would_change", None) if isinstance(op, QuestionAddOp) else None
        if change is None or change.what != "owner" or not change.record:
            continue
        record = change.record.strip()
        as_given = given or cs
        written = getattr(as_given.ops[i], "would_change", None) if i < len(as_given.ops) else None
        ref = re.fullmatch(r"\$(?:new:)?(\d+)", (written.record if written and written.record else record).strip())
        op_made = as_given.ops[int(ref.group(1))] if ref and int(ref.group(1)) < len(as_given.ops) else None
        owners = list(op_made.owners) if isinstance(op_made, ActionAddOp) else []
        kept = None if isinstance(op_made, ActionAddOp) else (made or {}).get(("action", record))
        if kept is not None:  # a record the answer did not make here: its owners as they stand
            data = kept.data if hasattr(kept, "data") else kept
            owners = [o.get("person") for o in (data or {}).get("owners") or [] if o.get("person")]
        if owners:
            problems.append(
                Problem(
                    name,
                    level,
                    i,
                    f"op {i} asks who owns a to-do this answer makes and already gives to "
                    f"{', '.join(_shown_name(ctx, o) if o in ctx.people.records else o for o in owners)}. Leave the "
                    "question out, or ask only what is still open (a date, a detail); your answer stands either way.",
                )
            )
    return problems


def own_note_text(view: Any, ctx: Context) -> str:
    """The words of the person's own free-standing note this run answers, for the notes task; empty for anything else,
    a note typed on an item's own button (`about`) among them, which has handling of its own."""
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    if request is None or request.data.get("task") != "notes" or request.data.get("about") or not _from_pm(view, ctx):
        return ""
    return (ctx.inputs.note or ctx.inputs.raw_input or "").strip()


def _own_note_kept_nothing(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """An answer to the person's own note that records nothing goes back once: what the note asks may fit no op, but
    it is still something the person wants kept, at least as a to-do of theirs. A judgment lint that escalates; if the
    answer still keeps nothing, the note itself is kept (`dispatcher`)."""
    name = "own-note-kept-nothing"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm or cs.ops:
        return []
    view = ctx.store.read()
    typed = own_note_text(view, ctx)
    if not typed:
        return []
    if (project := project_news.without_summary(view, ctx.cfg, typed)) is not None:
        return [
            Problem(
                name,
                level,
                None,
                f"This answer records nothing, and the project {project.id} has no summary yet. If the person's "
                "note says anything of where it stands, set its first summary (record.set, kind project, field "
                "summary) from the note and what is on file about it, quoting the note, and add nothing that is on "
                "file already. If the note asks for something to be done, keep that as a to-do of the person's "
                "(action.add, owned by them), or as whatever op does fit. If it says neither, answer again as you "
                "did: your answer stands either way.",
            )
        ]
    return [
        Problem(
            name,
            level,
            None,
            "The person's own note asks for something and this answer records nothing. Keep it: as a to-do of the "
            "person's (action.add, owned by them) if nothing else fits, or as whatever op does fit. If the note is "
            "already on file in full, answer again as you did: your answer stands either way.",
        )
    ]


def _guess_not_applied(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A to-do the answer gives the user, about the same project as the kind of work a not-yet-kept entry from the
    user's correction gives to someone else, goes back once when the input names nobody for it: the entry is a guess the
    run was given, and the cheapest model often passes it by. Whether the to-do is of that kind stays the assistant's;
    the rule only narrows which to-dos it points at. `cs` is the answer as written, before owners are filled in."""
    from engine.knowledge_section import projects_named_in

    name = "guess-not-applied"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm:
        return []
    view = ctx.store.read()
    pm = ctx.people.pm
    entries = [
        e
        for kind in ("routing_entry", "lesson")
        for e in view.list(kind)
        if knowledge.is_guess(e.data) and e.data.get("kind_of_work") and e.data.get("person") and e.data["person"] != pm
    ]
    if not entries:
        return []
    said = f"{ctx.inputs.note or ''}\n{ctx.inputs.raw_input or ''}"
    named = ctx.people.mentioned_in(said) - {pm}
    problems = []
    for i, op in ctx.steps(cs.ops):
        if not isinstance(op, ActionAddOp):
            continue
        owners = {ctx.people.resolve(o).person for o in op.owners} - {None}
        if owners - {pm}:
            continue  # it went to someone: the assistant chose
        if named:
            # Why the net stood down is logged by ids only, so a slip in an install can be traced from its log.
            log.warning("guess net: step %s given to the user; the input names %s", i, ", ".join(sorted(named)))
            continue
        # Naming the entry in "by_kind" while the to-do stays the user's applies nothing: the net still points at it.
        about = set(projects_named_in(view, f"{op.text}\n{said}", ctx.cfg)) | ({op.project} if op.project else set())
        for entry in entries:
            kind = " ".join(str(entry.data["kind_of_work"]).split())
            if not about & set(projects_named_in(view, kind, ctx.cfg)):
                log.warning(
                    "guess net: step %s given to the user is about %s; %s is about %s",
                    i,
                    ", ".join(sorted(map(str, about))) or "no project",
                    entry.id,
                    ", ".join(sorted(projects_named_in(view, kind, ctx.cfg))) or "no project",
                )
                continue
            who = _shown_name(ctx, entry.data["person"])
            problems.append(
                Problem(
                    name,
                    level,
                    i,
                    f"{entry.id}, from the user's correction, says {kind} is {who}'s work, and this "
                    f"to-do went to the user. If it is that kind of work, give it to {who} as a guess and name it in "
                    f'"by_kind" ({{"op": {i}, "entry": "{entry.id}"}}); if it isn\'t, answer again as you did. Your '
                    "answer stands either way.",
                )
            )
            break
    return problems


def _message_as_todo(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """The person's own note that asks for a message, answered with a to-do and no draft, goes back once: the message is
    drafted for them to approve (an `act.draft`, on the Copy channel when no mail channel is offered), not left as a
    to-do to write it. A rule on the note's words that only points; the assistant's answer to it stands
    (`JUDGMENT_LINTS`), so a note that asks for both a message and a to-do keeps both."""
    name = "message-as-todo"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm:
        return []
    if any(isinstance(op, (ActDraftOp, RequestNeedsSideOp)) for op in cs.ops):
        return []
    todos = [(i, op) for i, op in enumerate(cs.ops) if isinstance(op, ActionAddOp)]
    if not todos:
        return []
    view = ctx.store.read()
    if not _from_pm(view, ctx):
        return []
    note = f"{ctx.inputs.note or ''}\n{ctx.inputs.raw_input or ''}"
    words = _asks_for_a_message(ctx.cfg, note, message_recipients(ctx.people))
    if words is None:
        return []
    instead = (
        side_needed.INSTEAD_OF_TODO
        if side_needed.waits_for_side(ctx, "act.draft")
        else "draft it for them to approve with act.draft (the copy channel when no mail channel is offered) in place "
        "of a to-do to write it"
    )
    return [
        Problem(
            name,
            level,
            i,
            f"Is the person's own note asking for a message to someone ({words!r})? If it is, {instead}. If it isn't, "
            "answer again with what you had: your answer stands either way.",
            op.evidence.quote,
        )
        for i, op in todos
    ]


def _from_someone_else(view: Any, ctx: Context) -> bool:
    """Whether the input is someone else's words: not the person's own note, and not mail the person sent."""
    request = view.get("request", ctx.inputs.request)
    if request is None or _from_pm(view, ctx):
        return False
    source = _source_data(view, request)
    return not (source is not None and source.get("role") == "sent")


def _senders_own_project(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A project added from someone else's message on words where the sender speaks of their own work ("I finished the
    first draft") goes back once: in that message "I" is the sender, so the project is theirs, not the person's. A rule
    that only points (`engine.whose_i`); the assistant's answer to it stands (`JUDGMENT_LINTS`)."""
    from engine import whose_i

    name = "senders-own-project"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm:
        return []
    if not any(isinstance(op, ProjectAddOp) for op in cs.ops):
        return []
    found = whose_i.senders_own(
        cs.ops,
        from_other=_from_someone_else(ctx.store.read(), ctx),
        first_person_words=language_words(ctx.cfg.language, "first_person_words"),
    )
    return [
        Problem(
            name,
            level,
            i,
            "This project rests on words where the sender speaks of their own work. In a message from someone else, "
            '"I" is the sender: their project or book is not the person\'s. Leave the project out, or keep it only if '
            "the message says it is the person's own too. Your answer stands either way.",
            cs.ops[i].evidence.quote if cs.ops[i].evidence else None,
        )
        for i in found
    ]


def _due_on_day_off(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A to-do's due day, new or moved, that falls on a day off of every one who owns it (a holiday of their team, their
    team's closure, a day the team doesn't work, or their own time away) goes back once with the reason, so the
    assistant gives the working day that fits or keeps the day knowing why. A rule that only points; the answer to it
    stands (`JUDGMENT_LINTS`)."""
    from engine import days_off

    name = "due-on-day-off"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm:
        return []
    view = ctx.store.read()
    problems: list[Problem] = []
    for i, op in ctx.steps(cs.ops):
        if (
            not isinstance(op, (ActionAddOp, ActionMoveOp))
            or not isinstance(op.due, date)
            or isinstance(op.due, MonthDay)
        ):
            continue
        if isinstance(op, ActionAddOp):
            found = [ctx.people.resolve(n) for n in op.owners]
            owners = [r.person for r in found if r.status == "ok" and r.person]
            complete = len(owners) == len(op.owners)
        else:
            target = view.get("action", op.id)
            owners = [o["person"] for o in (target.data.get("owners") or [])] if target is not None else []
            complete = True
        if not owners or not complete:
            continue
        # A team on a record of a person on two sides is read only for work on the side it was said to hold for.
        item = (
            _item_sides(view, ctx, op)
            if isinstance(op, ActionAddOp)
            else provenance.sides_of_item(view, ctx.cfg, "action", op.id)
        )
        side = _single_side(item)
        reasons = [days_off.off_on(view, ctx.cfg, pid, op.due, _shown_name(ctx, pid), side) for pid in owners]
        if any(r is None for r in reasons):
            continue  # someone who owns it works that day
        quote = op.evidence.quote if op.evidence is not None else None
        problems.append(
            Problem(
                name,
                level,
                i,
                f"The due day {op.due.isoformat()} is a day off: {'; '.join(str(r) for r in reasons)}. "
                "Give the working day that fits, or keep it if you are sure.",
                quote,
            )
        )
    return problems


#: How each filing signal reads in the hint the assistant is given when it left a project empty.
_FILING_REASONS = {
    "people": "the people it names or the sender",
    "source": "it came from {word}",
    "domain": "the sender's mail domain {word}",
    "alias": "it names {word}",
    "name": "it names {word}",
    "word": "the words {word!r}",
    "sender": "the user said where mail from {word} goes",
    "thread": "the conversation it goes on with",
    "message": "the message is about {word}",
}


def _project_unfiled(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """An action, question, fact or note the assistant gave no project, which the rules' signals would file anyway
    (`sides.file_by_people`, which has already stamped its guess as unsure), goes back once with that guess as a
    hint: the assistant files its own items. A place that comes only from where the input arrived goes back to no one.
    Its second answer stands; if it still gives no project the item is filed where the signals point. What nothing
    points to never comes here: it is made with that part open and asked about (`engine/whose.py`)."""
    name = "project-unfiled"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm:
        return []
    view = ctx.store.read()
    problems: list[Problem] = []
    for i, op in enumerate(cs.ops):
        found = getattr(op, "filed_by", None)
        if found is None or not found.unsure or not op.project:
            continue
        if found.by == "source":
            # The source serves one side only, so there is nothing to ask the assistant about.
            continue
        project = view.get("project", found.project)
        reason = _FILING_REASONS[found.by].format(word=found.word or "")
        text = (getattr(op, "title", None) or op.text or "").strip()
        problems.append(
            Problem(
                name,
                level,
                i,
                f"You left the project empty for {text!r}. The signals point to "
                f"{_shown_project(ctx, project) if project is not None else found.project} ({reason}). "
                "File it there, or under another project it is about. Left empty, it is filed there.",
            )
        )
    return problems


def _project_start_as_fact(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A fact quoting words that start something named ("we are starting the Harbor Survey"), when no project
    has that name and the answer proposes none, is sent back once: a new piece of work is proposed as a project, which
    waits for the person. A rule on the words with no AI: one of the language's project-start words, then a name of
    capitalized words."""
    name = "project-start-as-fact"
    level = ctx.cfg.checks.lints.get(name, "off")
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm or "project.add" not in ctx.allowed_ops:
        return []
    if any(isinstance(op, ProjectAddOp) for op in cs.ops):
        return []
    words = [w.strip() for w in language_words(ctx.cfg.language, "project_start_words") if w.strip()]
    if not words:
        return []
    known = set()
    for project in ctx.store.read().shared_list("project"):
        known |= {normalize(n).lower() for n in (project.data.get("name"), *(project.data.get("aliases") or [])) if n}
    pattern = "|".join(re.escape(w) for w in words)
    named = re.compile(rf"(?<!\w)(?i:{pattern})\s+(?:(?i:the)\s+)?((?:[A-Z][\w-]*\s+)*[A-Z][\w-]*)")
    problems: list[Problem] = []
    for i, op in enumerate(cs.ops):
        if not isinstance(op, FactOp):
            continue
        for found in named.finditer(op.evidence.quote):
            title = found.group(1).strip()
            if len(title.split()) < 2:
                continue
            said = f" {normalize(title).lower()} "
            # A name inside a project's own name, or holding it, is that project.
            if any(said in f" {k} " or f" {k} " in said for k in known):
                continue
            problems.append(
                Problem(
                    name,
                    ctx.cfg.checks.projects.get(op.project or "", {}).get(name) or level,
                    i,
                    f"the words say {title!r} starts, and no project has that name: propose it with project.add "
                    "quoting these words (it waits for the person), and keep its work out of other projects",
                    op.evidence.quote,
                )
            )
            break
    return problems


def _decision_from_list(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A fact whose evidence is a line a document lists as decided ("- Decided: the cover stays blue"), worded as a
    choice stated as true, goes back once: a decision is a choice someone made, and nothing in a listed line says who
    chose. What a document lists is a fact that says the document lists it ("The notes list that the cover stays blue").
    A rule on the words with no AI: a line from outside content headed by one of the shipped decision labels and a
    colon, and a fact whose words don't say a document lists it. Left alone: a line that names who chose ("Decided by
    Kit: ..."), the person's own words and changes, and a quote that isn't in the outside content."""
    name = "decision-from-list"
    lints = ctx.cfg.checks.lints
    if lints.get(name, "off") == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm:
        return []
    words = decision_lines.shipped(ctx.cfg.workspace.language)
    outside = normalize(ctx.inputs.raw_input or "")
    own = normalize(ctx.inputs.note or "")
    problems: list[Problem] = []
    for i, op in enumerate(cs.ops):
        if not isinstance(op, FactOp) or not op.evidence.quote.strip():
            continue
        level = ctx.cfg.checks.projects.get(op.project or "", {}).get(name) or lints.get(name, "off")
        quote = normalize(op.evidence.quote)
        if level == "off" or not outside or quote not in outside or (own and quote in own):
            continue
        line = words.list_line(op.evidence.quote)
        if line is None or words.says_where_from(op.text):
            continue
        problems.append(
            Problem(
                name,
                level,
                i,
                f"the words {line!r} are what a document lists as decided: nothing in them says who chose, so this "
                "is not a decision. Record a fact that says the document lists it (for example 'The notes list that "
                "the cover stays blue'), quoting these words, or quote a sentence that names who made the choice",
                line,
            )
        )
    return problems


def _decided_as_fact(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A fact whose words say "decided" goes back once unless the words it rests on show a choice someone made: a fact
    states the world ("The offsite is on a Friday"), and a decision is a choice a person made, so the word is never
    written in on the assistant's own say-so (a document's list line makes no one the chooser). A rule on the shipped
    choice words with no AI. Left alone: the person's own words and changes, a quote that is a sentence holding the
    word ("Kit decided to move the launch"), and words the input itself quotes."""
    name = "decided-as-fact"
    lints = ctx.cfg.checks.lints
    if lints.get(name, "off") == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm:
        return []
    words = decision_lines.shipped(ctx.cfg.workspace.language)
    own = normalize(ctx.inputs.note or "")
    problems: list[Problem] = []
    for i, op in enumerate(cs.ops):
        if not isinstance(op, FactOp) or not words.says_choice(words_of(op.text, _quotes_in(op, ctx))):
            continue
        level = ctx.cfg.checks.projects.get(op.project or "", {}).get(name) or lints.get(name, "off")
        quote = op.evidence.quote
        chose = words.says_choice(quote) and words.list_line(quote) is None
        if level == "off" or chose or (own and normalize(quote) in own):
            continue
        problems.append(
            Problem(
                name,
                level,
                i,
                "the fact says it was decided, but nothing in the words it rests on shows someone made a choice: state "
                'the world plainly ("The offsite is on a Friday"), and when it is one person\'s word keep who said '
                'it (basis said, said_by); never write "decided" in on your own',
                quote,
            )
        )
    return problems


#: The longest word of a name the checks look for in a text; no name on file has a longer one.
_NAME_WORD_MOST = 41
_NAME_WORD = rf"[A-Z][\w-]{{0,{_NAME_WORD_MOST - 1}}}"
#: A name in a text, as a pattern's group: one or two capitalized words. It starts only where a word starts and each of
#: its words is at most `_NAME_WORD_MOST` long, so a long run of capitals is looked at once, never from each of its
#: letters again. Every check that looks for a name before other words builds on it.
_NAME_IN_TEXT = rf"(?<![\w-])((?:{_NAME_WORD}\s+)?{_NAME_WORD})"
_POSSESSED = re.compile(rf"{_NAME_IN_TEXT}['\u2019]s\b")


def _claimant(sentence: str, words: list[str], ctx: Context) -> str | None:
    """The person on file a sentence says stated something ("Kit told me it ships on the 10th"): a name, or a bare
    first name only one person has, right before one of the claim words. None for the person themselves."""
    pattern = "|".join(re.escape(w) for w in words)
    for found in re.finditer(rf"{_NAME_IN_TEXT}\s+(?i:{pattern})(?!\w)", sentence):
        names = found.group(1).split()
        for candidate in (" ".join(names), names[-1]):
            who = ctx.people.resolve(candidate)
            person = who.person if who.status == "ok" else (who.candidates[0] if len(who.candidates) == 1 else None)
            if person and person != ctx.people.pm:
                return person
    return None


def _claim_asked_of_the_person(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A question to the person about something the input says another person stated ("Kit told me it ships on the
    10th, but the quote says the 30th") is sent back once: whoever made the claim is the one who can say whether it
    holds. A rule on the words with no AI: one of the language's claim words after a name on file, and a question to
    the person sharing at least two of that sentence's longer words."""
    name = "claim-asked-of-the-person"
    level = ctx.cfg.checks.lints.get(name, "off")
    pm = ctx.people.pm
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm or not pm:
        return []
    words = [w.strip() for w in language_words(ctx.cfg.language, "claim_words") if w.strip()]
    if not words:
        return []
    text = "\n".join(t for t in (ctx.inputs.raw_input, ctx.inputs.note) if t.strip())
    claims = []
    for sentence in (s.strip() for s in re.split(r"(?<=[.!?\u3002\uff01\uff1f])\s+|\n+", text)):
        who = _claimant(sentence, words, ctx) if sentence else None
        if who is not None:
            claims.append((sentence, who))
    if not claims:
        return []

    def long_words(value: str) -> set[str]:
        return {w for w in _WORD.findall(normalize(without_links(value)).lower()) if len(w) >= 4}

    problems: list[Problem] = []
    for i, op in ctx.steps(cs.ops):
        if not isinstance(op, QuestionAddOp) or ctx.people.resolve(op.to).person != pm:
            continue
        asked = long_words(f"{op.title} {op.text}")
        for sentence, who in claims:
            if len(asked & long_words(sentence)) >= 2:
                problems.append(
                    Problem(
                        name,
                        ctx.cfg.checks.projects.get(op.project or "", {}).get(name) or level,
                        i,
                        f'the words say {_shown_name(ctx, who)} stated it: ask {_shown_name(ctx, who)} ("to": '
                        f'"{who}") whether it holds, not the person',
                        sentence,
                    )
                )
                break
    return problems


def _asked_subject(op: OpModel, name: str) -> str | None:
    """What an op asks for, as the words to look up among what the workspace knows: a question's or report's subject, or
    the words a reply owed answers (its evidence quote, else its text) when the reply has no draft yet. None for any
    other op."""
    if name in workspace_search.ASKING_OPS:
        return workspace_search.ASKING_OPS[name](op)
    if isinstance(op, ActionAddOp) and op.reply_owed and not (op.reply or "").strip():
        evidence = _evidence(op)
        return evidence.quote if evidence is not None else op.text
    return None


def _asks_someone(quote: str, ctx: Context) -> bool:
    """Whether a quoted sentence asks someone to do something and doesn't say the speaker will: it ends in one of the
    language's question marks or starts with one of its asking words, and holds none of its promising words."""
    language = ctx.cfg.language
    if any(scope.has_word(quote, word) for word in language_words(language, "own_promise_words") if word.strip()):
        return False
    text = quote.strip()
    leads = any(
        re.match(re.escape(word.strip()) + r"(?!\w)", text, re.IGNORECASE)
        for word in language_words(language, "ask_lead_words")
        if word.strip()
    )
    return leads or _asked_as_question(text, ctx)


def _someone_owner_level(op: ActionAddOp, ctx: Context) -> str:
    """The severity of the `someone-given-owner` lint for an action, or "off" when it doesn't apply: its evidence quote
    leaves the doer open (one of the language's unassigned words, "someone should find out") yet the action has owners
    the quote doesn't name. A request to the reader ("can you ask someone"), the speaker's own promise and the
    person's own note and changes are left alone."""
    name = "someone-given-owner"
    level = ctx.cfg.checks.projects.get(op.project or "", {}).get(name) or ctx.cfg.checks.lints.get(name, "off")
    evidence = _evidence(op)
    if level == "off" or evidence is None or ctx.actor == "pm" or ctx.confirmed_by_pm or not op.owners:
        return "off"
    quote = evidence.quote
    if not any(scope.has_word(quote, w) for w in language_words(ctx.cfg.language, "unassigned_words") if w.strip()):
        return "off"
    if _asks_someone(quote, ctx):
        return "off"
    view = ctx.store.read()
    for owner in op.owners:
        if scope.has_word(quote, owner):
            return "off"
        found = ctx.people.resolve(owner)
        record = view.get("person", found.person) if found.status == "ok" and found.person else None
        if record is None:
            continue
        data = record.data
        names = [data.get("full_name") or "", data.get("first_name") or "", *(data.get("aliases") or [])]
        names += (data.get("full_name") or "").split()[:1]
        if any(n and scope.has_word(quote, n) for n in names):
            return "off"
    return level


def _possessed_by(op: ActionAddOp, ctx: Context) -> str | None:
    """The person the `owed-to-missing` lint names for an action, or None when it doesn't apply: the action is the
    person's own alone, says nobody it is owed to, and its words name someone else on file as having the thing ("return
    Kit's book"). The person's own direct changes are left alone."""
    name = "owed-to-missing"
    level = ctx.cfg.checks.projects.get(op.project or "", {}).get(name) or ctx.cfg.checks.lints.get(name, "off")
    pm = ctx.people.pm
    if level == "off" or ctx.actor == "pm" or ctx.confirmed_by_pm or op.promised_to or not op.owners or not pm:
        return None
    if {ctx.people.resolve(owner).person for owner in op.owners} != {pm}:
        return None
    evidence = _evidence(op)
    for text in (evidence.quote if evidence is not None else "", op.text):
        for found in _POSSESSED.finditer(text or ""):
            words = found.group(1).split()
            for candidate in (" ".join(words), words[-1]):
                who = ctx.people.resolve(candidate)
                # A bare first name only one person has is that person here: the lint suggests, the answer decides.
                person = who.person if who.status == "ok" else (who.candidates[0] if len(who.candidates) == 1 else None)
                if person and person != pm:
                    return person
    return None


def _owed_to_readers(op: ActionAddOp, ctx: Context) -> list[str]:
    """The people the `promise-owed-to-reader` lint names for an action, or none when it doesn't apply: the action
    quotes the sender's own promise ("I'll send it Friday") from mail they wrote, it is the sender's alone, and it says
    nobody it is owed to; it is owed to the people the mail is addressed to (design 6.33). The person's own note and
    changes are left alone."""
    name = "promise-owed-to-reader"
    level = ctx.cfg.checks.projects.get(op.project or "", {}).get(name) or ctx.cfg.checks.lints.get(name, "off")
    evidence = _evidence(op)
    if level == "off" or evidence is None or ctx.actor == "pm" or ctx.confirmed_by_pm or op.promised_to:
        return []
    if not any(
        scope.has_word(evidence.quote, w) for w in language_words(ctx.cfg.language, "own_promise_words") if w.strip()
    ):
        return []
    head = reply_lines.leading_headers(ctx.inputs.raw_input)
    if head is None or not head[0].get("from"):
        return []
    headers = head[0]
    sender = ctx.people.resolve(headers["from"])
    if sender.status != "ok" or not sender.person:
        return []
    if {ctx.people.resolve(owner).person for owner in op.owners} != {sender.person}:
        return []
    # Mail handed in with no To line reached the person, so it was written to them.
    to = mail_addresses.listed(headers["to"]) if headers.get("to") else (ctx.people.pm,)
    readers = []
    for entry in to:
        found = ctx.people.resolve(entry) if entry else None
        ok = found is not None and found.status == "ok" and found.person
        if ok and found.person != sender.person and found.person not in readers:
            readers.append(found.person)
    return readers


def _team_word_one_owner_level(op: ActionAddOp, ctx: Context) -> str:
    """The severity of the `team-we-one-owner` lint for an action, or "off" when it doesn't apply: its evidence quote
    promises for a team (one of the language's team-promise words, "we'll", and none of its own-promise words) and its
    one owner is the message's sender, whom the quote doesn't name. The person's own note and changes are left alone."""
    name = "team-we-one-owner"
    level = ctx.cfg.checks.projects.get(op.project or "", {}).get(name) or ctx.cfg.checks.lints.get(name, "off")
    evidence = _evidence(op)
    if level == "off" or evidence is None or ctx.actor == "pm" or ctx.confirmed_by_pm or len(op.owners) != 1:
        return "off"
    language = ctx.cfg.language
    quote = evidence.quote
    if not any(scope.has_word(quote, w) for w in language_words(language, "team_promise_words") if w.strip()):
        return "off"
    if any(scope.has_word(quote, w) for w in language_words(language, "own_promise_words") if w.strip()):
        return "off"
    head = reply_lines.leading_headers(ctx.inputs.raw_input)
    if head is None or not head[0].get("from"):
        return "off"
    sender = ctx.people.resolve(head[0]["from"])
    owner = ctx.people.resolve(op.owners[0])
    if sender.status != "ok" or owner.status != "ok" or sender.person != owner.person:
        return "off"
    record = ctx.store.read().get("person", owner.person)
    if record is None:
        return "off"
    names = [n for n in (record.data.get("first_name") or "", *(record.data.get("full_name") or "").split()) if n]
    if any(scope.has_word(quote, n) for n in names):
        return "off"
    if _promised_to_person(op, ctx):
        return "off"  # what is promised to the person is followed up with whoever wrote it, whoever does the work
    return level


def _own_request_level(op: ActionAddOp, ctx: Context, view: Any) -> str:
    """The severity of the `own-request-not-promise` lint for an action, or "off" when it doesn't apply: it is owned by
    the person alone, comes from mail the person sent (its From line is one of their own addresses), and quotes a
    request to someone as its evidence. The person's own note and changes are left alone."""
    name = "own-request-not-promise"
    level = ctx.cfg.checks.projects.get(op.project or "", {}).get(name) or ctx.cfg.checks.lints.get(name, "off")
    evidence = _evidence(op)
    if level == "off" or evidence is None or ctx.actor == "pm" or ctx.confirmed_by_pm or not ctx.people.pm:
        return "off"
    if ctx.inputs.evidence_source(evidence.quote) is None:
        return "off"  # words of the ask the message answers, not of the person's own message
    if not op.owners or {ctx.people.resolve(owner).person for owner in op.owners} != {ctx.people.pm}:
        return "off"
    head = reply_lines.leading_headers(ctx.inputs.raw_input)
    sender = head[0].get("from") if head else None
    if not sender or not reply_lines.sent_by_me(view, ctx.cfg, sender):
        return "off"
    others = whose.participants(view, ctx.inputs.source)
    if _proven_theirs(view, ctx.inputs.source) and message_copies.goes_to_them_alone(view, ctx.cfg, head[0], others):
        return "off"  # what they ask of themselves is theirs to do
    return level if _asks_someone(evidence.quote, ctx) else "off"


def _proven_theirs(view: Any, source_id: str | None) -> bool:
    """Whether a saved message is known to come from the address it says: it is the person's own by their sent mail, or
    the service that received it proved its sender."""
    source = view.get("source", source_id) if source_id else None
    watched = (source.data.get("watched") if source is not None else None) or {}
    return bool(watched.get("by_you")) or watched.get("sender_verified") is True


def _rejects_asking(ctx: Context) -> bool:
    """Whether the words handed in reject asking a question at all (the workspace's `rejecting_words`), not only how
    it is worded."""
    said = f"{ctx.inputs.raw_input} {ctx.inputs.note}"
    return any(
        scope.has_word(said, word) for word in language_words(ctx.cfg.language, "rejecting_words") if word.strip()
    )


def origin_of(ctx: Context) -> dict[str, Any]:
    """Who asked for a change, as plugin validators see it, with the run's `task` kind, the record it is `about`
    ({kind, id} or None), the `request` id, the `part` of the record the request names (or None) and the `tag` the
    plugin that filed it put on it (or None)."""
    request = ctx.store.read().get("request", ctx.inputs.request) if ctx.inputs.request else None
    run = {
        "task": request.data.get("task") if request else None,
        "about": request.data.get("about") if request else None,
        "request": request.id if request else None,
        "part": request.data.get("part") if request else None,
        "tag": request.data.get("tag") if request else None,
    }
    if ctx.actor == "pm":
        return {"actor": "pm", "trust": "trusted", "via": "action", **run}
    if ctx.actor == "publisher":
        return {"actor": "rule", "trust": "trusted", "via": "rule", **run}
    if ctx.actor == "reminders":
        # A standing-yes approval is the person's own, given ahead; a reminder draft is the engine's.
        return {
            "actor": "pm" if ctx.via == "standing_yes" else "rule",
            "trust": "trusted",
            "via": ctx.via or "reminders",
            **run,
        }
    if ctx.confirmed_by_pm:
        return {"actor": "pm", "trust": "trusted", "via": "screen", **run}
    via = ctx.via or ("input" if ctx.inputs.source else "task" if ctx.inputs.trust == "untrusted" else "note")
    actor = "plugin" if ctx.via in ("handler", "job") else "assistant"
    return {"actor": actor, "trust": ctx.inputs.trust, "via": via, **run}


def _filed_by(op: Any) -> dict[str, Any] | None:
    """Why the engine filed an item under its project, as the record keeps it; none when it did not choose the project
    (`engine/sides.py`)."""
    if op.filed_by is None or not op.project:
        return None
    # The mark that sends the place back to the assistant once is the op's own: what is saved was decided.
    kept = {**op.filed_by.model_dump(mode="json"), "unsure": False}
    if kept["suggested"] is None:
        del kept["suggested"]
    return kept


def _reporter(ctx: Context) -> str | None:
    """The person who said the work was done: the PM for their own note or their own work in a watched source, else the
    one person the input came from (its sender or author); none when that isn't one known person."""
    view = ctx.store.read()
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    if ctx.reporter is not None:
        return ctx.reporter
    if request is None:
        return None
    if request.data["origin"] == "pm" and ctx.inputs.trust == "trusted":
        return ctx.people.pm
    source = view.get("source", ctx.inputs.source) if ctx.inputs.source else None
    if source is not None and (source.data.get("watched") or {}).get("by_you"):
        return ctx.people.pm  # their own work in a watched source (mail they sent): they are who said it
    return title_for(
        request.data,
        source.data if source is not None else None,
        None,
        people=ctx.people,
        skip=list(language_words(ctx.cfg.language, "title_skip")),
        min_words=ctx.cfg.language.title_min_words,
        head=ctx.inputs.raw_input,
    ).person


def _filing_sender(ctx: Context) -> str | None:
    """Whose side what an input makes may be filed on: who it came from (`_reporter`), except that a written address
    decides over a name. A message that carries the name of someone on file from an address that isn't theirs is from
    nobody known until the person says who it is (`engine/whose.py` asks)."""
    said = _reporter(ctx)
    if ctx.reporter is not None or said is None or said == ctx.people.pm or not ctx.inputs.source:
        return said
    view = ctx.store.read()
    found = whose.sender_of(view, ctx.people, view.get("source", ctx.inputs.source))
    return found.person if found.address else said


#: For each op of a change, by its position: {(kind, id): the fields it changed} on records that existed before.
ChangedFields = dict[int, dict[tuple[str, str], set[str]]]


def _questions_named(cs: ChangesetIn) -> frozenset[str]:
    """The questions a change's own steps answer, drop, move or reword."""
    return frozenset(
        str(op.id)
        for op in cs.ops
        if getattr(op, "id", None) and (op.op.startswith("question.") or getattr(op, "kind", None) == "question")
    )


def _on_trial(ctx: Context, people: People) -> Context:
    """The context for one step of a trial run, with `people` and whoever the step adds known to it alone: a trial is
    rolled back, and nothing outside it may know somebody it added."""
    trial = copy.copy(ctx)
    trial.people = people.for_trial()
    return trial


def _validate_in_order(
    cs: ChangesetIn, ctx: Context
) -> tuple[list[Problem], ChangesetIn, dict[tuple[str, str], Any], ChangedFields, frozenset[int]]:
    """Run plugin validators op by op against a transaction where the earlier ops are applied, then roll it all back,
    so a validator sees what earlier ops in the same changeset created. The checks of the active rules run on what
    each op wrote there. Nothing is kept and no event is published. Returns the problems found and the changeset with
    each `$new:<n>` value replaced by the id the earlier op made there, which the rest of the checks read, and those
    records as they were when made, so the checks that read saved records find them (`new_refs.WithMade`). Last, for
    each op, the records that existed before the change and the fields it changed on them (`_changed_in_dry_run`), and
    the ops the real apply holds for the person (it raised `NeedsPerson`)."""
    ctx.asked_here = _questions_named(cs)
    found: list[Problem] = []
    changed: dict[int, dict[tuple[str, str], set[str]]] = {}
    waiting: set[int] = set()
    news = NewRefs()
    resolved = list(cs.ops)
    people = ctx.people  # who the trial run adds is known in it alone: they are gone after it
    with ctx.store.tried() as tx:
        earlier: list[tuple[str, list[dict[str, Any]]]] = []
        for i, op in ctx.steps(cs.ops):
            try:
                op = resolved[i] = news.resolve(op, i, ctx.store)
            except StoreError as err:
                found.append(Problem("new-reference", "refuse", i, str(err)))
                news.failed(i, op.op, f"was refused: {err}")
                earlier.append((op.op, []))
                continue
            messages = ctx.store.plugins.validators(op, view=tx, origin=origin_of(ctx))
            found += [Problem("plugin-validator", "refuse", i, m) for m in messages]
            if messages or not _allowed(op, ctx):
                news.failed(i, op.op, f"was refused: {'; '.join(messages) or 'not an op this task may use'}")
                earlier.append((op.op, []))
                continue
            tx.sql("SAVEPOINT dry_op")
            written: list[dict[str, Any]] = []
            start = len(tx.pending)
            try:
                if isinstance(op, ActionRepeatOp):
                    try:
                        op = _resolved_repeat(tx, op, ctx, earlier)
                    except StoreError as err:
                        found.append(Problem("targets", "refuse", i, str(err)))
                        news.failed(i, op.op, f"was refused: {err}")
                        continue
                trial = _on_trial(ctx, people)
                written, _ = _apply_op(tx, op, trial, _wctx(ctx, "dry-run", i, op), datetime.now(UTC).date())
                people = trial.people  # the steps after this one know who it added; one that failed added nobody
                changed[i] = _changed_in_dry_run(tx.pending, start)
                found += _rule_problems(tx, ctx, i, op, written)
                news.made(i, op.op, created_in(tx.pending[start:], op.op), tx)
            except NeedsPerson:  # held for the person by the real apply
                tx.sql("ROLLBACK TO dry_op")
                written = []
                waiting.add(i)
                news.failed(i, op.op, "is waiting for you")
            except (Exception, SystemExit) as err:  # the real apply meets the same failure and reports it
                tx.sql("ROLLBACK TO dry_op")
                written = []
                news.failed(i, op.op, f"was refused: {err}" if isinstance(err, StoreError) else "was refused")
            finally:
                tx.sql("RELEASE dry_op")
                earlier.append((op.op, written))
    ops = cs if resolved == list(cs.ops) else cs.model_copy(update={"ops": resolved})
    return found, ops, news.seen(), changed, frozenset(waiting)


def _changed_in_dry_run(pending: list[tuple], start: int) -> dict[tuple[str, str], set[str]]:
    """{(kind, id): fields} an op changed on records that existed before the change, from the ledger rows it wrote in
    the dry run: a record this change made (its first version is among the rows) is new, not changed."""
    made = {(row[0], row[1]) for row in pending if row[2] == 1}
    out: dict[tuple[str, str], set[str]] = {}
    for kind, record_id, _version, name, before, after, *_ in pending[start:]:
        if (kind, record_id) in made or before == after:
            continue
        out.setdefault((kind, record_id), set()).update(_field_names(kind, name, before, after))
    return out


def _field_names(kind: str, name: str, before: Any, after: Any) -> set[str]:
    """The names one write is judged by. A delivery holds its number, its carrier and its state in one field, and each
    is set on its own (`delivery.tracking`): a number the person added is no word about the day or the state."""
    if (kind, name) == ("event", "delivery") and before and after:
        return {f"delivery.{part}" for part in deliveries.parts_changed(before, after)}
    return {name}


def _rule_problems(tx: Tx, ctx: Context, i: int, op: OpModel, refs: list[dict[str, Any]]) -> list[Problem]:
    """Each active rule whose check fails on what the op wrote (design 6.22): sent back to the assistant once and then
    held for the person, or refused for an outward act. A change the person makes or confirms is theirs to make."""
    if ctx.actor in ("pm", "publisher") or ctx.confirmed_by_pm or not refs:
        return []
    written = [found for ref in refs if (found := tx.get(ref.get("kind", ""), ref.get("id", ""))) is not None]
    severity: Severity = "refuse" if ctx.store.plugins.tiers.get(op.op) == "outbound" else "return"
    task = origin_of(ctx).get("task")
    return [
        Problem(RULE_CHECK, severity, i, f"{rule.data['text']}: {reason}", rule=rule.id)
        for rule, reason in failing_rules(ctx.store, tx, task, written)
    ]


def refusals(cs: ChangesetIn, ctx: Context) -> dict[int, str]:
    """Why each op would be refused if the changeset applied now, by op index: the checks, then a trial apply in
    order (later ops see what earlier ones made). Nothing is kept and no event is published."""
    found: dict[int, str] = {}
    cs = with_years(cs, ctx)
    for p in check(cs, ctx):
        if p.severity == "refuse" and p.op is not None:
            found.setdefault(p.op, p.message)
    today = datetime.now(UTC).date()
    news = NewRefs()
    with ctx.store.tried() as tx:
        people = ctx.people
        earlier: list[tuple[str, list[dict[str, Any]]]] = []
        for i, op in ctx.steps(cs.ops):
            written: list[dict[str, Any]] = []
            if i in found:
                news.failed(i, op.op, f"was refused: {found[i]}")
                earlier.append((op.op, written))
                continue
            try:
                op = news.resolve(op, i, ctx.store)
            except StoreError as err:
                found[i] = str(err)
                news.failed(i, op.op, f"was refused: {err}")
                earlier.append((op.op, written))
                continue
            tx.sql("SAVEPOINT trial_op")
            start = len(tx.pending)
            try:
                trial = _on_trial(ctx, people)
                written, _ = _apply_op(
                    tx,
                    _resolved_repeat(tx, op, ctx, earlier) if isinstance(op, ActionRepeatOp) else op,
                    trial,
                    _wctx(ctx, "dry-run", i, op),
                    today,
                )
                people = trial.people
                news.made(i, op.op, created_in(tx.pending[start:], op.op))
            except (NeedsPerson, knowledge.WaitsForYes):  # held for the person, so nothing is refused
                tx.sql("ROLLBACK TO trial_op")
                news.failed(i, op.op, "is waiting for you")
            except StoreError as err:
                tx.sql("ROLLBACK TO trial_op")
                found[i] = str(err)
                news.failed(i, op.op, f"was refused: {err}")
            finally:
                tx.sql("RELEASE trial_op")
                earlier.append((op.op, written))
    return found


def _names_a_stranger(view: Any, into: str | None) -> frozenset[str]:
    """The reason of a to-do that goes into another one quotes that one's words: whether they are from outside."""
    found = view.get("action", into) if into else None
    if found is None or not (from_outside(view, found) or written_from_outside(view, found, "text")):
        return frozenset()
    return frozenset({"dropped_reason"})


def _wctx(ctx: Context, cs_id: str, index: int, op: OpModel) -> WriteContext:
    evidence = _evidence(op)
    ev = None
    if evidence is not None:
        ev = {"source": _cited(ctx.store.read(), ctx, op, evidence.quote), "quote": evidence.quote}
    return WriteContext(
        # The ledger records an approval under the standing yes as the person's, and the act names the yes.
        actor="pm" if ctx.actor == "reminders" and isinstance(op, ActApproveOp) else ctx.actor,
        trust=_op_trust(ctx, op),
        op=f"{op.op}#{index}",
        changeset=cs_id,
        request=ctx.inputs.request,
        evidence=ev,
    )


def _apply_op(
    tx: Tx, op: OpModel, ctx: Context, w: WriteContext, today: date
) -> tuple[list[dict[str, Any]], str | None]:
    if isinstance(op, StageMoveOp):
        from engine.stages import apply_move

        # Their typed words spell the move out, so it is their own act (`_stage_is_said`), checked again as it is made.
        mover = replace(w, actor="pm") if w.actor == "assistant" and _stage_is_said(tx, ctx, op) else w
        return apply_move(ctx.store, tx, op, mover), None
    if "/" in op.op:
        return ctx.store.plugins.apply(
            tx, op, w, links=lambda model, data: cross_side.check_record(tx, ctx.cfg, ctx, model, data)
        ), None
    if op.op in ("list.add", "list.rename", "list.merge", "list.retire"):
        from engine import lists

        return lists.apply(tx, op, w), None
    if isinstance(op, WorkDraftOp):
        return action_work.apply_op(tx, op, ctx, w), None
    if isinstance(op, MailRestoreOp):
        from engine import set_aside

        # The workspace is the folder that holds the store's database.
        return set_aside.restore_in(tx, ctx.store, Workspace(ctx.store.path.parent), ctx.cfg, op.snapshot, w), None
    if isinstance(op, ReminderEntryOp):
        return reminder_entries.apply(tx, op, ctx, w), None
    if op.op in STANDING_YES_OPS:
        return standing_yes.apply(tx, op, ctx, w), None
    if op.op in ACT_OPS:
        done = acts.apply(tx, op, ctx, w)
        if op.op == "act.draft":
            draft_offer.note_draft(tx, ctx, w, done)
        return done, None
    if isinstance(op, (QuestionUpdateOp, QuestionMoveOp, QuestionDropOp, QuestionAskAgainOp, QuestionMarkSentOp)):
        return _correct_question(tx, op, ctx, w), None
    if isinstance(op, ActionReplyOp):
        return _review_reply(tx, op, ctx, w), None
    if isinstance(op, (SourceLimitOp, SourceWidenOp)):
        return _change_audience(tx, op, ctx, w), None
    if isinstance(op, WatchAcceptCopyOp):
        return _accept_copy(tx, op, ctx, w), None
    if op.op in ("secret.keep", "secret.not_one"):
        return secret_marks.apply(tx, ctx.cfg, op, w), None
    if op.op in ("view.add", "view.set", "view.remove"):
        from engine import views

        return views.apply(tx, ctx.cfg, op, w), None
    if isinstance(op, RuleAddOp):
        from engine.rules import add_rule, retire_rule

        ev = (
            {"source": w.evidence["source"] or ctx.inputs.source or "note", "quote": op.evidence.quote}
            if op.evidence is not None and w.evidence is not None
            else None
        )
        standing = _standing(tx, ctx, op)
        older = _rules_it_replaces(tx, ctx, op) if standing.person else []
        added = add_rule(tx, ctx.store, op, w, standing, evidence=ev)
        for rule in older:
            retire_rule(tx, RuleRetireOp(id=rule.id), w)
        return [*added, *({"kind": "rule", "id": rule.id} for rule in older)], None
    if isinstance(op, RuleRetireOp):
        from engine.rules import retire_rule

        return [{"kind": "rule", "id": retire_rule(tx, op, w)}], None
    if isinstance(op, RecordEditOp):
        merged = tx.get("action", ctx.merged_in) if ctx.merged_in and op.record.id == ctx.merging else None
        if merged is None:
            edit_record(ctx.store, tx, op, w)
        else:
            kept = tx.get("action", op.record.id)
            outside = merged_todo.outside_fields(tx, kept, merged, op.fields)
            edit_record(ctx.store, tx, op, w, outside=outside)
            action_work.carry_over(tx, kept.id, merged.id, w)
        return [{"kind": op.record.kind, "id": op.record.id}], None
    if isinstance(op, RecordDeleteOp):
        kind, rid = op.record.kind, op.record.id
        users = ctx.store.plugins._referrers(tx)(kind, rid)
        if users:
            raise StoreError(f"{kind} {rid} is still referred to by {users[0][0]} {users[0][1]}")
        tx.delete(kind, rid, w, read_version=op.read_version)
        return [{"kind": kind, "id": rid}], None
    if isinstance(op, (TextEditOp, TextProposeOp)):
        from engine.texts import new_version

        proposal = isinstance(op, TextProposeOp)
        version = new_version(
            ctx.store,
            tx,
            w,
            op.record.kind,
            op.record.id,
            op.field,
            op.text,
            source="proposal" if proposal else "edit",
            by="person",
            base=op.base if proposal else None,
            note=op.note if proposal else None,
            accept=not proposal,
            unmapped=op.unmapped if proposal else None,
            occurrence=None if proposal else op.occurrence,
        )
        return [{"kind": op.record.kind, "id": op.record.id}, {"kind": "text_version", "id": version.id}], None
    if isinstance(op, TextCopyOp):
        from engine.texts import copy_text

        version = copy_text(
            ctx.store,
            tx,
            w,
            (op.source.kind, op.source.id, op.source_field),
            op.source_version,
            op.passages,
            (op.record.kind, op.record.id, op.field),
            place=op.place,
        )
        return [{"kind": op.record.kind, "id": op.record.id}, {"kind": "text_version", "id": version.id}], None
    if isinstance(op, TextDraftOp):
        from engine.texts import new_version

        version = new_version(
            ctx.store,
            tx,
            w,
            op.record.kind,
            op.record.id,
            op.field,
            op.text,
            source="draft",
            by="assistant",
            run=op.run,
            base=op.base,
            paragraph_map=op.paragraph_map,
            questions=op.questions,
        )
        return [{"kind": "text_version", "id": version.id}], None
    if isinstance(op, TextAcceptOp):
        from engine.texts import accept

        pending = tx.get("text_version", op.version)
        version = accept(ctx.store, tx, w, op.version, op.read_version, dict(op.choices))
        if version.data["status"] != "discarded" and (pending.data["owner_kind"], pending.data["field"]) == (
            "action",
            "work",
        ):
            # Approving the draft made for an action leaves the action open; the approved text is the message to send.
            from engine import sent_version
            from engine.texts import read_text as _read

            owner = tx.get("action", pending.data["owner_id"])
            sha = owner.data.get("work") if owner is not None else None
            if sha:
                sent_version.keep_work_in(tx, ctx.store, owner.id, _read(ctx.store, sha), ctx.store.clock())
        if version.data["status"] == "discarded":
            _record_draft_correction(tx, ctx, pending, "dropped", None)
        elif "reject" in op.choices.values():
            from engine.texts import read_text

            _record_draft_correction(tx, ctx, pending, "draft_edited", read_text(ctx.store, version.data["sha256"]))
        return [{"kind": "text_version", "id": op.version}, {"kind": "text_version", "id": version.id}], None
    if isinstance(op, TextDiscardOp):
        from engine.texts import discard

        pending = tx.get("text_version", op.version)
        discard(tx, w, op.version, op.read_version)
        _record_draft_correction(tx, ctx, pending, "dropped", None)
        return [{"kind": "text_version", "id": op.version}], None
    if isinstance(op, ProjectAddOp):
        data = {
            "name": op.name.strip(),
            "summary": op.summary,
            "parent": op.parent,
            "language": op.language,
            "area": op.area,
        }
        if op.status is not None:
            data["status"] = op.status
        if op.target is not None:
            data["target"] = op.target.isoformat()
        if op.roles:
            # Who runs, designs or watches it, as the same answer said, set with the project (it has no id before).
            data["roles"] = [{"person": ctx.people.resolve(r.person).person, "role": r.role} for r in op.roles]
        if op.organization:
            if w.actor != "pm" and not _from_pm(tx, ctx):
                # The person's own note naming their employer says it; outside content only suggests it.
                raise NeedsPerson("only you can say which organization a project is the work of")
            from engine import organizations

            if organizations.same_name(tx, op.organization, data["name"]):
                data["organization"] = _resolve_org(
                    tx, ctx, w, op.organization, sides.side_of_project(tx, ctx.cfg, op.parent) if op.parent else None
                )
                organizations.adopt_name(tx, data["organization"], data["name"], w)
            # A project that only names who it is for is not that organization: linked, the two would share one name,
            # so the employer would be renamed to the project. It is left off, and the organization stays as it is.
        if op.link:
            # An address nothing set up can open is kept as a link that says so; nothing is read from it.
            from engine.projects import source_for_link

            read = source_for_link(ctx.cfg, op.link) is not None
            data["links"] = [{"label": _link_label(ctx.cfg, op.link, read), "url": op.link}]
        made = tx.create("project", data, w)
        moved = []
        for child in op.children:
            current = tx.get("project", child)
            if current is None:
                raise StoreError(f"there is no project {child}")
            tx.update("project", child, {"parent": made.id}, w, read_version=current.version)
            moved.append({"kind": "project", "id": child})
        return [{"kind": "project", "id": made.id}, *moved], None
    if isinstance(op, PersonForgetOp):
        from engine.people_forget import forget_record as forget_person_record

        forget_person_record(
            tx,
            op.person,
            w,
            read_version=op.read_version,
            today=local_day(datetime.fromisoformat(ctx.store.clock()), zone(ctx.cfg)).isoformat(),
            store=ctx.store,
            root=ctx.store.path.parent,
            you=ctx.cfg.workspace.user.person,
            with_named_mail=op.with_named_mail,
        )
        return [{"kind": "person", "id": op.person}], None
    if isinstance(op, AreaReaderOp):
        area = tx.get("project", op.project)
        if op.content_levels is not None and area is not None:
            changes = {"content_levels": list(op.content_levels)}
            tx.update("project", op.project, changes, w, read_version=op.read_version)
        return [{"kind": "project", "id": op.project}], None
    if isinstance(op, PersonSameOp):
        from engine import person_same

        return person_same.apply(tx, op, ctx.cfg, w, plugins=ctx.store.plugins), None
    if isinstance(op, OrganizationSameOp):
        from engine import organization_same

        return organization_same.apply(tx, op, ctx.cfg, w, plugins=ctx.store.plugins), None
    if isinstance(op, FactJoinOp):
        return fact_join.apply(tx, op, ctx.store, ctx.cfg, w), None
    if isinstance(op, FileForgetOp):
        from engine.files import forget_record

        forget_record(ctx.store, tx, op.file, w, read_version=op.read_version)
        return [{"kind": "file", "id": op.file}], None
    if isinstance(op, FileAddOp):
        from engine.files import blob_matches, check_file, level_for

        if not blob_matches(ctx.store, op.sha256, op.size):
            raise StoreError(f"the bytes for {op.name} aren't stored")
        name, details = check_file(
            ctx.store,
            ctx.cfg,
            tx,
            name=op.name,
            media_type=op.media_type,
            size=op.size,
            file_kind=op.file_kind,
            meta=op.meta,
            project=op.project,
            replaces=op.replaces,
            from_person=op.from_person,
        )
        data = {
            "name": name,
            "media_type": op.media_type,
            "size": op.size,
            "sha256": op.sha256,
            "file_kind": op.file_kind,
            "project": op.project,
            "meta": details,
            "origin": "tool",
            "trust": "untrusted",
            "replaces": op.replaces,
            "from_person": op.from_person,
            "added_at": ctx.store.clock(),
            "sensitivity": level_for(ctx.store.plugins.file_kinds().get(op.file_kind), None),
        }
        return [{"kind": "file", "id": tx.create("file", data, w, record_id=op.id).id}], None
    if op.op in KNOWLEDGE_OPS:
        return knowledge.apply(tx, op, w, _standing(tx, ctx, op)), None
    trust = _op_trust(ctx, op)
    source = ctx.inputs.source
    touched: list[dict[str, Any]] = []

    def made(kind: str, rid: str) -> None:
        touched.append({"kind": kind, "id": rid})

    if isinstance(op, AnswerOp):
        given, prefixes = ctx.inputs, id_words.prefixes(ctx.store.plugins.records)
        cites = [
            {"quote": c.quote, "source": given.evidence_source(c.quote)}
            | cite_places.place_of(c.quote, given.places, tx, prefixes, given.plain_words)
            for c in op.cites
            if given.evidence_source(c.quote)
            is not None  # words that stand nowhere are never shown as what it rests on
        ]
        data = {"request": ctx.inputs.request, "text": op.text, "cites": cites}
        if len(cites) < len(op.cites):
            data["part_unbacked"] = True
        if op.asks and op.asks.strip():
            data["asks"] = " ".join(op.asks.split())
        made("answer", tx.create("answer", data, w).id)
    elif isinstance(op, SettingProposeOp):
        setting, _ = resolve_setting(ctx.store, op.setting)
        data = {"request": ctx.inputs.request, "key": setting.key, "value": op.value, "why": op.why}
        made("setting_proposal", tx.create("setting_proposal", data, w).id)
    elif isinstance(op, ReportDraftOp):
        data = {"request": ctx.inputs.request, "title": " ".join(op.title.split()), "text": op.text}
        made("report", tx.create("report", data, w).id)
    elif isinstance(op, NoteOp):
        made(
            "note",
            tx.create(
                "note",
                {
                    "text": note_text(op.text, ctx.cfg, ctx.people, ctx.inputs.raw_input),
                    "project": op.project,
                    "question": op.question,
                    "source": source,
                    "trust": trust,
                    "filed_by": _filed_by(op),
                },
                w,
            ).id,
        )
    elif isinstance(op, FactOp):
        from engine.facts import check_replaces, received_on

        ev = {"source": w.evidence["source"] or source or "note", "quote": op.evidence.quote}
        front = older_news.front_of(tx, op.supersedes, source) if ctx.actor != "pm" else None
        if front is None:
            check_replaces(tx, op.supersedes)
        basis, said_by = fact_basis(op, ctx, tx)
        as_of = op.as_of or received_on(tx, ctx.inputs.request, source, zone(ctx.cfg))
        data = {
            "text": op.text,
            "project": op.project,
            "source": source,
            "filed_by": _filed_by(op),
            "evidence": ev,
            "trust": trust,
            "key": op.key,
            "as_of": as_of.isoformat() if as_of else None,
            # What an older message says goes behind the newer fact, in its history.
            "supersedes": front.data.get("supersedes") if front is not None else op.supersedes,
            "basis": basis,
            "said_by": said_by,
            "event": series_module.placement(tx, op.event, op.series, today, zone(ctx.cfg)),
            "series": op.series,
            "about": op.about,
            "reaches_children": op.reaches_children,
            "on": op.on.isoformat() if op.on else None,
            "on_kind": op.on_kind,
            "on_asks": op.on_asks if op.on else None,
            "on_line": dated_facts.plain_line(op.text, op.on_line) if op.on else None,
            "numbers": same_order.numbers_of(op.text, op.evidence.quote, ctx.inputs.raw_input, ctx.cfg, tx),
        }
        if op.supersedes is None and (twice := same_order.said_before(tx, ctx.cfg, data)) is not None:
            earlier, says_more = twice
            if not says_more:
                made("fact", earlier.id)  # the same message already said it: one fact, not two
                return touched, None
            data["supersedes"] = earlier.id
        if op.repeats and (known := tx.get("fact", op.repeats)) is not None:
            # The person's own word stands over somebody else's that says the same; otherwise one fact, one more source.
            if basis != "person" or known.data.get("basis") == "person":
                knowledge.merge_into(tx, "fact", known, {**ev, "request": ctx.inputs.request}, w)
                made("fact", known.id)
                return touched, None
            data["supersedes"] = known.id
        kept = tx.create("fact", data, w)
        if front is not None:
            tx.update("fact", front.id, {"supersedes": kept.id}, w, read_version=front.version)
        made("fact", kept.id)
    elif isinstance(op, EventAddOp):
        ev = {"source": w.evidence["source"] or source or "note", "quote": op.evidence.quote}
        data = {
            "title": op.title,
            "start": op.start,
            "end": op.end,
            "project": op.project or _input_project(tx, ctx.inputs.request, source),
            "series": op.series,
            "where": op.where,
            "repeat": op.repeat.model_dump() if op.repeat is not None else None,
            "role": op.role,
            "window": op.window,
            "source": source,
            "evidence": ev,
            "trust": trust,
        }
        if op.delivery is not None:
            # The words the assistant wrote never carry the tracking number: it stays in the delivery's details.
            data["title"] = (
                deliveries.without_number(op.title, op.delivery.tracking)
                or op.delivery.carrier
                or op.delivery.order
                or op.title
            )
            received = _received_day(ctx, tx, None)
            kept = _delivery_kept(tx, ctx, op)
            mine = delivery_origin.received_at(tx, source)
            theirs = delivery_origin.received_at(tx, kept.data.get("source")) if kept is not None else None
            older = bool(mine and theirs and mine < theirs)
            if kept is not None and kept.data.get("cancelled"):
                if not deliveries.revived(kept, op, newer=bool(mine and theirs and mine > theirs)):
                    # A called-off order stays called off, whatever an earlier or no-further mail about it says.
                    made("event", kept.id)
                    return touched, None
                kept = None  # It went ahead after all: a new entry, beside the called-off one.
            if kept is not None:
                # A later mail about the same order or parcel: the entry already there changes, never a second one.
                changes = deliveries.merged(
                    kept,
                    op,
                    received,
                    older=older,
                    same_carrier=lambda one, other: delivery_tracking.same_carrier(
                        ctx.cfg, one, other, ctx.store.plugins.delivery_carriers()
                    ),
                )
                confirms = bool(mine and theirs and mine > theirs) and deliveries.says_the_same_day(
                    kept, op, zone(ctx.cfg)
                )
                if not older and (confirms or changes.keys() & {"start", "end", "delivery"}):
                    # The entry's source stays its latest mail, also one that only said the same day again, so a mail
                    # between the two that is read late changes nothing. An older one that filled a gap never takes it.
                    changes |= {"evidence": ev, "source": source}
                tx.update("event", kept.id, changes, w, read_version=kept.version)
                made("event", kept.id)
                return touched, None
            data |= deliveries.new_entry(op, received)
        made("event", tx.create("event", data, w).id)
    elif isinstance(op, EventSetOp):
        cur = tx.get("event", op.id)
        moved = {k: v for k, v in (("start", op.start), ("end", op.end)) if v is not None}
        if cur.data.get("delivery") and moved:
            moved["delivery"] = {**cur.data["delivery"], "dated": True}  # a time the person or the input gives dates it
        if op.start is not None:
            now = datetime.fromisoformat(ctx.store.clock())
            here, week = zone(ctx.cfg), own_repeats.week_starts(ctx.cfg)
            moved |= own_repeats.carried(cur.data, op.start, here, now, week, op.moves, worked_out=op.moves_earlier)
            meeting_prep.carry_notes(tx, w, ctx.cfg, cur, op.start, now, op.moves)
        tx.update("event", op.id, moved, w, read_version=cur.version)
        made("event", op.id)
        for action_id in follow_event(tx, op.id, w, ctx.cfg):
            made("action", action_id)
    elif isinstance(op, EventCancelOp):
        cur = tx.get("event", op.id)
        why = " ".join(op.evidence.quote.split())[:300]
        tx.update("event", op.id, {"cancelled": True, "called_off_why": why}, w, read_version=cur.version)
        made("event", op.id)
        for action_id in called_off.sync(tx, op.id, w, ctx.cfg):
            made("action", action_id)
    elif isinstance(op, SeriesAddOp):
        ev = {"source": w.evidence["source"] or source or "note", "quote": op.evidence.quote}
        data = {
            "title": op.title,
            "project": op.project or _input_project(tx, ctx.inputs.request, source),
            "repeats": " ".join(op.repeats.split()) if op.repeats else None,
            "source": source,
            "evidence": ev,
            "trust": trust,
        }
        made_series = tx.create("series", data, w)
        made("series", made_series.id)
        for entry in op.events:
            cur = tx.get("event", entry)
            tx.update("event", entry, {"series": made_series.id}, w, read_version=cur.version)
            made("event", entry)
    elif isinstance(op, SeriesLinkOp):
        cur = tx.get("event", op.event)
        tx.update("event", op.event, {"series": op.series}, w, read_version=cur.version)
        made("event", op.event)
    elif isinstance(op, AgendaAddOp):
        by = ctx.people.pm if _persons_own(tx, ctx) else None
        made(*agenda_module.add(tx, op, w, by=by, at=ctx.store.clock()))
    elif isinstance(op, RecordSetOp):
        cur = tx.get(op.kind, op.id)
        value = op.value
        if op.kind == "project" and op.field == "organization":
            value = _resolve_org(tx, ctx, w, value, sides.side_of_project(tx, ctx.cfg, op.id))
        if op.kind == "person" and op.field == "org":
            from engine import organizations

            held = sides.person_sides(tx, ctx.cfg, cur.data)
            own = held[0] if len(held) == 1 else _single_side(_item_sides(tx, ctx, op))
            value = _resolve_org(
                tx, ctx, w, value, own, frozenset(organizations.domains_of_person(tx, ctx.cfg, op.id))
            )  # the assistant names an organization; people refer to it by id
        if op.kind == "person" and op.field == "relation":
            held = " ".join(str(cur.data.get("relation") or "").split()).casefold()
            if held and held == " ".join(str(value or "").split()).casefold():
                # The person's own setup already says it: it is used, and nothing is recorded that says the same.
                made(op.kind, op.id)
                return touched, None
        if (
            w.actor != "pm"
            and model_for(op.kind).needs_person(op.field, value)
            and not _set_for_the_person(tx, ctx, op, cur)
        ):
            raise NeedsPerson(f"only you can set {op.field} on a {op.kind}")
        changes = {op.field: value}
        if op.kind == "action":
            changes = _without_guess(cur, changes)
            if op.field == "due" and value != cur.data.get("due"):
                changes = called_off.own_day(cur.data, changes, _persons_own(tx, ctx))
                given = date.fromisoformat(str(value)) if value else None
                changes = _hold_to_its_day(tx, ctx, op, cur.data, changes, given)
        if op.kind == "person" and op.field in ("side", "sides"):
            changes = sides.person_write(tx, ctx.cfg, changes)[0]  # `side` and `sides` are kept in step
        if op.kind == "person":
            from engine import person_memberships

            try:  # a side's own fields land on that side's membership: the side of the work the change comes from
                changes = person_memberships.routed(dict(cur.data), changes, _single_side(_item_sides(tx, ctx, op)))
            except person_memberships.MembershipProblem as problem:
                raise StoreError(str(problem)) from None
        if op.field == "series" and value is not None and cur.data.get("event") is None:
            changes["event"] = series_module.placement(tx, None, value, today, zone(ctx.cfg))
        tx.update(op.kind, op.id, changes, w, read_version=cur.version)
        if op.field == "name":
            from engine.organizations import keep_names_together

            keep_names_together(tx, ctx.cfg, op.kind, op.id, cur.data.get("name"), value, w)
        made(op.kind, op.id)
    elif isinstance(op, ProjectRoleOp):
        cur = tx.get("project", op.project)
        who = ctx.people.resolve(op.person).person
        roles = [r for r in cur.data.get("roles", []) if r.get("person") != who]
        tx.update(
            "project", op.project, {"roles": [*roles, {"person": who, "role": op.role}]}, w, read_version=cur.version
        )
        made("project", op.project)
    elif isinstance(op, RecordLogOp):
        cur = tx.get("project", op.project)
        log = [*cur.data.get("log", []), {"on": today.isoformat(), "text": op.text}]
        tx.update("project", op.project, {"log": log}, w, read_version=cur.version)
        made("project", op.project)
    elif isinstance(op, ActionAddOp):
        op, kept = _keep_correspondents(tx, op, ctx, w)
        for kept_kind, kept_id in kept:
            made(kept_kind, kept_id)
        # A name nobody could place is left out: the to-do is made with that part open, and a question asks who it is.
        owners = [{"person": p} for n in op.owners if (p := ctx.people.resolve(n).person) is not None]
        if (
            not op.owners
            and ctx.people.pm
            and (_on_personal(tx, ctx.cfg, op.project) or ctx.actor == "pm" or _from_pm(tx, ctx))
        ):
            # On Personal, or in the person's own note, an action that names nobody is the person's own.
            owners = [{"person": ctx.people.pm}]
        ev = {"source": w.evidence["source"] or source or "note", "quote": op.evidence.quote}
        named = bool((op.waiting_for or "").strip()) or op.due_at_event
        due, check = _due(tx, ctx, source, op.due_words, op.due, settled=named)
        # A day nothing in the input says is the assistant's own reckoning: kept, and marked for the person to check.
        # One already past that the message doesn't give in any words is left out: it would make a new to-do late from
        # the start. "Due yesterday" gives it, though the rules read no day in it, and stays to be checked.
        own = due is not None and (due_unstated(op, ctx) or (check and not _words_give_a_day(tx, ctx, source, op)))
        due, check = (None, False) if own and due < today and not _tells_of_the_day(op, ctx) else (due, check or own)
        if due is None and not own and ctx.actor != "pm":
            # The same bill's last day, for the person to check: the message only said that the bill is there.
            due = bill_days.as_last_time(tx, ctx, op, source, _item_sides(tx, ctx, op), today)
            check = due is not None or check
        placed = series_module.placement(tx, op.event, op.series, today, zone(ctx.cfg))
        due_event = placed if op.due_at_event and placed else None
        if due_event:
            due, check = _event_day(tx, due_event, ctx.cfg), False
        again = _owed_again(tx, ctx) if op.reply_owed else None
        if again is not None:
            _bring_back(tx, again, op, ctx, w, due, check)
            made("action", again.id)
            return touched, None
        if op.reply_owed and reply_ended.act_of(tx, tx.get("source", source) if source else None) is not None:
            raise StoreError("the reply owed for that message is open already, or the person has settled it")
        same = _identical_open(tx, op, source, due, ctx)
        if same is not None:
            urgent = _cant_wait(tx, ctx, op, owners, source, None) if not same.data.get("cant_wait") else None
            _merge_promise(tx, same, op, ctx, w, due, check, ev, today, source, urgent)
            made("action", same.id)
            return touched, None
        said = ctx.people.resolve(op.said_by) if op.said_by else None
        data = {
            "text": op.text,
            "owners": owners,
            "due": due.isoformat() if due else None,
            "due_words": " ".join(op.due_words.split()) if op.due_words else None,
            "due_check": check,
            "promised_to": [p for n in op.promised_to if (p := ctx.people.resolve(n).person) is not None],
            "basis": op.basis,
            "said_by": said.person if said is not None and said.status == "ok" else None,
            "due_event": due_event,
            "cant_wait": _cant_wait(tx, ctx, op, owners, source, said.person if said and said.status == "ok" else None),
            "due_by_person": due is not None and _day_is_theirs(tx, ctx, op),
            "on_hold": {
                "waiting_for": " ".join(op.waiting_for.split()),
                "since": today.isoformat(),
                **_hold_source(ctx),
            }
            if op.waiting_for and op.waiting_for.strip()
            else None,
            "project": op.project,
            "filed_by": _filed_by(op),
            "draft_offer": draft_offer.stored(ctx, op),
            "event": placed,
            "series": op.series,
            "source": source,
            "evidence": ev,
            "status": "open" if owners else "held",
            **_drafted(tx, op),
            "reply_owed": op.reply_owed,
            "replies_to": source if op.reply_owed else None,
            "asker": _asker_of_input(ctx) if op.reply_owed else None,
        }
        if op.asked and owners and (sent := correspondents.sent_day(ctx)):
            data |= {"asked_by_mail": True, "told": {owners[0]["person"]: sent}}
        action = tx.create("action", data, w)
        made("action", action.id)
        if not owners and not op.owners:
            q = _owner_question(tx, w, ctx, action.id, action.data)
            made("question", q)
            return touched, q
    elif isinstance(op, ActionCloseOp):
        cur = tx.get("action", op.id)
        credit = {
            "status": "done",
            "done_by": [o["person"] for o in cur.data.get("owners", [])],
            "reported_by": _reporter(ctx),
        }
        tx.update("action", op.id, credit, w, read_version=cur.version)
        made("action", op.id)
        _end_questions(tx, ctx, op.id, w, made, done=True, next_one=_next_occurrence(tx, ctx, cur, w, made))
    elif isinstance(op, ActionHoldOp):
        cur = tx.get("action", op.id)
        hold = {"waiting_for": " ".join(op.waiting_for.split()), "since": today.isoformat(), **_hold_source(ctx)}
        if op.on:
            hold["on"] = op.on
        if op.until:
            hold["until"] = hold_ends(op.until, zone(ctx.cfg))
        tx.update("action", op.id, {"on_hold": hold}, w, read_version=cur.version)
        made("action", op.id)
    elif isinstance(op, ActionUnholdOp):
        cur = tx.get("action", op.id)
        changes = {"on_hold": None}
        if op.due_words or op.due:
            # Taking it off hold with its new date is one step.
            due, check = _due(tx, ctx, source, op.due_words, op.due)
            words = " ".join(op.due_words.split()) if op.due_words else None
            changes |= {"due": due.isoformat() if due else None, "due_words": words, "due_check": check}
            changes = called_off.own_day(cur.data, changes, _persons_own(tx, ctx))
        tx.update("action", op.id, changes, w, read_version=cur.version)
        made("action", op.id)
    elif isinstance(op, ActionOwnersOp):
        cur = tx.get("action", op.id)
        owners = [{"person": ctx.people.resolve(n).person} for n in op.owners]
        _record_owner_correction(tx, ctx, cur, owners, op)
        changes: dict[str, Any] = {"owners": owners}
        if cur.data.get("by_kind"):
            changes["by_kind"] = None  # owners given now are no longer a guess from what was learned
        if cur.data["status"] == "held":
            changes["status"] = "open"  # it waited for an owner: now it has one
        tx.update("action", op.id, changes, w, read_version=cur.version)
        made("action", op.id)
        for q in tx.find("question", {"status": "open"}):
            resolves = q.data.get("resolves") or {}
            if resolves.get("kind") == "owner" and resolves.get("action") == op.id:
                answer = ", ".join(ctx.people.name(o["person"]) for o in owners)
                tx.update("question", q.id, {"status": "answered", "answer": answer}, w, read_version=q.version)
                made("question", q.id)
            elif resolves.get("kind") == "held-op" and op.id in (resolves.get("actions") or []):
                # The person said who owes it without the question, so it no longer asks for this to-do.
                rest = [a for a in resolves["actions"] if a != op.id]
                done = not rest and not held_on(tx, q)
                closed = {"status": "answered", "answer": ", ".join(ctx.people.name(o["person"]) for o in owners)}
                asks = {"resolves": {**resolves, "actions": rest}}
                tx.update("question", q.id, {**asks, **(closed if done else {})}, w, read_version=q.version)
                made("question", q.id)
    elif isinstance(op, ActionDropOp):
        cur = tx.get("action", op.id)
        reason = " ".join(op.reason.split())
        ended = {"status": "dropped", "dropped_reason": reason}
        write_worded(tx, "action", op.id, ended, w, _names_a_stranger(tx, ctx.merging), cur.version)
        made("action", op.id)
        next_one = None
        if not (ctx.merging or op.reason == endings.PROJECT_ENDED or _project_over(tx, cur)):
            next_one = _next_occurrence(tx, ctx, cur, w, made)
        # A project's ending drops the questions filed about the project itself, each as a step of its own.
        project = cur.data.get("project") if op.reason == endings.PROJECT_ENDED else None
        _end_questions(tx, ctx, op.id, w, made, done=False, next_one=next_one, ending=project)
        if op.event or op.series:
            # Called off because it moved into a meeting: it goes on that meeting's agenda, linked, so it isn't lost.
            moved = AgendaAddOp(event=op.event, series=op.series, action=op.id)
            by = ctx.people.pm if _persons_own(tx, ctx) else None
            made(*agenda_module.add(tx, moved, w, by=by, at=ctx.store.clock()))
        if ctx.actor == "pm" and ctx.corrections:
            # Dropping a reply the assistant said was owed says none was: its own kind of correction.
            unneeded = cur.data.get("reply_owed") and not ctx.merging
            _record_dropped(tx, ctx, "action", op.id, reason, "no_reply_needed" if unneeded else "dropped")
    elif isinstance(op, ActionRepeatOp):
        if op.id.startswith("@") or op.words is not None:
            raise StoreError("the repeat was not read before it was applied")
        cur = tx.get("action", op.id)
        # The date it stood for belongs to the repeat it had.
        changes: dict[str, Any] = {"repeat": None, "repeat_day": None}
        if op.rule is not None:
            changes["repeat"] = {"rule": op.rule, "phrase": " ".join(op.phrase.split()), "start": op.start.isoformat()}
            if cur.data.get("due") is None:
                # A repeat starts on a day: a to-do with none is due on it.
                changes |= {"due": op.start.isoformat(), "due_check": False}
                changes = called_off.own_day(cur.data, changes, _persons_own(tx, ctx))
        tx.update("action", op.id, changes, w, read_version=cur.version)
        made("action", op.id)
    elif isinstance(op, ActionMoveOp):
        cur = tx.get("action", op.id)
        due, check = _due(tx, ctx, source, op.due_words, op.due)
        words = " ".join(op.due_words.split()) if op.due_words else None
        changes = {"due": due.isoformat() if due else None, "due_words": words, "due_check": check}
        changes = called_off.own_day(cur.data, changes, _persons_own(tx, ctx))
        changes = _hold_to_its_day(tx, ctx, op, cur.data, changes, due)
        tx.update("action", op.id, changes, w, read_version=cur.version)
        made("action", op.id)
    elif isinstance(op, ActionTieOp):
        from engine import entry_ties

        cur = tx.get("action", op.id)
        tied = entry_ties.tied_fields(tx.get("event", op.event), zone(ctx.cfg))
        tx.update("action", op.id, called_off.off_the_entry(cur.data, tied), w, read_version=cur.version)
        made("action", op.id)
    elif isinstance(op, EventGuestsOp):
        cur = tx.get("event", op.id)
        said = [ctx.people.resolve(name).person for name in op.people]
        have = list(cur.data.get("people") or [])
        people = [*have, *(p for p in dict.fromkeys(said) if p and p not in have)]
        proposed = [p for p in cur.data.get("proposed_guests") or [] if p not in people]
        tx.update("event", op.id, {"people": people, "proposed_guests": proposed}, w, read_version=cur.version)
        made("event", op.id)
    elif isinstance(op, (ActionPartOp, ActionNewsOp)):
        cur = tx.get("action", op.id)
        quote = op.evidence.quote if op.evidence is not None else None
        heard = op.delivered if isinstance(op, ActionPartOp) else op.text
        entry = {
            "on": today.isoformat(),
            "text": " ".join(heard.split()),
            "quote": quote,
            "source": source,
            "delivered": isinstance(op, ActionPartOp),
            "non_answer": isinstance(op, ActionNewsOp) and op.reply,
        }
        changes: dict[str, Any] = {"news": [*cur.data.get("news", []), entry]}
        if isinstance(op, ActionPartOp):
            changes["text"] = " ".join(op.left.split())
        tx.update("action", op.id, changes, w, read_version=cur.version)
        made("action", op.id)
    elif isinstance(op, QuestionAddOp):
        to = ctx.people.resolve(op.to).person
        data = {
            "to": to,
            "title": op.title,
            "text": op.text,
            "links": [link.model_dump() for link in op.links],
            "projects": [op.project] if op.project else [],
            "filed_by": _filed_by(op),
            "event": series_module.placement(tx, op.event, op.series, today, zone(ctx.cfg)),
            "series": op.series,
            "kind": op.kind,
            "source": source,
            "matters_for": " ".join(op.matters_for.split()) if op.matters_for else None,
            "asker": _asker(ctx, op.asker, to),
            "key": question_key(to, op.title),
            "would_change": op.would_change.model_dump(exclude_none=True) if op.would_change else None,
        }
        if op.term:
            from engine import new_terms

            asked_on = new_terms.day_of(tx, ctx.cfg, ctx.inputs.request)
            data["resolves"] = new_terms.resolves_for(op.term, source, ctx.inputs.request, asked_on)
        # A question a run writes keeps its run's provenance, copied from its request, as an act does (design 6.12).
        data.update(act_sides.state_of_question(tx, ctx, data["projects"], source))
        made("question", tx.create("question", data, w).id)
    elif isinstance(op, QuestionDoneOp):
        cur = tx.get("question", op.id)
        tx.update("question", op.id, {"status": "answered", "answer": op.answer}, w, read_version=cur.version)
        made("question", op.id)
        projects = cur.data.get("projects") or [None]
        ev = {"source": w.evidence["source"] or source or "note", "quote": op.evidence.quote}
        from engine.facts import received_on

        # A close that rests on a part the person pointed at names that saved input as the fact's source.
        quoted = ev["source"] if ev["source"] in {part for part, _ in ctx.inputs.parts} else source
        as_of = received_on(tx, ctx.inputs.request, source, zone(ctx.cfg))
        fact = tx.create(
            "fact",
            {
                "text": f"{side_words.title_for_its_side(tx, ctx.cfg, cur)} {op.answer}".strip(),
                "project": projects[0],
                "source": quoted,
                "evidence": ev,
                "trust": trust,
                "as_of": as_of.isoformat() if as_of else None,
            },
            w,
        )
        made("fact", fact.id)
    elif isinstance(op, PersonAddOp):
        from engine import person_look

        work_side = _single_side(_item_sides(tx, ctx, op))
        org = _resolve_org(tx, ctx, w, op.org, work_side)
        data = {
            "full_name": op.full_name,
            "role": op.role,
            "org": org,
            "aliases": op.aliases,
            # The spelling is verified when the person gave it: their own change or their own note.
            "name_verified": ctx.actor == "pm" or (_from_pm(tx, ctx) and trust == "trusted"),
        }
        if op.first_name:
            data["first_name"] = " ".join(op.first_name.split())
        if op.not_same_as and w.actor == "pm":
            data["not_same_as"] = op.not_same_as
        if _named_by_outside(ctx) and (reach := _where_written(ctx, op.full_name)):
            data["how_to_reach"] = reach
        if _named_by_outside(ctx):
            data["added_after"] = _written_by_person(ctx, next(iter(next(iter(reach.values()), [])), ""))
        if work_side is not None and not provenance.group_is_elsewhere(tx, ctx.cfg, org, work_side):
            # Work on exactly one side names the people of that side. Work on several, or on none, says nothing, and so
            # does work that puts them in a business kept on another side.
            data |= sides.person_write(tx, ctx.cfg, {"sides": [work_side]})[0]
        address = next(iter(next(iter(data.get("how_to_reach", {}).values()), [])), "")
        waiting = person_look.nameless(tx, address) if address else None
        if waiting is None:
            new_person = tx.create("person", data, w).id
        else:
            new_person = waiting.id
            tx.update("person", waiting.id, {**data, "unlisted": False}, w, read_version=waiting.version)
        made("person", new_person)
        # The steps after this one in the same answer name the person by name: the directory knows them now.
        ctx.people.add(new_person, data)
    elif isinstance(op, PersonStanceOp):
        from engine import person_memberships

        found = tx.get("person", op.id)
        if found is None:
            raise StoreError(f"there is no person {op.id}")
        try:
            target = person_memberships.stance_target(dict(found.data), op.side)
            changes = (
                person_memberships.changed(dict(found.data), target, {"stance": op.stance})
                if target
                else {"stance": op.stance}
            )
        except person_memberships.MembershipProblem as problem:
            raise StoreError(str(problem)) from None
        tx.update("person", op.id, changes, w, read_version=found.version)
        made("person", op.id)
    elif isinstance(op, PersonJoinOp | PersonMembershipOp | PersonLeaveOp):
        from engine import person_memberships
        from engine import sides as side_rules

        found = tx.get("person", op.id)
        if found is None:
            raise StoreError(f"there is no person {op.id}")
        if found.data.get("forgotten_on"):
            raise StoreError("a forgotten person can't be changed")
        data = dict(found.data)
        if not isinstance(op, PersonLeaveOp) and (
            why := person_memberships.dates_problem(op.side, op.fields, side_rules.personal_project(tx, ctx.cfg))
        ):
            raise StoreError(why)
        try:
            if isinstance(op, PersonJoinOp):
                changes = person_memberships.joined(data, op.side, op.fields, side_rules.side_ids(tx, ctx.cfg))
            elif isinstance(op, PersonMembershipOp):
                if op.read_version is not None:
                    # The memberships are one field of the record: what someone changed there on another side, or in
                    # another part of this one, is kept, and only the same part changed since is refused.
                    seen = tx.value_at("person", op.id, "memberships", op.read_version)
                    if clash := person_memberships.clashes(seen, data.get("memberships"), op.side, op.fields):
                        raise ConflictError("person", op.id, clash)
                changes = person_memberships.changed(data, op.side, op.fields)
            else:
                changes = person_memberships.left(data, op.side)
        except person_memberships.MembershipProblem as problem:
            raise StoreError(str(problem)) from None
        except ValueError as problem:
            raise StoreError(f"that isn't a valid membership: {problem}") from None
        if "sides" in changes:
            changes, why = side_rules.person_write(tx, ctx.cfg, changes)
            if why:
                raise StoreError(why)
        tx.update("person", op.id, changes, w, read_version=found.version)
        made("person", op.id)
    elif isinstance(op, PersonFactsSideOp):
        found = tx.get("person", op.id)
        if found is None:
            raise StoreError(f"there is no person {op.id}")
        if why := person_facts.problem(tx, ctx.cfg, found.data, op.side):
            raise StoreError(why)
        from engine.person_memberships import placed

        changes = (placed(dict(found.data), op.side) if op.side else None) or {"facts_side": op.side}
        tx.update("person", op.id, changes, w, read_version=found.version)
        made("person", op.id)
    elif isinstance(op, PersonAwayOp):
        found = tx.get("person", op.person)
        if found is None:
            raise StoreError(f"there is no person {op.person}")
        period = {"start": op.start.isoformat(), "end": op.end.isoformat() if op.end else None, "label": op.label}
        if op.open:
            period["open"] = True
        away = list(found.data.get("away") or [])
        # A return date for a period noted with none replaces it: the same first day, now with its last day.
        returned = [a for a in away if a.get("open") and str(a["start"]) == period["start"] and not op.open]
        if returned:
            kept = returned[0]
            away = [a for a in away if a is not kept]
            period["label"] = period["label"] or kept.get("label")
        key = (period["start"], period["end"], bool(period.get("open")))
        if returned or not any((a["start"], a.get("end"), bool(a.get("open"))) == key for a in away):
            away.append(period)
            tx.update("person", op.person, {"away": away}, w, read_version=found.version)
            made("person", op.person)
    elif isinstance(op, WeekReadOp):
        from engine import week_ahead

        for ref in week_ahead.apply(tx, op, ctx, w):
            made(ref["kind"], ref["id"])
    elif isinstance(op, WeekGoalsOp):
        from engine import week_goals

        for ref in week_goals.apply(tx, op, ctx, w):
            made(ref["kind"], ref["id"])
    elif isinstance(op, QuestionKeepOpenOp):
        for ref in answer_pointed.apply(tx, op, ctx, w):
            made(ref["kind"], ref["id"])
    elif isinstance(op, RequestNeedsSideOp):
        for ref in side_needed.apply(tx, op, ctx, w):
            made(ref["kind"], ref["id"])
    elif isinstance(op, QuestionAllowSidesOp):
        for ref in act_sides.allow_question(tx, op, ctx, w):
            made(ref["kind"], ref["id"])
    elif isinstance(op, ActionCreateDraftOp):
        for ref in draft_offer.create(tx, op, ctx, w):
            made(ref["kind"], ref["id"])
    elif isinstance(op, ActionDeclineDraftOp):
        for ref in draft_offer.decline(tx, op, ctx, w):
            made(ref["kind"], ref["id"])
    elif isinstance(op, RequestPickSideOp):
        for ref in side_needed.pick(tx, op, ctx, w):
            made(ref["kind"], ref["id"])
    elif isinstance(op, AreaOfferOp):
        from engine import area_offers

        for ref in area_offers.apply(tx, op, ctx, w):
            made(ref["kind"], ref["id"])
    elif isinstance(op, PersonKeepOfferOp):
        from engine import person_look

        for ref in person_look.apply_keep(tx, op, ctx, w):
            made(ref["kind"], ref["id"])
    elif isinstance(op, PersonOfferOp):
        from engine import person_look

        for ref in person_look.apply(tx, op, ctx, w):
            made(ref["kind"], ref["id"])
    elif isinstance(op, AwayReadOp):
        from engine import absence

        if absence.apply(tx, op, w):
            made("person", op.person)
    elif isinstance(op, PersonContactOp):
        found = tx.get("person", op.person)
        kind = contact_kind(ctx.cfg, op.kind)
        if found is None or kind is None:
            raise StoreError(contact_problem(tx, ctx.cfg, op) or "that contact detail can't be set")
        reach = with_value(found.data.get("how_to_reach"), kind, op.value)
        if reach != reach_lists(found.data.get("how_to_reach")):
            tx.update("person", op.person, {"how_to_reach": reach}, w, read_version=found.version)
            made("person", op.person)
    return touched, None


def _asker(ctx: Context, name: str | None, to: str) -> str | None:
    """The person who asked a question, when the input names one known person other than who it is for; never
    guessed."""
    if not (name or "").strip():
        return None
    found = ctx.people.resolve(name)
    return found.person if found.status == "ok" and found.person != to else None


def _paid(ctx: Context, view: Any) -> receipts.Paid | None:
    """What an input that isn't the person's own words says, in its title or its new text, was paid
    (`engine/receipts.py`)."""
    if origin_of(ctx).get("task") != "notes" or _persons_own(view, ctx) or not ctx.inputs.raw_input.strip():
        return None
    source = view.get("source", ctx.inputs.source) if ctx.inputs.source else None
    title = str(source.data.get("title") or "") if source is not None else ""
    return receipts.read(ctx.cfg, title, _new_text(ctx))


def _new_text(ctx: Context) -> str:
    """What an input says itself: without its header lines and the messages quoted below it."""
    from engine.reply_split import split_message

    head = reply_lines.leading_headers(ctx.inputs.raw_input)
    return split_message(head[1] if head else ctx.inputs.raw_input).new


def _found_dates(ctx: Context, view: Any, ops: list[OpModel]) -> list[OpModel]:
    """The dated facts the rules find in an input the assistant read, for the dates its answer lacks
    (`engine/dated_scan.py`): only for the extraction of an input that isn't the person's own words, never for mail the
    assistant's sorting or the person said is an automated notice. Each carries the group that holds it for the
    person's yes."""
    if origin_of(ctx).get("task") != "notes" or _persons_own(view, ctx) or not ctx.inputs.raw_input.strip():
        return []
    if _said_notice(ctx):
        return []
    text = _new_text(ctx)
    today = local_day(datetime.fromisoformat(ctx.store.clock()), zone(ctx.cfg))
    return list(dated_scan.proposals(ctx.cfg, view, text, ctx.inputs.source, ops, today))


def _project_over(tx: Tx, action: Any) -> bool:
    """Whether the project of this to-do has ended: nothing of it comes round again."""
    return bool(action.data.get("project")) and endings.project_ended(tx, action.data["project"])


def _next_occurrence(tx: Tx, ctx: Context, ended: Any, w: WriteContext, made: Any) -> str | None:
    """When an action that repeats ends, its next occurrence is made in the same change, so Undo takes both back.
    Returns its id, if one was made."""
    from engine import repeats

    if not ended.data.get("repeat"):
        return None
    found = repeats.make_next(tx, ended, w, repeats.local_today(ctx.store, ctx.cfg), zone(ctx.cfg))
    if found:
        made("action", found)
    return found


def _end_questions(
    tx: Tx,
    ctx: Context,
    action_id: str,
    w: WriteContext,
    made: Any,
    *,
    done: bool,
    next_one: str | None = None,
    ending: str | None = None,
) -> None:
    """Close the questions about a to-do this change ended, or pass them on (`ended_questions.end`), as part of the same
    step. The ones the change settles itself are left to that step, and so are the ones filed about the project
    `ending`."""
    skip = set(ctx.asked_here)
    if ending is not None:
        for status in ("open", "sent"):
            asked = tx.find("question", {"status": status})
            skip |= {q.id for q in asked if ending in (q.data.get("projects") or [])}
    for qid in ended_questions.end(tx, action_id, w, done=done, merged_into=ctx.merging, next_one=next_one, skip=skip):
        made("question", qid)


@dataclass(frozen=True)
class DueReading:
    """What the rules read in an action's due words: the day (None when they read none), whether the day was read with
    doubt, the day the input was received, and whether the words name a span of days ("next week") rather than one day.
    Only a reading to compare with the assistant's own, never an answer."""

    day: date | None
    doubtful: bool
    received: date
    span: bool = False


def _read_due(tx: Tx, ctx: Context, source: str | None, words: str | None) -> DueReading | None:
    """The rules' reading of due words (`engine/due_phrases.py`, with the language settings' own words) against when
    the input was received, or None when there are no words or the workspace's language isn't one the rules read."""
    from engine.clock import is_clock_12
    from engine.due_phrases import load_holidays, resolve

    language = (ctx.cfg.workspace.language or "en-US").replace("_", "-")
    if not (words or "").strip() or not language.lower().startswith("en"):
        return None
    locale = "en_US" if language.lower().startswith("en-us") else "en_GB"
    if normalize(words) in normalize(ctx.inputs.note) and normalize(words) not in normalize(ctx.inputs.raw_input):
        source = None  # only the note beside the input says it, so it counts from when the note was typed
    received, where = _received_at(tx, ctx, source), zone(ctx.cfg)
    saved = tx.get("source", source) if source else None
    sent = saved.data.get("sent_at") if saved is not None else None
    if sent:
        # A message's "tomorrow" is the day after it was sent, where its sender was.
        received = datetime.fromisoformat(str(sent))
        where = received.tzinfo or where
    settings = ctx.cfg.language
    found = resolve(
        words,
        received,
        where,
        locale=locale,
        lead_words=language_words(settings, "due_lead_words"),
        before_words=language_words(settings, "due_before_words"),
        span_words=language_words(settings, "due_span_words"),
        ordinal_suffixes=language_words(settings, "due_ordinal_suffixes"),
        phrase_words=language_words(settings, "due_phrase_words"),
        number_words=language_words(settings, "due_number_words"),
        time_zones=language_words(settings, "time_zone_abbreviations"),
        sender_zone=zone(ctx.cfg),
        holidays=load_holidays(settings.holiday_calendar or language),
        clock_12=is_clock_12(ctx.cfg),
    )
    # One day read with doubt ("next Friday", a year-less date far ahead) is checked; a range is due at its end.
    doubtful = not found.exact and not found.day_sure and found.start == found.end
    span = found.start is not None and found.end is not None and found.start != found.end
    return DueReading(found.end or found.start, doubtful, received.astimezone(where).date(), span)


def _due(
    tx: Tx,
    ctx: Context,
    source: str | None,
    words: str | None,
    given: date | None,
    *,
    settled: bool = False,
) -> tuple[date | None, bool]:
    """An action's due date and whether the person should check it. The assistant's date stands, whatever the rules
    read in the words (`_read_due`): where their reading differs (another day, a day where the assistant gave none, no
    day for words that wait for something while the assistant gave one) the date is kept and marked for the person to
    check; the lint `due-reading-differs` has already asked the assistant once. A day the rules read with doubt is
    marked even when it is the assistant's. `settled` is true when the op itself names what the words wait for. Without
    words, or in a language the rules don't read, the given date stands as it is."""
    reading = _read_due(tx, ctx, source, words)
    if reading is None:
        return given, False
    if reading.day is None:
        if _vague(ctx, words):
            return None, False  # "shortly" names no day, so none is made of it; the words stay on the to-do
        # Words the rules can't read as a day: a date the assistant gave is kept for the person to check, unless the
        # op itself names the condition the words wait for.
        return given, given is not None and not settled
    if given is None:
        return None, False
    return given, reading.doubtful or reading.day != given


def _vague(ctx: Context, words: str | None) -> bool:
    """Whether due words say no more than that it is some time from now ("shortly", "soon")."""
    said = normalize(words or "").strip(" .,!;:").casefold()
    return said in {normalize(w).casefold() for w in language_words(ctx.cfg.language, "due_vague_words")}


def _tells_of_the_day(op: ActionAddOp, ctx: Context) -> bool:
    """Whether the message says something of the day a to-do is due: with due words, any that don't just wait for
    something to happen ("once the keys arrive") or say that it is some time from now; without, the day itself stands
    somewhere in the message, not only in the words quoted."""
    from engine.dated_facts import states_the_day
    from engine.due_phrases import is_condition

    if words := (op.due_words or "").strip():
        return not (_vague(ctx, words) or is_condition(words, language_words(ctx.cfg.language, "due_hold_words")))
    return any(
        states_the_day(ctx.cfg, text, op.due) or _states_day_without_year(ctx, text, op.due)
        for text in ctx.inputs.texts()
    )


def _words_give_a_day(tx: Tx, ctx: Context, source: str | None, op: ActionAddOp) -> bool:
    """Whether a new to-do's due words name a day the rules can read."""
    reading = _read_due(tx, ctx, source, op.due_words)
    return reading is not None and reading.day is not None


def _condition(
    tx: Tx, ctx: Context, source: str | None, words: str, today: date, sides_of: frozenset[str] | None = None
) -> tuple[str | None, str | None]:
    """What due words the rules can't read as a date still say (design 6.33, the language settings): `hold` for words
    that wait for something to happen ("once the keys arrive"), `event` with the entry's id for "before <an entry
    still ahead>" when the words name exactly one, `open` for the rest of the condition words (and for a "before" that
    names no known entry, or several), and none for words that aren't a condition."""
    from engine.due_phrases import after_marker, is_condition, named_entry

    settings = ctx.cfg.language
    language = (ctx.cfg.workspace.language or "en-US").replace("_", "-")
    if not language.lower().startswith("en") or not is_condition(
        words, language_words(settings, "due_condition_words")
    ):
        return None, None
    if is_condition(words, language_words(settings, "due_hold_words")):
        from engine import entry_ties

        # "after Thursday's meeting": a step on the calendar the to-do may follow, for the assistant to tie or not.
        step = entry_ties.followed(tx, ctx.cfg, words, today.isoformat(), sides_of)
        return ("event", step.id) if step is not None else ("hold", None)
    named = after_marker(words, language_words(settings, "due_before_words"))
    if named:
        found = named_entry(
            tx.list("event"),
            named,
            today.isoformat(),
            zone(ctx.cfg),
            provenance.kept_to(tx, ctx.cfg, sides_of, "event"),
        )
        if found is not None:
            return "event", found.id
    return "open", None


def _received_at(tx: Tx, ctx: Context, source: str | None) -> datetime:
    """When the input was received: its source's time, else when its request was made, else now."""
    saved = tx.get("source", source) if source else None
    request = tx.get("request", ctx.inputs.request) if ctx.inputs.request else None
    for stored, key in ((saved, "received_at"), (request, "created_at")):
        value = stored.data.get(key) if stored is not None else None
        if value:
            stamp = datetime.fromisoformat(str(value))
            return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=UTC)
    return datetime.now(UTC)


def _made_by(tx: Tx, kind: str, record_id: str) -> tuple[str | None, str | None]:
    """The changeset that made a record, and the AI run that wrote that changeset; each None when there isn't one."""
    first = next(iter(tx.ledger(kind=kind, record_id=record_id)), None)
    changeset = first["changeset"] if first is not None else None
    made = tx.get("changeset", changeset) if changeset else None
    return changeset, (made.data.get("run") if made is not None else None)


def _correct_question(tx: Tx, op: OpModel, ctx: Context, w: WriteContext) -> list[dict[str, Any]]:
    """The person's correction of a question: reword it, ask someone else, drop it with a reason, or mark it as sent.
    Reword, reroute and drop each record a signal naming the question and the changeset and run that made it. The
    signal is written apart from the change, so Undo puts the question back and leaves the signal as it was."""
    cur = tx.get("question", op.id)  # type: ignore[attr-defined]
    qid = cur.id
    changeset, run = _made_by(tx, "question", qid)
    people = ctx.people
    kind: str | None = None
    refs = [qid]
    note: str | None = None
    read = cur.version
    if isinstance(op, QuestionUpdateOp):
        read = op.read_version or cur.version
        changes = {k: v for k, v in (("title", op.title), ("text", op.text)) if v is not None}
        kind = "reworded"
        note = "\n".join(f"{k}: was {cur.data.get(k) or ''!r}, now {v!r}" for k, v in changes.items())
        if cur.data["status"] == "answered":
            # The answer being judged didn't settle it: the question stays open, reworded, and holds no answer.
            changes |= {"status": "open", "answer": None, "kept_open_by": None}
    elif isinstance(op, QuestionMoveOp):
        person = people.resolve(op.to).person
        changes = {"to": person}
        if cur.data["status"] == "sent":
            changes |= {"status": "open", "sent_at": None}  # it hasn't gone to the new person yet
        kind = "routed"
        refs = [*([changeset] if changeset else []), qid, person]
        note = f"asked of {people.name(cur.data['to'])}, now of {people.name(person)}"
    elif isinstance(op, QuestionDropOp):
        changes = {"status": "dropped", "dropped_reason": " ".join(op.reason.split())}
        kind = "dropped"
        note = changes["dropped_reason"]
    elif isinstance(op, QuestionAskAgainOp):
        changes = {"status": "open", "dropped_reason": None}
    else:
        assert isinstance(op, QuestionMarkSentOp)
        when = (
            datetime(op.on.year, op.on.month, op.on.day, 12, tzinfo=UTC)
            if op.on is not None
            else datetime.fromisoformat(ctx.store.clock())
        )
        changes = {"status": "sent", "sent_at": when.isoformat()}
    tx.update("question", qid, changes, w, read_version=read)
    # A drop the assistant proposes is its own work, not a correction; only the person's own drop is one.
    if kind is not None and (kind not in ("dropped", "reworded") or ctx.actor == "pm"):
        learn.record(
            tx,
            ctx.cfg,
            {
                "kind": kind,
                "refs": refs,
                "changeset": changeset,
                "run": run,
                "note": note,
                "at": ctx.store.clock(),
            },
            WriteContext(actor="pm", trust="trusted", op=kind),
            ctx.store.clock(),
        )
    return [{"kind": "question", "id": qid}]


def action_reply_problem(view: Any, op: ActionReplyOp, now: datetime | None = None) -> str | None:
    """Why the person's approval or rewording of an action's drafted reply can't apply, or None. The action must exist
    and not be closed; approving needs a draft to approve; and a reply held on something still open waits for it."""
    found = view.get("action", op.id)
    if found is None:
        return f"there is no action {op.id}"
    if found.data["status"] in ("done", "dropped"):
        return f"action {op.id} is already {found.data['status']}"
    if op.text is None and not found.data.get("reply"):
        return f"action {op.id} has no drafted reply to approve"
    if found.data.get("reply_owed") and standing_hold(view, found.data, now=now):
        # A reply held on something still open (a decision it waits on) is approved, reworded or sent only once that
        # is settled: the hold reads the same as the lines and lists that leave it off Today.
        return "this reply waits on something still open; it can be approved once that is settled"
    return None


def _review_reply(tx: Tx, op: ActionReplyOp, ctx: Context, w: WriteContext) -> list[dict[str, Any]]:
    """The person approves an action's drafted reply or replaces it: either way it is reviewed. Rewording a draft the
    assistant wrote records a `draft_edited` signal with the text as the person used it, naming the action and the
    changeset and run that made it; writing a reply where there was none, or approving as is, corrects nothing. The
    signal is written apart from the change, so Undo puts the reply back and leaves the signal as it was."""
    cur = tx.get("action", op.id)
    draft = cur.data.get("reply")
    text = op.text.strip() if op.text is not None else draft
    reviewed = {"reply": text, "reply_reviewed": True}
    if cur.data.get("secret_left_out"):
        reviewed["secret_left_out"] = False
    tx.update("action", op.id, reviewed, w, read_version=cur.version)
    if draft and not cur.data.get("reply_reviewed") and normalize(text) != normalize(draft):
        changeset, run = _made_by(tx, "action", op.id)
        learn.record(
            tx,
            ctx.cfg,
            {
                "kind": "draft_edited",
                "refs": [op.id],
                "changeset": changeset,
                "run": run,
                "note": text,
                "at": ctx.store.clock(),
            },
            WriteContext(actor="pm", trust="trusted", op="draft_edited"),
            ctx.store.clock(),
        )
    return [{"kind": "action", "id": op.id}]


def _record_draft_correction(tx: Tx, ctx: Context, pending: Any, signal: str, note: str | None) -> None:
    """The person's own review of a draft the assistant wrote that changes it or sets it aside: a `draft_edited` signal
    with the text as they kept it, or a `dropped` one with no note (setting a draft aside gives no reason), naming the
    record the text belongs to and the changeset and run that wrote it. Taking a draft as it is corrects nothing. It is
    written apart from the change, so Undo leaves it as it was."""
    if pending is None or pending.data.get("source") != "draft" or not pending.data.get("run"):
        return
    changeset, _ = _made_by(tx, "text_version", pending.id)
    learn.record(
        tx,
        ctx.cfg,
        {
            "kind": signal,
            "refs": [pending.data["owner_id"]],
            "changeset": changeset,
            "run": pending.data["run"],
            "note": note,
            "at": ctx.store.clock(),
        },
        WriteContext(actor="pm", trust="trusted", op=signal),
        ctx.store.clock(),
    )


def _record_dropped(tx: Tx, ctx: Context, kind: str, record_id: str, reason: str, signal: str = "dropped") -> None:
    """The person's own drop of something the assistant may have made: a `dropped` signal (or the `signal` given)
    naming it and, when the assistant made it, the changeset and run. It is written apart from the change, so Undo
    leaves it as it was."""
    changeset, run = _made_by(tx, kind, record_id)
    learn.record(
        tx,
        ctx.cfg,
        {
            "kind": signal,
            "refs": [record_id],
            "changeset": changeset,
            "run": run,
            "note": reason,
            "at": ctx.store.clock(),
        },
        WriteContext(actor="pm", trust="trusted", op="dropped"),
        ctx.store.clock(),
    )


def _mark_by_kind(
    tx: Tx,
    ctx: Context,
    cs_id: str,
    index: int,
    op: OpModel,
    records: list[dict[str, Any]],
    entry_id: str,
    owed_before: list[str] | None = None,
) -> dict[str, Any] | None:
    """A step the run says it decided with what was learned only because its item is of the entry's kind of work: the
    guess is kept on the step and on the to-do it made, or the to-do it handed over (`action.owners`, with who owed it
    before, `owed_before`), with the day the entry was learned, so the row says where it came from and one click takes
    it back. An entry that isn't an active lesson or routing entry with a kind of work marks nothing."""
    kind = learn.kind_of_id(REGISTRY, entry_id)
    found = tx.get(kind, entry_id) if kind in ("lesson", "routing_entry") else None
    if found is None:
        return None
    if found.data.get("status") != "active" or not found.data.get("kind_of_work"):
        return None
    learned = found.data.get("learned_at")
    when = datetime.fromisoformat(str(learned)).date() if learned else None
    named = found.data.get("kind_of_work") or found.data.get("topic") or found.data.get("text") or ""
    mark = {"entry": entry_id, "kind_of_work": " ".join(str(named).split())[:120]}
    if when is not None:
        mark["learned_on"] = when.isoformat()
    guessed = found.data.get("person")
    if guessed and isinstance(op, ActionAddOp):
        made = [tx.get("action", r["id"]) for r in records if r.get("kind") == "action"]
        if not any(guessed in {o.get("person") for o in (m.data.get("owners") or [])} for m in made if m is not None):
            return None  # named in "by_kind" but given to someone else: nothing of the entry was applied, so no mark
    if isinstance(op, ActionOwnersOp):
        handed = tx.get("action", op.id)
        if handed is None or (guessed and guessed not in {o.get("person") for o in handed.data.get("owners") or []}):
            return None  # handed to someone other than the entry's person: nothing of the entry was applied
        if when is not None:
            tx.update(
                "action",
                op.id,
                {"by_kind": {**mark, "owners_before": list(owed_before or [])}},
                _wctx(ctx, cs_id, index, op),
                read_version=handed.version,
            )
        return mark
    if isinstance(op, ActionAddOp) and when is not None:
        # Without the guess the to-do is the user's own when their note says nothing of an owner, as it would be.
        before = [ctx.people.pm] if (ctx.actor == "pm" or _from_pm(tx, ctx)) and ctx.people.pm else []
        for ref in records:
            if ref.get("kind") == "action":
                current = tx.get("action", ref["id"])
                tx.update(
                    "action",
                    ref["id"],
                    {"by_kind": {**mark, "owners_before": before}},
                    _wctx(ctx, cs_id, index, op),
                    read_version=current.version,
                )
    return mark


def _guess_given(tx: Tx, ctx: Context, op: OpModel, records: list[dict[str, Any]]) -> str | None:
    """The guess (`knowledge.is_guess`) a to-do's owner came from when the run didn't say so: the run was given the
    entry (its knowledge log lists it), the entry names someone the to-do now names as an owner (a routing entry's
    person, a person its words or its scope name), and the input itself names nobody of them. Such a to-do is marked as
    a guess like one the run listed, so it is never an unmarked decision of a lesson the person hasn't made their
    own."""
    if not isinstance(op, ActionAddOp) or not ctx.run:
        return None
    run = tx.get("run", ctx.run)
    given = ((run.data.get("knowledge") or {}).get("given") or []) if run is not None else []
    owners = {
        o["person"]
        for ref in records
        if ref.get("kind") == "action" and (made := tx.get("action", ref["id"])) is not None
        for o in made.data.get("owners") or []
        if o.get("person") and o["person"] != ctx.people.pm
    }
    unnamed = owners - ctx.people.mentioned_in(f"{ctx.inputs.raw_input}\n{ctx.inputs.note}")
    if not unnamed:
        return None
    for entry_id in given:
        kind = learn.kind_of_id(REGISTRY, entry_id)
        found = tx.get(kind, entry_id) if kind in ("lesson", "routing_entry") else None
        if found is None or not knowledge.is_guess(found.data):
            continue
        named = {found.data.get("person"), *((found.data.get("scope") or {}).get("people") or [])}
        named |= ctx.people.mentioned_in(str(found.data.get("text") or ""))
        if unnamed & named:
            return entry_id
    return None


def _record_owner_correction(tx: Tx, ctx: Context, cur: Any, owners: list[dict[str, Any]], op: Any) -> None:
    """The person's own word that someone else owes a to-do the assistant made corrects the owners it gave: a
    `change_requested` signal with their words, naming the to-do and the change and run that made it, so what they
    taught reaches the next to-do like it. A note typed on the to-do's own row records its signal already, and a to-do
    the person made, or one that had no owner yet, corrects nothing."""
    before = sorted(o["person"] for o in cur.data.get("owners") or [])
    if not ctx.corrections or not before or before == sorted(o["person"] for o in owners):
        return
    if not (ctx.actor == "pm" or _from_pm(tx, ctx)):
        return
    request = tx.get("request", ctx.inputs.request) if ctx.inputs.request else None
    source = _source_data(tx, request) if request is not None else None
    if (source or {}).get("kind") == "note:change_requested":
        return
    first = next(iter(tx.ledger(kind="action", record_id=cur.id)), None)
    if first is None or first["actor"] != "assistant":
        return
    changeset, run = _made_by(tx, "action", cur.id)
    words = getattr(getattr(op, "evidence", None), "quote", None) or ctx.inputs.note or ""
    if (guess := cur.data.get("by_kind")) and not getattr(op, "evidence", None):
        # Taking back a guess teaches that the entry's kind of work was too wide for this item.
        words = (
            f"Not this one: {guess['entry']} was applied to {cur.data['text']!r} only because it is "
            f"{guess['kind_of_work']}, and it doesn't fit."
        )
    learn.record(
        tx,
        ctx.cfg,
        {
            "kind": "change_requested",
            "refs": [cur.id],
            "changeset": changeset,
            "run": run,
            "note": " ".join(words.split()),
            **({"pasted": True} if _note_brought(tx, ctx) else {}),
            "at": ctx.store.clock(),
        },
        WriteContext(actor="pm", trust="trusted", op="change_requested"),
        ctx.store.clock(),
    )


def _typed_note_evidence(ctx: Context, op: Any) -> bool:
    """Whether what an op quotes is in the note the person typed and nowhere in the outside content beside it."""
    return _only_in_typed_note(ctx, getattr(getattr(op, "evidence", None), "quote", None))


def _only_in_typed_note(ctx: Context, quote: str | None) -> bool:
    """Whether some words are in the note the person typed and nowhere in the content beside it: the record and what
    the packet carried with it, and the saved parts their words pointed at."""
    typed, as_input = _typed_words(ctx.store.read(), ctx)
    if not quote or not typed:
        return False
    said = normalize(quote)
    return (
        bool(said)
        and said in normalize(typed)
        and (as_input or said not in normalize(ctx.inputs.raw_input))
        and not any(said in normalize(words) for _, words in ctx.inputs.parts)
    )


#: The words an op writes into a record, by the op's field.
_WRITTEN = (
    *("text", "title", "where", "answer", "reply", "waiting_for", "matters_for", "due_words", "until", "delivered"),
    *("left", "repeats", "full_name", "summary", "term", "meaning", "guard", "observation", "notes", "phase"),
    *("look_up", "role", "org", "relation", "why_they_matter"),
)


def _rule_beside_note(view: Any, ctx: Context, op: Any) -> bool | None:
    """For a rule of a run the person started with a note that sat beside outside words: whether it is all of what they
    typed, word for word, and does no more than it says (`typed_rule.reaches`), so it is theirs and applies at once.
    None for any other op or run, which this doesn't decide; learning from a correction words its own rules and has its
    own ways."""
    if (
        not isinstance(op, RuleAddOp)
        or ctx.actor != "assistant"
        or ctx.confirmed_by_pm
        or not _note_typed_by_person(view, ctx)
        or not _outside_beside_note(ctx)
    ):
        return None
    request = view.get("request", ctx.inputs.request)
    if learn.is_learning(request.data.get("task")):
        return None
    if is_reported(_source_data(view, request)):
        return False  # the note relays what someone else said
    return typed_note.whole_message(op.text, _typed_words(view, ctx)[0]) and not typed_rule.reaches(
        view, op, _noted_record(view, ctx)
    )


def _texts_written(op: Any) -> list[str]:
    """Every text an op writes into a record: its own words, its links, a field it sets, a name and a list's values."""
    texts = [getattr(op, name, None) for name in _WRITTEN]
    texts += [part for link in getattr(op, "links", None) or [] for part in (link.label, link.url)]
    if isinstance(op, RecordSetOp) and op.field in _WRITTEN:
        texts.append(op.value)
    if isinstance(op, ProjectAddOp):
        texts.append(op.name)
    if op.op.startswith("list."):
        texts += [op.value, getattr(op, "to", None), getattr(op, "into", None)]
    return [t for t in texts if isinstance(t, str) and t.strip()]


def _worded_from_note(ctx: Context, op: Any) -> bool:
    """Whether what an op would keep is worded from the note the person typed (`typed_note.worded`): each of the texts
    it writes, a link among them. Beside outside content, an op quoting a few typed words ("ok, do that") whose text
    comes from elsewhere is not the person's own, nor one that adds, re-spells or rewords anything around the note's
    words; a rule the person spelled out is. An op with no text of its own is judged by its quote alone."""
    said = _texts_written(op)
    if not said:
        return True
    typed, language = _typed_words(ctx.store.read(), ctx)[0], ctx.cfg.language
    if isinstance(op, RoutingAddOp) and op.person and not ctx.people.mentions(typed, op.person):
        return False
    if isinstance(op, RoutingAddOp) and op.negative != typed_note.says_no(op.text, language):
        return False  # who doesn't answer something is the note's to say, as who does is
    return all(typed_note.worded(t, typed, language) for t in said)


#: The ops that add a record of the person's work, whose words say who it is from.
_NEW_WORK_OPS = (ActionAddOp, QuestionAddOp, EventAddOp, SeriesAddOp, FactOp, NoteOp)


def _from_a_calendar_note(ctx: Context, op: Any) -> bool:
    """Whether a new item of a run on a note the person typed on an entry of a connected calendar is theirs in other
    words: what it quotes is in the note, and it brings in nothing the note doesn't give (`TypedNote.brings_in`). The
    only outside words beside such a note are the entry's own; one that holds a mail's header lines is no such note."""
    view = ctx.store.read()
    return (
        isinstance(op, _NEW_WORK_OPS)
        and _beside_note(ctx) == "calendar"
        and not holds_mail_headers(_typed_words(view, ctx)[0])
        and (_evidence(op) is None or _typed_note_evidence(ctx, op))
        and not _typed_note(view, ctx).brings_in(op)
    )


def _op_trust(ctx: Context, op: Any) -> Literal["trusted", "untrusted"]:
    """How far to trust what one op writes: as the run's input, except beside a note the person typed. There, what is
    worded from anything but the note is written as outside content, so every later packet marks it; and a new item
    worded from the note alone is the person's, though the run also read a part they pointed at. On an entry of a
    connected calendar a new item may say the note in other words (`_from_a_calendar_note`)."""
    if ctx.actor != "assistant" or ctx.confirmed_by_pm or not _outside_beside_note(ctx):
        return ctx.inputs.trust
    if _rule_beside_note(ctx.store.read(), ctx, op):
        return "trusted"
    if ctx.inputs.trust == "trusted":
        return "trusted" if _worded_from_note(ctx, op) or _from_a_calendar_note(ctx, op) else "untrusted"
    saved = ctx.store.read().get("source", ctx.inputs.source) if ctx.inputs.source else None
    theirs = (
        isinstance(op, _NEW_WORK_OPS)
        and saved is not None
        and (
            saved.data.get("trust") == "trusted"
            or answer_effect.reads_again(ctx.store.read(), _request_data(ctx))  # a message and their answer about it
        )
        and (_evidence(op) is None or _typed_note_evidence(ctx, op))
        and _worded_from_note(ctx, op)
    )
    return "trusted" if theirs else "untrusted"


def _kept_trust(ctx: Context, request: Any, text: str, op: Any) -> Literal["trusted", "untrusted"]:
    """How far to trust the words a step writes when the person lets it in: as when it was proposed. The yes is theirs
    (they are the one who wrote it), and a mail's wording stays marked as outside in every later packet; what was
    worded from their own note is theirs, and so is a rule or another piece of knowledge, whose restatement the yes
    makes their own. When the words they typed can't be read here, a step of a run on a record that holds someone
    else's words stays outside."""
    if op.op in KNOWLEDGE_OPS or isinstance(op, (RuleAddOp, RuleRetireOp)):
        return "trusted"
    typed = str(request.data.get("note") or "") if request is not None else ""
    text = text or source_text(Workspace(ctx.store.path.parent), ctx.store, ctx.inputs.source)
    if not typed.strip() and not text and ctx.inputs.source and ctx.inputs.trust == "trusted":
        view = ctx.store.read()
        about = _noted_record(view, ctx)
        noted = view.get(*about) if about is not None else None
        return "untrusted" if noted is not None and _outside_words_of(view, noted) else "trusted"
    inputs = replace(ctx.inputs, raw_input=text, note=typed)
    return _op_trust(replace(ctx, inputs=inputs, actor="assistant", confirmed_by_pm=False), op)


def _only_the_noted_record(view: Any, ctx: Context, targets: dict[tuple[str, str], set[str]]) -> bool:
    """Whether an op changes only the record the person's note is about (the to-do they handed over or typed on): what
    they asked for there is theirs, whatever outside words the run also read."""
    return bool(targets) and set(targets) == {_noted_record(view, ctx)}


def _noted_record(view: Any, ctx: Context) -> tuple[str, str] | None:
    """The kind and id of the record the run's request is about, or None."""
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    about = (request.data.get("about") or {}) if request is not None else {}
    return (about["kind"], about["id"]) if about.get("kind") and about.get("id") else None


def _pasted_ends_another(view: Any, ctx: Context, op: Any) -> bool:
    """Whether an op finishes or drops another to-do than the one the person's correction is about, or ends a project
    with what is open in it, from words they pasted into that correction: left as their own, or a message somebody sent.
    Pasted words may be somebody else's, and the person was looking at one item when they put them in. An answer is also
    about the to-do its question was asked for, and notes of a meeting are about all that was said there."""
    about = _noted_record(view, ctx)
    message = _message_in_a_correction(view, ctx) and not _typed_note_evidence(ctx, op)
    if about is None or about[0] == "event" or not (_note_brought(view, ctx) or message):
        return False
    if _said_when_sent_back(view, ctx, op):
        return False
    if isinstance(op, (ActionCloseOp, ActionDropOp)):
        return about != ("action", op.id) and not _asked_for(view, ctx, about, op.id)
    return endings.ends_project(view, op) and about != ("project", op.id)


def _handed_in_drop(view: Any, ctx: Context, op: Any) -> bool:
    """Whether an op drops a to-do, or ends a project with what is open in it, from words the person handed in and
    didn't type: a message or a file somebody else wrote, or words they pasted and left as their own. One they say
    themselves beside it is done at once, and so is a to-do those words finish."""
    if not isinstance(op, ActionDropOp) and not endings.ends_project(view, op):
        return False
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    if request is None or request.data["origin"] != "pm" or request.data.get("task") != "notes":
        return False
    if request.data.get("about") or _said_when_sent_back(view, ctx, op):
        return False
    return _note_brought(view, ctx) or not (_from_pm(view, ctx) or _typed_note_evidence(ctx, op))


def _asked_for(view: Any, ctx: Context, about: tuple[str, str], action: str) -> bool:
    """Whether the run answers a question that was asked for this to-do: its answer would change it, or the question's
    words are about it and no other."""
    question = view.get(*about) if about[0] == "question" else None
    if question is None:
        return False
    data = question.data
    if action in ((data.get("resolves") or {}).get("action"), (data.get("would_change") or {}).get("record")):
        return True
    target, said = ("action", action), (data["title"], data.get("text") or "")
    return any(_reading_of(view, ctx, words, about=about).names(*target) for words in said if words)


def _said_when_sent_back(view: Any, ctx: Context, op: Any) -> bool:
    """Whether an op rests on what the person typed when they sent the work back, and not on the note they had pasted
    words into before: they have said it themselves since, so they aren't asked once more."""
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    typed = normalize((request.data.get("typed_since") or "") if request is not None else "")
    quote = normalize(getattr(getattr(op, "evidence", None), "quote", None) or "")
    if not quote or quote not in typed:
        return False
    # Work done again once more has other lines after theirs, so their passage is taken out wherever it stands.
    before, _, after = normalize(str(request.data.get("note") or "")).rpartition(normalize(f"{SENT_BACK}{typed}"))
    return quote not in before and quote not in after


def _message_in_a_correction(view: Any, ctx: Context) -> bool:
    """Whether the run reads somebody's message that the person pasted into a correction."""
    source = _source_data(view, view.get("request", ctx.inputs.request)) or {}
    return source.get("kind") == f"{NOTE_KIND}change_requested" and source.get("trust") != "trusted"


def _resumes_what_it_corrects(view: Any, ctx: Context, op: Any) -> bool:
    """Whether an op takes off hold the very to-do the person's own correction is about. Their correction often says who
    told them ("the supplier confirmed it, so stop waiting"), which makes it reported content; that the to-do no longer
    waits is still what they ask for, and it is one Undo away."""
    if not isinstance(op, ActionUnholdOp) or _noted_record(view, ctx) != ("action", op.id):
        return False
    source = _source_data(view, view.get("request", ctx.inputs.request)) or {}
    return (
        _note_typed_by_person(view, ctx)
        and source.get("kind") == f"{NOTE_KIND}change_requested"
        and source.get("trust") == "trusted"
    )


#: The steps that put something in the place of a to-do that turns out to be several.
_TAKES_ITS_PLACE = (ActionAddOp, EventAddOp)


def _splits_what_it_corrects(view: Any, ctx: Context, cs: ChangesetIn, op: Any) -> bool:
    """Whether an op drops the very to-do the person's own correction is about, in a change that puts others in its
    place. What the others are may come from messages a search found, which makes the run outside content; that this
    one is really several is what the person typed, and the op has to quote that. One thing in its place is no split,
    and a reply it owes would go with it, so those ask."""
    if not isinstance(op, ActionDropOp) or _noted_record(view, ctx) != ("action", op.id):
        return False
    whole = view.get("action", op.id)
    if whole is None or whole.data.get("reply_owed"):
        return False
    source = _source_data(view, view.get("request", ctx.inputs.request)) or {}
    return (
        source.get("kind") == f"{NOTE_KIND}change_requested"
        and source.get("trust") == "trusted"
        and _note_typed_by_person(view, ctx)
        and not _note_brought(view, ctx)
        and _typed_note_evidence(ctx, op)
        and sum(isinstance(other, _TAKES_ITS_PLACE) for other in cs.ops) > 1
    )


def _typed_words(view: Any, ctx: Context) -> tuple[str, bool]:
    """The words the person typed for this run, and whether they arrived as the run's input rather than its note. A
    note typed with an item's button is saved as the person's own trusted source and reaches the run as its input text;
    a note handed in above pasted text, or a message in a conversation, reaches it as the note."""
    if ctx.inputs.note.strip():
        return ctx.inputs.note, False
    if not _note_typed_by_person(view, ctx) or not ctx.inputs.source:
        return "", False
    saved = view.get("source", ctx.inputs.source)
    if saved is None or saved.data.get("trust") != "trusted":
        return "", False
    return ctx.inputs.raw_input, True


def _note_typed_by_person(view: Any, ctx: Context) -> bool:
    """Whether the run's note is words the person typed: the run is one they started. A run that came in from outside
    (a mail, a forwarded input) carries no typed words of theirs, whatever its note holds."""
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    return request is not None and request.data.get("origin") == "pm"


def _outside_beside_note(ctx: Context) -> bool:
    """Whether the run carried outside content beside the note the person typed (`_beside_note`)."""
    return _beside_note(ctx) is not None


def _beside_note(ctx: Context) -> Literal["outside", "record", "calendar"] | None:
    """What outside content the run carried beside the note the person typed, or None: `outside` for text pasted
    under it, or saved parts their words pointed at; `record` for a note typed on a record that holds someone else's
    words; `calendar` for one typed on an entry of a calendar the person connected. A quote found only in the note
    doesn't make a change theirs then, since the outside words may have steered what the run proposed, and a change
    to what the person made waits for their Keep. (Endings from such a run already wait: a run with a saved source
    is never the person's own note, `_own_note_op`.) Text pasted under a note is saved as its source, and counts
    unless it was saved as the person's own words. The record the run is about counts when someone else's input made
    it or wrote any of its words, whoever keeps it, since those words are then in the packet beside the note; a
    record of the person's own words, and its history, don't. A run that is outside content for any other reason (a
    conversation whose earlier turn read an attached file or a mail, and whose earlier answers are marked as
    outside) counts too."""
    view = ctx.store.read()
    if not _typed_words(view, ctx)[0].strip():
        return None
    if ctx.inputs.parts or ctx.inputs.trust == "untrusted":
        return "outside"
    if ctx.inputs.source:
        saved = view.get("source", ctx.inputs.source)
        if saved is None or saved.data.get("trust") != "trusted":
            return "outside"
    # A run on a record someone else's mail made reads that record's words beside the note (a hand-over on it).
    about = _noted_record(view, ctx)
    found = view.get(*about) if about is not None else None
    if found is None:
        return None
    return _outside_words_of(view, found)


def _outside_words_of(view: Any, record: Any) -> Literal["record", "calendar"] | None:
    """Whose words a note typed on a record sits beside: `calendar` for an entry of a calendar the person connected,
    `record` for one someone else's input made or wrote words of, None for the person's own."""
    if kept_from_calendar(view, record):
        return "calendar"
    return "record" if not made_by_person(view, record) or _holds_outside_words(view, record) else None


def _holds_outside_words(view: Any, record: Any) -> bool:
    """Whether any words a record shows came from outside, whoever made the record: its own, those last written to one
    of its texts, or those a pause waits for."""
    if from_outside(view, record):
        return True
    held = record.data.get("on_hold") or {}
    source = view.get("source", held["source"]) if held.get("source") else None
    if source is not None and source.data.get("trust") != "trusted":
        return True
    shown = ("text", "title", "notes", "answer", "where", "name", "summary", "on_hold")
    return any(record.data.get(f) and written_from_outside(view, record, f) for f in shown)


def _own_note_op(view: Any, ctx: Context, op: Any) -> bool:
    """Whether one op of a run the person started with their own note is theirs, though the run read words from
    outside (fenced in its packet, as a mail's words on the record it is about) and so runs as outside content: the op
    quotes only what the person typed, never the outside words. A request for drafting carries no evidence; its note,
    the person's words for what to write, is what it quotes. An op that quotes the outside words, or nothing, stays
    outside, and is held or refused as before."""
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    if request is None or request.data["origin"] != "pm" or request.data.get("source"):
        return False
    if isinstance(op, WorkDraftOp):
        return _only_in_typed_note(ctx, (op.note or "").strip().rstrip(".!;:,").strip())
    return _typed_note_evidence(ctx, op)


def _describing_update_from_learning(view: Any, ctx: Context, op: Any) -> bool:
    """Whether a change to an entry of what was learned comes from learning about a correction and needs no yes
    (`learning_effects.needs_yes`): such a change applies at once, as an entry that learning adds does, and the person
    says "That's wrong" if it is (design 6.22). One that needs a yes, before or after the change, waits."""
    if getattr(op, "op", None) not in KNOWLEDGE_UPDATE_OPS or not ctx.inputs.request:
        return False
    request = view.get("request", ctx.inputs.request)
    if request is None or not learn.is_learning(request.data.get("task")):
        return False
    current = view.get(knowledge.OP_KIND[op.op], op.id)
    if current is None:
        return False
    after = {**current.data, **op.changes()}
    if learn.from_pasted(view, request.data) and learning_effects.puts_in_charge(
        current.kind, after, knowledge.names_of_people(view), knowledge.everyday_names(ctx.cfg)
    ):
        return False
    return not any(learning_effects.needs_yes(current.kind, d, corrected=True) for d in (current.data, after))


def _words_are_theirs(ctx: Context, op: Any) -> bool:
    """Whether the words of an op from the person's note are theirs: always when nothing from outside was beside it,
    else only when the op is worded from it."""
    return not _outside_beside_note(ctx) or _worded_from_note(ctx, op)


def _standing(tx: Tx, ctx: Context, op: Any = None) -> knowledge.Standing:
    """Who a knowledge op comes from, as the entry it adds records it: the person's own words or act, content they
    report or that came in, or the assistant's own generalization."""
    typed = bool(_rule_beside_note(tx, ctx, op))
    person = (
        ctx.actor == "pm"
        or ctx.confirmed_by_pm
        or typed
        or (
            (_from_pm(tx, ctx) or _own_note_op(tx, ctx, op))
            and _words_are_theirs(ctx, op)
            and not _note_brought(tx, ctx)
        )
    )
    request = tx.get("request", ctx.inputs.request) if ctx.inputs.request else None
    reported = request is not None and request.data["origin"] in ("input", "pm")
    if not person and request is not None and learn.is_learning(request.data["task"]):
        # Learning from a correction restates it in the assistant's own words, and is in use at once; the person takes
        # out what is wrong. Words they pasted may be somebody else's, so who is in charge waits.
        return knowledge.Standing(
            False,
            ctx.people.pm,
            "assistant",
            "trusted",
            None,
            request.id,
            ctx.store.clock(),
            hold_days=ctx.cfg.dispatch.knowledge.discards_hold_days,
            alike=ctx.cfg.dispatch.knowledge.discard_similarity,
            corrected=True,
            pasted=learn.from_pasted(tx, request.data),
            cfg=ctx.cfg,
        )
    if (
        not person
        and request is not None
        and request.data["origin"] == "pm"
        and not is_reported(_source_data(tx, request))
        # Who does or approves a kind of work is power: said in words they pasted, it is not theirs yet.
        and not (isinstance(op, RoutingAddOp) and _note_brought(tx, ctx))
        and _typed_note_evidence(ctx, op)
        and _words_are_theirs(ctx, op)
    ):
        # The person typed this on an item that came in from outside: their words are theirs, and
        # never marked as coming from outside; the content beside the note stays outside.
        return knowledge.Standing(
            person=False,
            pm=ctx.people.pm,
            origin="person",
            trust="trusted",
            source=ctx.inputs.source,
            request=request.id,
            now=ctx.store.clock(),
            hold_days=ctx.cfg.dispatch.knowledge.discards_hold_days,
            alike=ctx.cfg.dispatch.knowledge.discard_similarity,
            cfg=ctx.cfg,
        )
    if person:
        origin = "person"
    elif reported or ctx.inputs.source or ctx.inputs.trust == "untrusted":
        origin = "input"
    else:
        origin = "assistant"
    return knowledge.Standing(
        person=person,
        pm=ctx.people.pm,
        origin=origin,
        trust="trusted"
        if typed or (ctx.confirmed_by_pm and isinstance(op, RuleAddOp))
        else ctx.inputs.trust
        if person or not _outside_beside_note(ctx)
        else "untrusted",
        source=ctx.inputs.source,
        request=ctx.inputs.request or None,
        now=ctx.store.clock(),
        hold_days=ctx.cfg.dispatch.knowledge.discards_hold_days,
        alike=ctx.cfg.dispatch.knowledge.discard_similarity,
        # Who does a kind of work, said in words they pasted into their own note: asked about, never kept unseen.
        pasted=isinstance(op, RoutingAddOp) and _from_pm(tx, ctx) and _note_brought(tx, ctx),
        cfg=ctx.cfg,
    )


def _pm_question(
    tx: Tx,
    w: WriteContext,
    ctx: Context,
    title: str,
    kind: str,
    *,
    options: list[str],
    resolves: dict[str, Any],
    projects: list[str] | None = None,
) -> str:
    pm = ctx.people.pm
    if pm is None:
        raise StoreError("you aren't set as a person in this workspace yet, so there is no one to ask")
    data = {"to": pm, "title": title, "kind": kind, "options": options, "resolves": resolves}
    if projects:
        data["projects"] = projects
    return tx.create("question", data, w).id


def _owner_question(tx: Tx, w: WriteContext, ctx: Context, action_id: str, action: Mapping[str, Any]) -> str:
    """The question that asks who owes a to-do made with nobody named, filed where the to-do is."""
    return _pm_question(
        tx,
        w,
        ctx,
        f"Pick an owner: {action['text']}",
        "routing",
        options=[],
        resolves={"kind": "owner", "action": action_id, "changeset": w.changeset},
        projects=[action["project"]] if action.get("project") else None,
    )


def _named_sender(ctx: Context, name: str) -> str | None:
    """The address the input came from, when it was sent under this very name or is signed with it."""
    from engine import people_to_add

    if (address := people_to_add.sender_if_named(ctx.store.read(), ctx.inputs.source, name)) is not None:
        return address
    found = correspondents.writer(ctx, name)
    return found.address if found is not None else None


def _where_written(ctx: Context, name: str) -> dict[str, list[str]]:
    """The address the person has written to for this name, as a way to reach them; none when it is someone's."""
    from engine import contact_tally

    sender = _named_sender(ctx, name)
    found = contact_tally.written_to(ctx.store, ctx.cfg, name, sender)
    kind = contact_kind(ctx.cfg, "email")
    if found is None and kind is not None and sender and _vouches_for_sender(ctx, name):
        return {} if ctx.people.match_entries([sender]) else {kind: [sender]}
    if found is None or kind is None:
        return {}
    held = [ctx.store.read().get("person", p) for p in ctx.people.match_entries([found.address])]
    if any(p is not None and not waits_for_a_name(p.data) for p in held):
        return {}
    return {kind: [found.address]}


def _naming_who(op: OpModel, outcomes: Sequence[OpOutcome]) -> OpModel:
    """A to-do, a question or a change of who owes a to-do that points at a person an earlier step didn't add, naming
    them instead, so it asks who they are rather than going with that step."""
    if not isinstance(op, (ActionAddOp, ActionOwnersOp, QuestionAddOp)):
        return op
    data = op.model_dump(mode="json", exclude_none=True)
    unmade = {
        n: outcomes[n].op["full_name"]
        for n, _ in referenced(data)
        if n < len(outcomes) and outcomes[n].op.get("op") == "person.add" and outcomes[n].status != "applied"
    }
    if not unmade:
        return op
    kept = lambda n, dropped: unmade.get(n, f"$new:{'dropped:' if dropped else ''}{n}")  # noqa: E731
    return type(op).model_validate(replaced(data, kept))


def _named_as_written(op: ActionAddOp, ctx: Context) -> ActionAddOp:
    """The to-do with each person the answer chose for a name others share put back as the input writes the name, so
    who it is stays open until the person says."""

    def written(name: str) -> str:
        found = ctx.people.resolve(name)
        shared = _as_written(found.person, ctx) if found.status == "ok" else None
        return shared[0] if shared is not None else name

    names = {key: [written(n) for n in getattr(op, key)] for key in ("owners", "promised_to")}
    return op.model_copy(update=names)


def _routing_question(
    tx: Tx, op: OpModel, index: int, cs_id: str, ctx: Context, reason: str, *, action: str | None = None
) -> str:
    """The one question of a change that asks who a name is, made the first time it is needed. `action` is a to-do
    already made with that part open."""
    _, name, candidates = reason.split(":", 2)
    waiting = _open_who_is(tx, cs_id, name)
    if waiting is not None:
        if action is not None:
            asked = tx.get("question", waiting)
            resolves = {**asked.data["resolves"], "actions": [*(asked.data["resolves"].get("actions") or []), action]}
            w = WriteContext(actor="engine", trust="trusted", op=f"routing#{index}", changeset=cs_id)
            tx.update("question", waiting, {"resolves": resolves}, w, read_version=asked.version)
        return waiting
    options = [c for c in candidates.split(",") if c]
    w = WriteContext(
        actor="engine", trust="trusted", op=f"routing#{index}", changeset=cs_id, request=ctx.inputs.request
    )
    title = f"Who is “{name}”?"
    return _pm_question(
        tx,
        w,
        ctx,
        title,
        "routing",
        options=options,
        resolves={
            "kind": "held-op",
            "changeset": cs_id,
            "op": index,
            "name": name,
            **({"actions": [action]} if action is not None else {}),
        },
    )


#: What a "who is this?" question keeps as its answer when the person left the name as it is written.
NAME_LEFT = learn.NAME_LEFT
#: Why a question or a message to a name the person left as it is goes nowhere.
NOBODY_TO_GO_TO = "You left the name as it is written, so there is nobody to send it to."


def _asks_who(outcome: dict[str, Any], question: str | None) -> bool:
    """Whether a step waits for the answer to a "who is this?" question: held for it, or made with that part open."""
    if question is None or outcome.get("question") != question:
        return False
    return outcome["status"] == "held" or (outcome["status"] == "applied" and outcome["op"].get("op") == "action.add")


def _same_name(a: Any, b: Any) -> bool:
    """Whether two names as written are the same, ignoring case and surrounding space."""
    return isinstance(a, str) and isinstance(b, str) and a.strip().casefold() == b.strip().casefold()


def _open_who_is(tx: Tx, cs_id: str, name: str) -> str | None:
    """The open "who is this?" question of a changeset for this name, if one was already asked."""
    for q in tx.find("question", {"kind": "routing", "status": "open"}):
        r = q.data.get("resolves") or {}
        if r.get("kind") == "held-op" and r.get("changeset") == cs_id and _same_name(r.get("name"), name):
            return q.id
    return None


# ---- releasing held ops and answering routing questions --------------------------------------------------------------


def release(
    store: Store,
    cfg: Config,
    changeset_id: str,
    index: int,
    *,
    person: str | None = None,
    now: datetime | None = None,
    ws: Workspace | None = None,
    instead: OpModel | None = None,
    organization: str | None = None,
    business: bool = False,
    left: bool = False,
    winner_chosen: bool = False,
    answered_a_part: bool = False,
) -> None:
    """Apply a held op, optionally saying who an unresolved name is. A rule waiting because it contradicts one in force
    is applied only with `winner_chosen`, which the answer to "which one wins" passes, so two rules that contradict each
    other are never both active from a plain yes. With `business`, the name is a business and no person: it is kept as
    an organization, and the to-dos waiting on it go ahead without it. With `organization`, a step held on "is this the
    same organization?" is applied naming that one (without it, the person's yes adds another organization). With
    `left`, the name stays as it is written and nobody is added: the to-dos waiting on it go ahead without it, and a
    step that only a person can be given (a question, a message) is set aside. With `instead`, that op is applied in its
    place and written into the changeset as the op that was applied. With `ws`, the names in it are read in the context
    of the input's saved text, as they were when the changeset was made. Saying who a name is also applies every other
    op of the changeset waiting on the same question, and records one signal. With `answered_a_part`, the answer that
    lets it in was about something else than the step as a whole (which side it is on), as saying who a name is or which
    organization is meant always is."""
    now = now or datetime.now(UTC)
    cs = store.read().get("changeset", changeset_id)
    if cs is None:
        raise StoreError(f"there is no changeset {changeset_id}")
    first = cs.data["ops"][index]
    contradicts = rule_contradiction.is_held_for(first) or (
        typed_rule.is_held_for(first)
        and rule_contradiction.contradicted(store.read(), instead or RuleAddOp.model_validate(first["op"]))
    )
    if contradicts and not winner_chosen:
        raise StoreError(WINNER_WAITS)
    qid = first.get("question")
    name = (qid and _question_name(store, qid)) or None
    before = added_settles.in_now(store, changeset_id)
    if left and (qid is None or name is None):
        raise StoreError("that item isn't waiting to hear who someone is")
    if (person is not None or business or left) and qid is not None and name is not None:
        whole = {"instead": instead, "organization": organization, "answered_a_part": answered_a_part}
        _answer_name(
            store, cfg, cs, index, qid, name, person=person, business=business, left=left, now=now, ws=ws, **whole
        )
        added_settles.settle(store, cfg, changeset_id, added_settles.in_now(store, changeset_id) - before, now=now)
        return
    _release_one(
        store,
        cfg,
        changeset_id,
        index,
        person=person,
        now=now,
        ws=ws,
        instead=instead,
        organization=organization,
        business=business,
        answered_a_part=answered_a_part,
    )
    _release_waiting_on(store, cfg, changeset_id, index, now=now, ws=ws)
    added_settles.settle(store, cfg, changeset_id, added_settles.in_now(store, changeset_id) - before, now=now)


def _answer_name(
    store: Store,
    cfg: Config,
    cs: Any,
    index: int,
    question: str,
    name: str,
    *,
    person: str | None,
    business: bool,
    left: bool = False,
    now: datetime,
    ws: Workspace | None,
    **first: Any,
) -> None:
    """The person said who a name is, that it is a business, or that the name stays as it is written: every step of the
    change that waited on the question goes ahead with the answer, and so does every other message the answer settles
    (`name_asks.settled_with`). All of it is one write with one signal, written last, so one Undo takes all of it back
    (`name_asks.take_back`). Another message that can't take the answer keeps its own question, whole."""
    from engine import name_asks, organizations

    went: list[tuple[str, int]] = []
    said: dict[str, Any] = {"person": person, "business": business, "left": left, "now": now, "ws": ws, "went": went}
    with store.transaction() as tx:
        start = tx.ledger_position()
        also = name_asks.settled_with(tx, cfg, People(store, cfg), question, business=business)
        others = [o["index"] for o in cs.data["ops"] if o["index"] != index and _asks_who(o, question)]
        _release_one(store, cfg, cs.id, index, tx=tx, **said, **first)
        for other in others:
            _release_one(store, cfg, cs.id, other, tx=tx, **said)
        settled = []
        for ask in also:
            change = tx.get("changeset", ask.changeset)
            with contextlib.suppress(StoreError), tx.part():
                for outcome in change.data["ops"]:
                    if _asks_who(outcome, ask.question):
                        _release_one(store, cfg, ask.changeset, outcome["index"], tx=tx, **said)
                settled.append(ask.question)
        _release_waiting_on(store, cfg, cs.id, index, now=now, ws=ws, tx=tx, went=went)
        # A business on file is never asked about again, so there is nothing left to learn from saying it is one.
        known = organizations.find(tx, name) if business else None
        _record_routed(
            tx, cfg, now, cs.id, question, person, name, also=settled, learned=[known] if known else None, start=start
        )
    for changeset_id in dict.fromkeys(cs_id for cs_id, _ in went):
        store.plugins.publish("changeset.applied", applied_payload(store, changeset_id), follows=changeset_id)


@contextlib.contextmanager
def _writing(store: Store, tx: Tx | None) -> Iterator[Tx]:
    """A transaction of its own, or, inside the caller's, a part of it that is taken back alone when it fails."""
    if tx is None:
        with store.transaction() as own:
            yield own
    else:
        with tx.part():
            yield tx


def _release_waiting_on(
    store: Store,
    cfg: Config,
    changeset_id: str,
    index: int,
    *,
    now: datetime,
    ws: Workspace | None,
    tx: Tx | None = None,
    went: list[tuple[str, int]] | None = None,
) -> None:
    """The person said yes to step `index`: the steps of the same answer that name what it made come in with it (the
    ones whose `$new:<n>` waited on it), and, for a new person, the steps waiting for the person to say who that name
    is. One that still can't come in (it waits on something else too) stays waiting."""
    cs = store.read().get("changeset", changeset_id)
    if cs is None or cs.data["ops"][index]["status"] != "applied":
        return
    outcomes = cs.data["ops"]
    added = outcomes[index]
    person = next((r["id"] for r in added.get("records") or [] if r.get("kind") == "person"), None)
    names = (
        [added["op"].get("full_name"), *(added["op"].get("aliases") or [])]
        if added["op"].get("op") == "person.add"
        else []
    )
    for other in outcomes:
        if other["index"] == index or not (other["status"] == "held" or _asks_who(other, other.get("question"))):
            continue
        try:
            if other.get("waits_for") == index:
                _comes_in(store, cfg, changeset_id, other["index"], now=now, ws=ws, tx=tx, went=went)
            elif (
                person
                and other.get("question")
                and any(_same_name(_question_name(store, other["question"]), n) for n in names if n)
            ):
                name = _question_name(store, other["question"])
                routed = {"question": other["question"], "person": person, "name": name}
                came_in: list[tuple[str, int]] = []
                with _writing(store, tx) as within:
                    kept = added_settles.watch(within, changeset_id, other, other["question"])
                    _release_one(
                        store,
                        cfg,
                        changeset_id,
                        other["index"],
                        person=person,
                        now=now,
                        ws=ws,
                        routed=routed,
                        tx=within,
                        went=came_in,
                    )
                    # Kept on the step that added them, so its Undo asks again.
                    added_settles.keep(within, changeset_id, index, [kept | {"to": within.ledger_position()}])
                if went is not None:
                    went += came_in
                elif came_in:
                    store.plugins.publish(
                        "changeset.applied", applied_payload(store, changeset_id), follows=changeset_id
                    )
            else:
                continue
        except StoreError:
            continue
        _release_waiting_on(store, cfg, changeset_id, other["index"], now=now, ws=ws, tx=tx, went=went)


def _comes_in(
    store: Store,
    cfg: Config,
    changeset_id: str,
    index: int,
    *,
    now: datetime,
    ws: Workspace | None,
    tx: Tx | None = None,
    went: list[tuple[str, int]] | None = None,
) -> None:
    """A step whose earlier step is in now comes in too, or, with a question of its own (`then`), waits on that."""
    cs = store.read().get("changeset", changeset_id)
    if cs is None or not (then := cs.data["ops"][index].get("then")):
        _release_one(
            store, cfg, changeset_id, index, person=None, now=now, ws=ws, answered_a_part=True, tx=tx, went=went
        )
        return
    cs.data["ops"][index]["reason"] = then
    with _writing(store, tx) as within:
        w = WriteContext(actor="pm", trust="trusted", op="changeset.release")
        within.update("changeset", changeset_id, {"ops": cs.data["ops"]}, w, read_version=cs.version)


def _release_one(
    store: Store,
    cfg: Config,
    changeset_id: str,
    index: int,
    *,
    person: str | None,
    now: datetime,
    ws: Workspace | None,
    routed: dict[str, Any] | None = None,
    instead: OpModel | None = None,
    organization: str | None = None,
    business: bool = False,
    left: bool = False,
    answered_a_part: bool = False,
    tx: Tx | None = None,
    went: list[tuple[str, int]] | None = None,
) -> None:
    """Let one step in, in a write of its own, or in the caller's (`tx`), which then tells the plugins itself about what
    is added to `went`."""
    cs = store.read().get("changeset", changeset_id)
    if cs is None:
        raise StoreError(f"there is no changeset {changeset_id}")
    outcomes = cs.data["ops"]
    outcome = outcomes[index]
    answers = person is not None or business or left
    if answers and outcome["status"] == "applied" and _asks_who(outcome, outcome.get("question")):
        _fill_who(store, cfg, cs, index, person=person, business=business, left=left, now=now, routed=routed, tx=tx)
        return
    if left and outcome["status"] == "held" and outcome["op"].get("op") != "action.add":
        _set_aside_for_nobody(store, cs, index, tx=tx)
        return
    ready = _readied(
        store,
        cfg,
        cs,
        index,
        person=person,
        ws=ws,
        instead=instead,
        organization=organization,
        business=business,
        left=left,
        answered_a_part=answered_a_part,
    )
    with _writing(store, tx) as within:
        _answer_who(
            within,
            cfg,
            now,
            changeset_id,
            outcome,
            ready.name,
            person=person,
            business=business,
            left=left,
            routed=routed,
        )
        went_in = _let_in(within, cs, ready, now)
        _keep_outcomes(within, cs)
    if went_in and went is not None:
        went.append((changeset_id, index))
    elif went_in:
        store.plugins.publish("changeset.applied", applied_payload(store, changeset_id), follows=changeset_id)


def _set_aside_for_nobody(store: Store, cs: Any, index: int, *, tx: Tx | None) -> None:
    """A held question or message whose name the person left as it is written has nobody to go to: it is set aside with
    the steps that name what it would have made, and the question about the name is closed."""
    outcomes = cs.data["ops"]
    chosen = [index]
    for at in chosen:
        chosen += [
            o["index"]
            for o in outcomes
            if o["status"] == "held"
            and o["index"] not in chosen
            and (o.get("waits_for") == at or any(n == at for n, _ in referenced(o["op"])))
        ]
    with _writing(store, tx) as within:
        asked = within.get("question", outcomes[index]["question"]) if outcomes[index].get("question") else None
        if asked is not None and asked.data["status"] == "open":
            closed = WriteContext(actor="pm", trust="trusted", op="question.answer")
            within.update(
                "question", asked.id, {"status": "answered", "answer": NAME_LEFT}, closed, read_version=asked.version
            )
        for at in chosen:
            outcomes[at].update(status="undone", held_reason=outcomes[at].get("reason"), reason=NOBODY_TO_GO_TO)
        _keep_outcomes(within, cs)


def release_together(store: Store, cfg: Config, changeset_id: str, indices: list[int], *, now: datetime) -> None:
    """Apply several held ops the person said one yes to, in one write: every one of them comes in, or, when one can't,
    none does and the reason is raised."""
    cs = store.read().get("changeset", changeset_id)
    if cs is None:
        raise StoreError(f"there is no changeset {changeset_id}")
    before = added_settles.in_now(store, changeset_id)
    ready = [_readied(store, cfg, cs, index) for index in indices]
    with store.transaction() as tx:
        for each in ready:
            _let_in(tx, cs, each, now)
        _keep_outcomes(tx, cs)
    store.plugins.publish("changeset.applied", applied_payload(store, changeset_id), follows=changeset_id)
    for index in indices:
        _release_waiting_on(store, cfg, changeset_id, index, now=now, ws=None)
    added_settles.settle(store, cfg, changeset_id, added_settles.in_now(store, changeset_id) - before, now=now)


@dataclass(frozen=True)
class _Ready:
    """A held op checked again and ready to be written: what it came to, and what its write needs to know."""

    index: int
    op: Any
    ctx: Context
    request: Any
    text: str
    name: str | None
    sender_step: int | None


def _readied(
    store: Store,
    cfg: Config,
    cs: Any,
    index: int,
    *,
    person: str | None = None,
    ws: Workspace | None = None,
    instead: OpModel | None = None,
    organization: str | None = None,
    business: bool = False,
    left: bool = False,
    answered_a_part: bool = False,
) -> _Ready:
    """Check a held op again before it is written: what it changes may have gone or moved on since it began to wait.
    Raises `StoreError` saying why it can't come in. Writes nothing."""
    changeset_id = cs.id
    outcomes = cs.data["ops"]
    outcome = outcomes[index]
    answers = person is not None or business or left
    if outcome["status"] != "held":
        raise StoreError("that item isn't waiting for you")
    if sender_link.waiting_on(outcomes, outcome):
        raise StoreError(outcome["reason"])
    if referenced(outcome["op"]):
        # What it names from earlier steps ($new:<n>) is filled in from the records those steps made once applied.
        made: dict[int, str] = {}
        for n, _ in referenced(outcome["op"]):
            found = _made_by_step(outcomes, n)
            if found is None:
                said = (outcomes[n] if 0 <= n < len(outcomes) else {}).get("label") or "an earlier step"
                raise StoreError(f"it comes in with {said}, which isn't in yet")
            made[n] = found
        outcome["op"] = replaced(outcome["op"], lambda n, dropped: made[n])
        outcome.pop("waits_for", None)
    from engine.ops import CHANGESET

    try:
        op = CHANGESET.validate_python({"ops": [outcome["op"]]}, context={"op_models": store.plugins.ops}).ops[0]
    except ValidationError:
        # The op belongs to a plugin that isn't running now; it stays held until the plugin is back.
        raise StoreError("the plugin this belongs to is turned off or failed to start") from None
    name = (outcome.get("question") and _question_name(store, outcome["question"])) or None
    if person is not None and name is not None:
        op = _substitute(op, name, person)
    if organization is not None:
        op = _org_named(store, op, organization)
        outcome["op"] = op.model_dump(mode="json", exclude_none=True)
    if (outcome.get("asks") or {}).get("sides") and instead is None:
        raise StoreError(project_side.SAY_WHICH)
    if instead is not None:
        op = instead
        outcome["op"] = op.model_dump(mode="json", exclude_none=True)
    if business or left:
        if name is None:
            raise StoreError("that item isn't waiting to hear who someone is")
        op = _without_name(op, name)
        outcome["op"] = op.model_dump(mode="json", exclude_none=True)
    req = store.read().get("request", cs.data["request"])
    text = source_text(ws, store, req.data.get("source")) if ws is not None and req is not None else ""
    people = People.for_input(
        store, cfg, cs.data["request"], text, learns=request_learns(store, req.data) if req is not None else True
    )
    sender_step = sender_link.settle_doubt(store.read(), people, outcomes)
    inputs = Inputs(cs.data["request"], req.data.get("source") if req else None, "", "", cs.data["trust"])
    reporter = outcome.get("reporter")
    if reporter is None and isinstance(op, ENDING_OPS):
        reporter = sender_link.said_yes(outcomes)  # who sent it wasn't known when it began to wait
    ctx = Context(store, cfg, people, tuple(), inputs, confirmed_by_pm=True, reporter=reporter)
    ctx.for_step(op)
    ctx.answered_a_part = answers or organization is not None or answered_a_part
    # What it changes may have gone or moved on since it began to wait: the same target checks as a first apply. An
    # op naming a record its own change made ("@0") is checked when that name is resolved, below.
    names_its_own = str(getattr(op, "id", "") or "").startswith("@")
    gone = [] if names_its_own else _target_refusals(op, ctx, CHANGESET)
    if gone:
        raise StoreError(f"{NO_LONGER_APPLIES}: {gone[0]}")
    # A change that waited because the person made or set what it changes never overwrites what they did since.
    waited_for_them = {p.get("check") for p in outcome.get("problems") or []} & {
        "made-confirm",
        "set-by-you",
        "noted-confirm",
        project_news.CHECK,
        endings.PROJECT_ENDING_CHECK,
    }
    if waited_for_them and _changed_by_person_since(
        store.read(), changeset_id, op, None if isinstance(op, RecordSetOp) else _would_write(store, ctx, op)
    ):
        raise StoreError(f"{NO_LONGER_APPLIES}: {CHANGED_SINCE}")
    refusals = store.plugins.validators(op)
    if refusals:
        raise StoreError("; ".join(refusals))
    return _Ready(index, op, ctx, req, text, name, sender_step)


def _goes_on_knowing(store: Store, cfg: Config, tx: Tx, cs: Any, index: int, person: str, now: datetime) -> bool:
    """A held step that only waited to hear who a name is goes on now that they are on file, as it would have when it
    was read: it comes in, or waits for the person's yes to what else it was held for. Nobody said yes to anything
    here, so it is written as the assistant's. Returns whether it came in; raises `StoreError` when who else it names
    is still open."""
    outcomes = cs.data["ops"]
    outcome = outcomes[index]
    name = _question_name(store, outcome["question"]) or ""
    holds = [p["message"] for p in outcome.get("problems") or [] if p.get("severity") in ("hold", "return")]
    ready = _readied(store, cfg, cs, index, person=person)
    ready = replace(ready, ctx=replace(ready.ctx, confirmed_by_pm=False))
    ready.ctx.for_step(ready.op)
    other = _needs_person_choice(ready.op, ready.ctx)
    if other is not None and other.startswith("who-is"):
        raise StoreError(WHO_WAITS)
    _answer_who(tx, cfg, now, cs.id, outcome, name, person=person, business=False, routed=None, actor="engine")
    if holds or other is not None:
        outcome["op"] = ready.op.model_dump(mode="json", exclude_none=True)
        outcome.update(question=None, reason="; ".join(holds) or other)
        went_in = False
    else:
        went_in = _let_in(tx, cs, ready, now, actor="assistant")
    _keep_outcomes(tx, cs, actor="engine")
    return went_in


def _let_in(tx: Tx, cs: Any, ready: _Ready, now: datetime, *, actor: Literal["assistant", "pm"] = "pm") -> bool:
    """Write one held op that was checked again, and say so on its outcome. Returns whether it came in: one that still
    waits to hear who someone is stays held, asking that. The caller saves the outcomes."""
    index, op, ctx = ready.index, ready.op, ready.ctx
    outcomes = cs.data["ops"]
    outcome = outcomes[index]
    still = _needs_person_choice(op, ctx)
    waits_on_sender = ready.sender_step not in (None, index) and _asks_who_sent(still, ctx)
    if still is not None and (waits_on_sender or still.startswith("who-is")):
        outcome["op"] = op.model_dump(mode="json", exclude_none=True)
        if waits_on_sender:
            outcome.pop("question", None)
            outcome.update(waits_for=ready.sender_step, reason=_sender_step_waits(ctx))
        else:
            outcome["question"] = _routing_question(tx, op, index, cs.id, ctx, still)
            outcome["reason"] = WHO_WAITS
        return False
    w = WriteContext(
        actor=actor,
        trust=_kept_trust(ctx, ready.request, ready.text, op),
        op=f"{op.op}#{index}",
        changeset=cs.id,
        request=cs.data["request"],
        evidence=outcome["op"].get("evidence")
        and {"source": ctx.inputs.source, "quote": outcome["op"]["evidence"]["quote"]},
    )
    if isinstance(op, ActionRepeatOp):
        op = _resolved_repeat(tx, op, ctx, [(o["op"]["op"], o.get("records") or []) for o in outcomes[:index]])
    records, question = _apply_op(tx, op, ctx, w, now.date())
    secrets_kept.note_released(tx, outcome, records, w)
    _carry_version(tx, outcomes, outcome)
    if not outcome.get("question"):
        # What it was held for, so taking back the person's yes puts the question back as it was (`unrelease_held`).
        outcome["held_reason"] = outcome.get("reason")
        outcome.pop("taken_back", None)
    outcome.update(status="applied", records=records, reason=None)
    if question:
        outcome["question"] = question
    return True


def _keep_outcomes(tx: Tx, cs: Any, *, actor: Literal["pm", "engine"] = "pm") -> None:
    """Save what became of a change's ops after the person, or what the app now knows, answered some of them."""
    outcomes = cs.data["ops"]
    tx.update(
        "changeset",
        cs.id,
        {"ops": outcomes, "status": "held" if any(o["status"] == "held" for o in outcomes) else "applied"},
        WriteContext(actor=actor, trust="trusted", op="changeset.release"),
        read_version=cs.version,
    )


def _answer_who(
    tx: Tx,
    cfg: Config,
    now: datetime,
    changeset_id: str,
    outcome: dict[str, Any],
    name: str | None,
    *,
    person: str | None,
    business: bool,
    left: bool = False,
    routed: dict[str, Any] | None,
    actor: Literal["pm", "engine"] = "pm",
) -> None:
    """Close the question a step waited on with the person's answer, keep a business as one, and record that the person
    said who the name is."""
    w = WriteContext(actor=actor, trust="trusted", op="question.answer")
    q = tx.get("question", outcome["question"]) if outcome.get("question") else None
    if q is not None and q.data["status"] == "open":
        nobody = "business" if business else NAME_LEFT if left else None
        answer = person or nobody or ("added" if outcome["status"] == "held" else "not added")
        tx.update("question", q.id, {"status": "answered", "answer": answer}, w, read_version=q.version)
    if business and name is not None:
        from engine import organizations

        if organizations.find(tx, name) is None:
            organizations.resolve(tx, name, w)
    if routed is not None:
        _record_routed(tx, cfg, now, changeset_id, routed["question"], routed["person"], routed["name"])


def _fill_who(
    store: Store,
    cfg: Config,
    cs: Any,
    index: int,
    *,
    person: str | None = None,
    business: bool = False,
    left: bool = False,
    now: datetime,
    routed: dict[str, Any] | None = None,
    tx: Tx | None = None,
    actor: Literal["pm", "engine"] = "pm",
    coming: Collection[str] = (),
) -> None:
    """The person said who a name is on a to-do already made with that part open: they are put on it where the name
    stood, or the name goes when it is a business, someone they won't add or a name they left as it is. A to-do still
    without an owner then asks for one, another name that is on file by now is put on it too, and one nobody can place
    is asked about next. `actor` is the engine when somebody added since answers it; `coming` are the people the same
    change added in a later step, whose own turn puts them on it, so the Undo of that step takes them off."""
    outcomes = cs.data["ops"]
    outcome = outcomes[index]
    name = _question_name(store, outcome["question"]) or ""
    op = ActionAddOp.model_validate(outcome["op"])
    action_id = next((r["id"] for r in outcome.get("records") or [] if r["kind"] == "action"), None)
    people = People.for_input(store, cfg, cs.data["request"])
    ctx = Context(store, cfg, people, (), Inputs(cs.data["request"], None, "", "", cs.data["trust"]))
    ctx.for_step(op)
    ctx.confirmed_by_pm = True
    filled = _substitute(op, name, person) if person is not None else _without_name(op, name)
    others: dict[str, list[str]] = {}
    with _writing(store, tx) as tx:
        action = tx.get("action", action_id) if action_id else None
        if action is None:
            raise StoreError("the to-do this question asked about was taken back, so there is nothing to change")
        next_asked = None
        for other in _on_file_since(tx, filled, ctx, cs.id, action.id):
            if other[1] in coming:
                next_asked = next_asked or f"who-is:{other[0]}:"
                continue
            for key in ("owners", "promised_to"):
                if any(_same_name(n, other[0]) for n in getattr(filled, key)):
                    others.setdefault(key, []).append(other[1])
            filled = _substitute(filled, *other)
        was = {k: outcome.get(k) for k in ("op", "question", "records")}
        said: dict[str, Any] = {"person": person, "business": business, "left": left}
        _answer_who(tx, cfg, now, cs.id, outcome, name, **said, routed=routed, actor=actor)
        w = WriteContext(actor=actor, trust="trusted", op="action.assign", changeset=cs.id)
        changes: dict[str, Any] = {}
        owners = list(action.data.get("owners") or [])
        for key in ("owners", "promised_to"):
            if person is not None and any(_same_name(n, name) for n in getattr(op, key)):
                others[key] = [person, *others.get(key, [])]
        given, off = _left_as_set(tx, cs.id, action.id)
        if owes := [p for p in others.get("owners") or [] if not given and p not in off]:
            owners += [{"person": p} for p in dict.fromkeys(owes) if p not in [o.get("person") for o in owners]]
            changes["owners"] = owners
        if to := others.get("promised_to"):
            changes["promised_to"] = list(dict.fromkeys([*(action.data.get("promised_to") or []), *to]))
        if owners and action.data["status"] == "held":
            changes["status"] = "open"
        if changes:
            tx.update("action", action.id, changes, w, read_version=action.version)
        # What it was before the answer, so taking the answer back asks again and keeps the to-do (`_ask_who_again`).
        outcome["who_was"] = was | {
            "action": action.id,
            "fields": {k: action.data.get(k) for k in changes},
            "version": action.version + (1 if changes else 0),
        }
        outcome["op"] = filled.model_dump(mode="json", exclude_none=True)
        still = next_asked or _needs_person_choice(filled, ctx)
        by_step = WriteContext("engine", "trusted", f"routing#{index}", cs.id, cs.data["request"])
        if still is not None:
            outcome["question"] = _routing_question(tx, filled, index, cs.id, ctx, still, action=action.id)
        elif not owners and action.data["status"] == "held":
            outcome["question"] = _owner_question(tx, by_step, ctx, action.id, action.data)
            outcome["records"] = [*outcome["records"], {"kind": "question", "id": outcome["question"]}]
        tx.update(
            "changeset",
            cs.id,
            {"ops": outcomes},
            WriteContext(actor=actor, trust="trusted", op="changeset.release"),
            read_version=cs.version,
        )


def _left_as_set(tx: Tx, changeset: str, action: str) -> tuple[bool, set[str]]:
    """Whether the person has said since whose a to-do of this change is, so nobody the message names is added to it:
    they gave it to somebody when it had nobody, or took somebody off and left others on. And who they took off it, who
    never come back by themselves. Adding somebody beside the others says neither, and an Undo of theirs takes back
    what the edit before it said."""

    def people(value: Any) -> list[str]:
        return [str(o.get("person") if isinstance(o, dict) else o) for o in value or []]

    given, off = False, set[str]()
    for row in tx.ledger(kind="action", record_id=action, fields=["owners", "promised_to"]):
        before, after = people(row["before"]), people(row["after"])
        taken_back = row["op"] in ("changeset.unrelease", "question.answer_undo")  # an answer about a name, undone
        by_hand = row["changeset"] != changeset and not taken_back and row["version"] > 1
        if by_hand and row["op"] == "undo":
            given = given and row["field"] != "owners"
        elif by_hand and _persons_write(tx, row):
            off |= set(before) - set(after)
            if row["field"] == "owners" and (not before or set(before) - set(after)):
                given = bool(after)
        off -= set(after)
    return given, off


def _on_file_since(tx: Tx, op: OpModel, ctx: Context, changeset: str, action: str) -> list[tuple[str, str]]:
    """The other names of a to-do made with a part open that are on file by now, each with who it is. A name whose
    person the to-do was made with is none of them, nor is one the person took off it since."""
    first = {e["field"]: e["after"] for e in tx.changes_of(changeset) if e["record_id"] == action and e["version"] == 1}
    on_it = {o.get("person") for o in first.get("owners") or []} | set(first.get("promised_to") or [])
    on_it |= _left_as_set(tx, changeset, action)[1]
    found = []
    for name in dict.fromkeys([*op.owners, *op.promised_to]):
        who = ctx.people.resolve(name)
        known = name not in ctx.people.records and who.status == "ok" and who.person not in on_it
        if known and _as_written(who.person, ctx) is None:
            found.append((name, who.person))
    return found


def _ask_who_again(store: Store, cs: Any, index: int) -> UndoReport:
    """Take back who the person said a name is on a to-do already made: the to-do stays as it was before the answer,
    and the question is open again. Left alone, saying so, when the to-do changed since."""
    outcomes = cs.data["ops"]
    outcome = outcomes[index]
    was = outcome.pop("who_was")
    w = WriteContext(actor="pm", trust="trusted", op="changeset.unrelease")
    with store.transaction() as tx:
        action = tx.get("action", was["action"])
        if action is None or action.version != was["version"]:
            return UndoReport(skipped=[{"ops": [index], "reason": CHANGED_SINCE}])
        if was["fields"]:
            tx.update("action", action.id, was["fields"], w, read_version=action.version)
        asked_next = outcome.get("question")
        later = tx.get("question", asked_next) if asked_next and asked_next != was["question"] else None
        if later is not None and later.data["status"] == "open":
            tx.delete("question", later.id, w, read_version=later.version)
        first = tx.get("question", was["question"])
        if first is not None and first.data["status"] == "answered":
            tx.update("question", first.id, {"status": "open", "answer": None}, w, read_version=first.version)
        outcome.update({k: was[k] for k in ("op", "question", "records")})
        tx.update("changeset", cs.id, {"ops": outcomes}, w, read_version=cs.version)
    return UndoReport(restored=[index])


def _carry_version(tx: Tx, outcomes: list[dict[str, Any]], answered: dict[str, Any], was: int | None = None) -> None:
    """After an answer wrote one part of an edit (or Undo took it back), the other parts of the same edit still waiting
    name the version that answer left: it was the person's own answer, not a change made meanwhile. A part that named
    another version is left as it is, and is refused as any change made meanwhile. For an Undo, `was` is the version the
    record had just before it: when that isn't the one the answers left, or anything else wrote as the Undo did, someone
    changed the record in between and nothing is carried, so the other parts are refused as changed too."""
    op = answered["op"]
    if op.get("op") != "record.edit":
        return
    ref, read = op["record"], op["read_version"]
    now = tx.get(ref["kind"], ref["id"])
    if now is None or (was is not None and (was != read or now.version != was + 1)):
        return
    for other in outcomes:
        theirs = other["op"]
        if theirs.get("op") == "record.edit" and theirs["record"] == ref and theirs["read_version"] == read:
            theirs["read_version"] = now.version


def _edited_version(view: Any, op: dict[str, Any]) -> int:
    """The version of the record an edit names, or 0 for one that isn't there."""
    found = view.get(op["record"]["kind"], op["record"]["id"])
    return found.version if found is not None else 0


def unrelease_held(store: Store, changeset_id: str, index: int) -> UndoReport:
    """Take back the person's yes to a held question: what it did is undone as `undo` does, and the question waits for
    them again, as it was. It is marked `taken_back`, so the gate's count of endings still counts the yes as undone."""
    cs = store.read().get("changeset", changeset_id)
    if cs is None:
        raise StoreError(f"there is no changeset {changeset_id}")
    outcomes = cs.data["ops"]
    if 0 <= index < len(outcomes) and outcomes[index]["status"] == "applied" and outcomes[index].get("who_was"):
        return _ask_who_again(store, cs, index)
    if not 0 <= index < len(outcomes) or outcomes[index]["status"] != "applied" or "held_reason" not in outcomes[index]:
        raise StoreError("that item wasn't answered, so there is nothing to take back")
    was = _edited_version(store.read(), outcomes[index]["op"]) if outcomes[index]["op"]["op"] == "record.edit" else None
    report = undo(store, changeset_id, [index])
    if index not in report.restored:
        return report
    offer = sender_link.is_offer(outcomes[index])
    if offer:
        # What came in as the sender's with the yes waits for the answer again.
        for o in outcomes:
            if o.get("waits_for") == index and o["status"] == "applied" and "held_reason" in o:
                more = unrelease_held(store, changeset_id, o["index"])
                report.restored += more.restored
                report.skipped += more.skipped
    cs = store.read().get("changeset", changeset_id)
    assert cs is not None
    outcomes = cs.data["ops"]
    outcomes[index].update(status="held", reason=outcomes[index].pop("held_reason"), taken_back=True)
    outcomes[index].update(outcomes[index].pop("held_as", None) or {})
    if offer:
        _wait_on_sender_again(store, outcomes, index)
    with store.transaction() as tx:
        _carry_version(tx, outcomes, outcomes[index], was)
        tx.update(
            "changeset",
            changeset_id,
            {"ops": outcomes, "status": "held"},
            WriteContext(actor="pm", trust="trusted", op="changeset.unrelease"),
            read_version=cs.version,
        )
    return report


class _StillWaits(Exception):
    """A held change that would also wait, or be refused, in the person's own words: what trying it wrote goes."""


def let_through_as_own(
    store: Store, cfg: Config, source_id: str, text: str, *, now: datetime | None = None
) -> list[tuple[str, int]]:
    """Ask the checks again about each change held from an input now known to be the person's own words (its source is
    trusted), as they would have been asked had it been so when it was read, with everything else as it stands now. One
    that would then have applied goes in, as `unrelease_held` can take back; one that would still wait, for whatever
    reason a note the person typed would, stays held as it is. No list of reasons is kept: the checks themselves say.
    Nothing is read again, and a change that was refused rather than held is not brought back. `text` is the input's
    words. Returns the changes that went in, as (changeset, index)."""
    now = now or datetime.now(UTC)
    view = store.read()
    source = view.get("source", source_id)
    if source is None or source.data.get("trust") != "trusted":
        return []
    went: list[tuple[str, int]] = []
    for request in view.find("request", {"source": source_id}):
        if request.data.get("dismissed") or request.data.get("superseded_by"):
            continue
        for cs in view.find("changeset", {"request": request.id}):
            if _read_more_than_its_input(view, request, cs):
                continue
            for index, outcome in enumerate(cs.data["ops"]):
                if outcome["status"] == "held" and _goes_in_as_own(store, cfg, request, cs.id, index, text, now):
                    went.append((cs.id, index))
    for changeset_id in dict.fromkeys(cs_id for cs_id, _ in went):
        store.plugins.publish("changeset.applied", applied_payload(store, changeset_id), follows=changeset_id)
    return went


def _read_more_than_its_input(view: Any, request: Any, cs: Any) -> bool:
    """Whether the run behind a change also read something past its input: what a search brought back, or what a note
    pointed at. That may have been outside content, so its held changes don't rest on the input's words alone."""
    if (request.data.get("pointed") or {}).get("read"):
        return True
    run = view.get("run", cs.data["run"]) if cs.data.get("run") else None
    return any(s.get("results") for s in ((run.data.get("knowledge") or {}) if run else {}).get("searches") or [])


def _goes_in_as_own(
    store: Store, cfg: Config, request: Any, changeset_id: str, index: int, text: str, now: datetime
) -> bool:
    """Apply one held change if the checks would let it through from the person's own words; whether it went in."""
    from engine.dispatcher import hidden_words
    from engine.ops import CHANGESET

    view = store.read()
    cs = view.get("changeset", changeset_id)
    assert cs is not None
    outcomes = cs.data["ops"]
    outcome = outcomes[index]
    if outcome.get("question") or any(p.get("check") == "record-changed" for p in outcome.get("problems") or []):
        # Who a name is waits on its own question; what the person changed while the input was read is theirs to settle.
        return False
    data = outcome["op"]
    if named := referenced(data):
        made: dict[int, str] = {}
        for n, _ in named:
            found = _made_by_step(outcomes, n)
            if found is None:
                return False
            made[n] = found
        data = replaced(data, lambda n, dropped: made[n])
    try:
        cs_in = CHANGESET.validate_python({"ops": [data]}, context={"op_models": store.plugins.ops})
    except ValidationError:
        return False  # its add-on isn't running
    people = People.for_input(store, cfg, request.id, text, learns=request_learns(store, request.data))
    inputs = Inputs(request.id, request.data["source"], text, request.data.get("note") or "", "trusted")
    ctx = Context(store, cfg, people, (cs_in.ops[0].op,), inputs, hidden_words(cfg), run=cs.data.get("run"))
    cs_in = endings.wind_down(restatements(with_years(cs_in, ctx, now), ctx), ctx)
    if len(cs_in.ops) != 1:
        return False  # it would bring more with it than the person was shown waiting
    op = cs_in.ops[0]
    # Asked among the changes it came with, since what one rests on may be another (a close on an inferred fact).
    whole, place = _among(store, outcomes, index, op)
    ctx.allowed_ops = tuple({o.op for o in whole.ops})
    problems = [p for p in check(whole, ctx) if p.op == place]
    if any(p.severity in ("refuse", "hold") for p in problems) or _held_after_return(op, problems, ctx):
        return False
    ctx.for_step(op)
    if _needs_person_choice(op, ctx) is not None:
        return False
    if _changed_by_person_since(view, changeset_id, op, _would_write(store, ctx, op)):
        return False
    try:
        with store.transaction() as tx:
            tx.edit_signals = ctx.edit_signals
            if store.plugins.validators(op, view=tx, origin=origin_of(ctx)):
                raise _StillWaits
            read_back_now = _read_back(op, tx, ctx)
            ready = (
                _resolved_repeat(tx, op, ctx, [(o["op"]["op"], o.get("records") or []) for o in outcomes[:index]])
                if isinstance(op, ActionRepeatOp)
                else op
            )
            w = _wctx(ctx, changeset_id, index, op)
            records, question = _apply_op(tx, ready, ctx, w, local_day(now, zone(cfg)))
            secrets_kept.note_released(tx, outcome, records, w)
            if _rule_problems(tx, ctx, 0, op, records):
                raise _StillWaits
            # What it was while it waited, so taking this back puts it back whole (`unrelease_held`).
            outcome["held_as"] = {k: outcome[k] for k in ("op", "waits_for", "read_back") if k in outcome}
            outcome.update(
                op=op.model_dump(mode="json", exclude_none=True),
                status="applied",
                records=records,
                held_reason=outcome.get("reason"),
                reason=None,
                read_back=read_back_now,
            )
            outcome.pop("taken_back", None)
            outcome.pop("waits_for", None)
            if question:
                outcome["question"] = question
            status = "held" if any(o["status"] == "held" for o in outcomes) else "applied"
            tx.update(
                "changeset",
                changeset_id,
                {"ops": outcomes, "status": status},
                WriteContext(actor="pm", trust="trusted", op="changeset.own_words"),
                read_version=cs.version,
            )
    except (_StillWaits, NeedsPerson, StoreError):
        return False
    return True


def _among(store: Store, outcomes: list[dict[str, Any]], index: int, op: OpModel) -> tuple[ChangesetIn, int]:
    """A held op as it would be tried now, in its place among the ops it came with, and that place. An op of an add-on
    that isn't running is left out."""
    from engine.ops import CHANGESET

    ops: list[Any] = []
    place = 0
    for n, outcome in enumerate(outcomes):
        if n == index:
            place = len(ops)
            ops.append(op)
            continue
        with contextlib.suppress(ValidationError):
            ops += CHANGESET.validate_python({"ops": [outcome["op"]]}, context={"op_models": store.plugins.ops}).ops
    return ChangesetIn.model_construct(ops=ops), place


def _made_by_step(outcomes: list[dict[str, Any]], n: int) -> str | None:
    """The id of the record an earlier step of a change made: the one of the step's own kind (a project for
    `project.add`, though its organization came first), else the first; None while that step isn't in."""
    earlier = outcomes[n] if 0 <= n < len(outcomes) else None
    records = (earlier.get("records") or []) if earlier is not None and earlier["status"] == "applied" else []
    if earlier is None or not records:
        return None
    own = str(earlier["op"].get("op", "")).rsplit("/", 1)[-1].split(".", 1)[0]
    return next((r["id"] for r in records if r.get("kind") == own), records[0]["id"])


def decline_held(store: Store, changeset_id: str, index: int, *, now: datetime | None = None) -> None:
    """Keep things as they are for a held op: it is not applied, it leaves the person's list, and one `held_declined`
    signal records the choice for the assistant to learn from. Undo is `undecline_held`."""
    decline_held_many(store, changeset_id, [index], now=now)


def decline_held_many(
    store: Store,
    changeset_id: str,
    indices: list[int],
    *,
    now: datetime | None = None,
    reason: str = "",
    signals: bool = True,
) -> None:
    """Keep things as they are for several held ops of one changeset at once, in one write: none is applied, they leave
    the person's list, and each has its own `held_declined` signal (none with `signals` off: a copy of a step the person
    answered elsewhere is no second answer). Nothing changes when any of them isn't waiting."""
    now = now or datetime.now(UTC)
    cs = store.read().get("changeset", changeset_id)
    if cs is None:
        raise StoreError(f"there is no changeset {changeset_id}")
    outcomes = cs.data["ops"]
    chosen = list(dict.fromkeys(indices))
    for index in chosen:
        if not 0 <= index < len(outcomes) or outcomes[index]["status"] != "held":
            raise StoreError("that item isn't waiting for you")
    # A step that would have come in with one kept as it was goes with it: it names what that step would have made,
    # by `$new:<n>`, whether it waits only for it or for a reason of its own too.
    # What names the sender, when the sender isn't the person asked about, isn't lost with the no: it waits to hear who
    # they are, like any name nobody knows.
    not_them = [i for i in chosen if sender_link.is_offer(outcomes[i])]
    who_now = [
        o["index"]
        for o in outcomes
        if o["status"] == "held"
        and o["index"] not in chosen
        and o.get("waits_for") in not_them
        and _names_people(o["op"])
    ]
    for index in chosen:
        chosen += [
            o["index"]
            for o in outcomes
            if o["status"] == "held"
            and o["index"] not in chosen
            and o["index"] not in who_now
            and (o.get("waits_for") == index or any(n == index for n, _ in referenced(o["op"])))
        ]
    # A new person kept out: a question to them goes too, and a to-do that names them comes in without them.
    kept_out = [outcomes[i]["op"].get("full_name") for i in chosen if outcomes[i]["op"].get("op") == "person.add"]
    without: list[int] = []
    for o in outcomes:
        if o["status"] != "held" or o["index"] in chosen or not kept_out:
            continue
        names = [*(o["op"].get("owners") or []), *(o["op"].get("promised_to") or [])]
        if o["op"].get("op") == "question.add" and any(_same_name(o["op"].get("to"), n) for n in kept_out):
            chosen.append(o["index"])
        elif o["op"].get("op") == "action.add" and any(_same_name(a, n) for a in names for n in kept_out):
            for key in ("owners", "promised_to"):
                o["op"][key] = [a for a in o["op"].get(key) or [] if not any(_same_name(a, n) for n in kept_out)]
            without.append(o["index"])
    unasked = [
        o["index"]
        for o in outcomes
        if o["status"] == "applied"
        and _asks_who(o, o.get("question"))
        and any(_same_name(_question_name(store, o["question"]), n) for n in kept_out)
    ]
    declined = []
    for index in chosen:
        outcome = outcomes[index]
        target = outcome["op"].get("id") or outcome["op"].get("question") or ""
        outcome.update(status="undone", held_reason=outcome.get("reason"), reason=reason or DECLINED_REASON)
        declined.append((outcome, target))
    still = "held" if any(o["status"] == "held" for o in outcomes) else "applied"
    with store.transaction() as tx:
        tx.update(
            "changeset",
            changeset_id,
            {"ops": outcomes, "status": still},
            WriteContext(actor="pm", trust="trusted", op="changeset.decline"),
            read_version=cs.version,
        )
        request = tx.get("request", cs.data["request"]) if not_them and cs.data.get("request") else None
        for index in not_them:
            sender_link.keep_no(
                tx,
                store.plugins.cfg,
                outcomes[index],
                request.data.get("source") if request is not None else None,
                WriteContext(actor="pm", trust="trusted", op="fact", changeset=changeset_id),
                local_day(now, zone(store.plugins.cfg)),
            )
        for index in without:
            # Its "who is this?" question asked about the person kept out: it is answered by the "no".
            question = outcomes[index].pop("question", None)
            found = tx.get("question", question) if question else None
            if found is not None and found.data["status"] == "open":
                tx.update(
                    "question",
                    question,
                    {"status": "answered", "answer": "not added"},
                    WriteContext(actor="pm", trust="trusted", op="question.answer"),
                    read_version=found.version,
                )
        for outcome, target in declined if signals else []:
            learn.record(
                tx,
                store.plugins.cfg,
                {
                    "kind": "held_declined",
                    "refs": [changeset_id, *([target] if target else [])],
                    "changeset": changeset_id,
                    "run": cs.data.get("run"),
                    "note": f"{outcome['op'].get('op')}: {outcome.get('label') or ''}".strip(),
                    "at": now.isoformat(),
                },
                WriteContext(actor="pm", trust="trusted", op="held_declined"),
                now,
            )
    for index in without:
        # It comes in without the person kept out; with no owner left it waits for "Pick an owner", never for ever.
        release(store, store.plugins.cfg, changeset_id, index, now=now)
    for index in unasked:
        # Made with that name left open: the name goes, and with no owner left it asks for one.
        _fill_who(store, store.plugins.cfg, store.read().get("changeset", changeset_id), index, now=now)
    for index in who_now:
        with contextlib.suppress(StoreError):  # one that no longer fits stays for the person
            _release_one(store, store.plugins.cfg, changeset_id, index, person=None, now=now, ws=None)


def _names_people(op: dict[str, Any]) -> bool:
    """Whether a step names the people it is for, so it can still wait to hear who they are."""
    return op.get("op") in ("action.add", "action.owners", "question.add", "act.draft")


#: Why a held copy of a step leaves the person's list: the same step, made from another message, was answered.
COPY_REASON = "You answered this once for every message that asked it."


def settle_copy(
    store: Store,
    cfg: Config,
    changeset_id: str,
    index: int,
    *,
    made: dict[str, str] | None,
    now: datetime | None = None,
    ws: Workspace | None = None,
) -> list[int]:
    """A held step whose twin, made from another message, the person has answered: it is settled with that answer and
    never applied a second time. With `made` None the person said no, and it goes as a no does (the steps that would
    have come in with it go too), with no second signal. Otherwise `made` maps a record kind to what the answered step
    made (`{"person": "PER-7"}`): this step is settled, and the steps of its own change that waited on it come in naming
    that record in its place. Raises `StoreError` when it isn't waiting. Returns the steps that came in."""
    now = now or datetime.now(UTC)
    if made is None:
        decline_held_many(store, changeset_id, [index], now=now, reason=COPY_REASON, signals=False)
        return []
    cs = store.read().get("changeset", changeset_id)
    if cs is None:
        raise StoreError(f"there is no changeset {changeset_id}")
    outcomes = cs.data["ops"]
    if not 0 <= index < len(outcomes) or outcomes[index]["status"] != "held":
        raise StoreError("that item isn't waiting for you")
    outcome = outcomes[index]
    outcome.update(status="undone", held_reason=outcome.get("reason"), reason=COPY_REASON)
    kind = _made_kind(outcome["op"].get("op"))
    record = made.get(kind) if kind else None
    # The steps of this change that would have named what it made now name the record the answer made, so they can
    # come in; with nothing made they stay for the person.
    waiting = [
        o["index"]
        for o in outcomes
        if o["status"] == "held" and (o.get("waits_for") == index or any(n == index for n, _ in referenced(o["op"])))
    ]
    if record is not None:
        for other in waiting:
            o = outcomes[other]
            o["op"] = replaced(
                o["op"],
                lambda n, dropped: record if n == index and not dropped else f"$new:{'dropped:' if dropped else ''}{n}",
            )
            if o.get("waits_for") == index:
                o.pop("waits_for", None)
    still = "held" if any(o["status"] == "held" for o in outcomes) else "applied"
    with store.transaction() as tx:
        tx.update(
            "changeset",
            changeset_id,
            {"ops": outcomes, "status": still},
            WriteContext(actor="pm", trust="trusted", op="changeset.settle_copy"),
            read_version=cs.version,
        )
    came: list[int] = []
    if sender_link.is_offer(outcome):
        for other in waiting:
            with contextlib.suppress(StoreError):  # it waits on something else too: it stays for the person
                _comes_in(store, cfg, changeset_id, other, now=now, ws=ws)
                came.append(other)
        return came
    for other in waiting if record is not None else []:
        try:
            release(store, cfg, changeset_id, other, now=now, ws=ws, answered_a_part=True)
        except (StoreError, ValueError):
            continue  # it waits on something else too, or no longer fits: it stays for the person
        came.append(other)
    return came


def _made_kind(op_name: str | None) -> str | None:
    """The kind of record an adding step makes (`person.add` makes a person), or None for any other step."""
    if not op_name or not op_name.endswith(".add"):
        return None
    return op_name.rsplit(".", 1)[0]


def _wait_on_sender_again(store: Store, outcomes: list[dict[str, Any]], index: int) -> list[str]:
    """The question of who the sender is (step `index`) is open again: the steps that waited on it wait on it again,
    not on a question of their own. Returns the questions of their own that were asked meanwhile."""
    asked_of = store.read().get("person", outcomes[index]["op"]["person"])
    name = asked_of.data["full_name"] if asked_of is not None else ""
    waits = sides.word(store.plugins.cfg, "sender.step_waits").format(name=name)
    asked: list[str] = []
    for o in outcomes:
        if o.get("waits_for") != index:
            continue
        if o["status"] == "undone" and o.get("reason") == DECLINED_REASON:
            o.pop("held_reason", None)
            o.update(status="held", reason=waits)
        elif o["status"] == "held":
            if o.get("question"):
                asked.append(o.pop("question"))
            o["reason"] = waits
    return asked


def undecline_held(store: Store, changeset_id: str, index: int) -> None:
    """Take back keeping things as they are: the op waits for the person again, and what the assistant would have
    learned from the choice is netted out. A step closed with no answer of its own is asked."""
    cs = store.read().get("changeset", changeset_id)
    if cs is None:
        raise StoreError(f"there is no changeset {changeset_id}")
    outcomes = cs.data["ops"]
    if 0 <= index < len(outcomes) and outcomes[index].get("lapsed"):
        held_lapse.ask_again(store, changeset_id, index)
        return
    if (
        not 0 <= index < len(outcomes)
        or outcomes[index]["reason"] != DECLINED_REASON
        or outcomes[index]["status"] != "undone"
    ):
        raise StoreError("that item wasn't kept as it was")
    outcome = outcomes[index]
    # What went with its no, asking nothing of its own, comes back with it.
    with_it = [o for o in outcomes if o.get("waits_for") == index and o["status"] == "undone"]
    for each in (outcome, *(o for o in with_it if o["reason"] == DECLINED_REASON)):
        each.update(status="held", reason=each.pop("held_reason", None))
    offer = sender_link.is_offer(outcome)
    asked = _wait_on_sender_again(store, outcomes, index) if offer else []
    with store.transaction() as tx:
        w = WriteContext(actor="pm", trust="trusted", op="changeset.undecline")
        for qid in dict.fromkeys(asked):
            question = tx.get("question", qid)
            if question is not None and question.data["status"] == "open":
                tx.update("question", qid, {"status": "dropped"}, w, read_version=question.version)
        if offer:
            kept = sender_link.answered_no(tx, outcome["op"]["person"], outcome["op"]["value"])
            if kept is not None:
                tx.delete("fact", kept.id, w, read_version=kept.version)
        tx.update(
            "changeset",
            changeset_id,
            {"ops": outcomes, "status": "held"},
            WriteContext(actor="pm", trust="trusted", op="changeset.undecline"),
            read_version=cs.version,
        )
    # The correction of this step: several kept as they were in one answer have one each.
    target = outcome["op"].get("id") or outcome["op"].get("question")
    learn.net_out(store, "held_declined", [changeset_id, *([target] if target else [])], every=True)


def pick_owner(store: Store, question_id: str, person: str) -> None:
    """Answer a "Pick an owner" question: the held action gets its first owner and opens."""
    q = store.read().get("question", question_id)
    if q is None or (q.data.get("resolves") or {}).get("kind") != "owner":
        raise StoreError("that question isn't asking for an owner")
    action_id = q.data["resolves"]["action"]
    w = WriteContext(actor="pm", trust="trusted", op="action.assign")
    with store.transaction() as tx:
        if tx.get("person", person) is None:
            raise StoreError(f"there is no person {person}")
        a = tx.get("action", action_id)
        if a is None:
            raise StoreError("the action this question asked about was undone, so there is nothing to give an owner")
        now_q = tx.get("question", question_id)
        if now_q is None or now_q.data.get("status") != "open" or a.data.get("status") != "held":
            raise StoreError("this was already answered, so nothing was changed")
        tx.update("action", action_id, {"owners": [{"person": person}], "status": "open"}, w, read_version=a.version)
        tx.update("question", question_id, {"status": "answered", "answer": person}, w, read_version=now_q.version)
        _record_routed(
            tx, store.plugins.cfg, datetime.now(UTC), q.data["resolves"].get("changeset"), question_id, person, None
        )


#: The name a fold's changes are written under in the ledger. Undoing it reopens the owner question too, which
#: undoing any other op leaves as the person answered it.
FOLD_OP = "action.fold"


def fold_unowned(
    store: Store,
    cfg: Config,
    changeset_id: str,
    index: int,
    into: str,
    read_version: int,
    *,
    now: datetime | None = None,
) -> str:
    """Add an action that waits for an owner to the open action it nearly repeats, as one change with Undo. The held
    action is closed as dropped and its "Pick an owner" question with it, the target's notes gain a line with the
    held action's text and the words it came from, and a `held_declined` signal records the person's choice, naming
    the action it went into. `read_version` is the target's version as the person saw it. Returns the new changeset."""
    now = now or datetime.now(UTC)
    cs = store.read().get("changeset", changeset_id)
    if cs is None:
        raise StoreError(f"there is no changeset {changeset_id}")
    outcomes = cs.data["ops"]
    outcome = outcomes[index] if 0 <= index < len(outcomes) else None
    held_id = next((r["id"] for r in (outcome or {}).get("records", []) if r["kind"] == "action"), None)
    qid = (outcome or {}).get("question")
    if outcome is None or outcome["op"].get("op") != "action.add" or outcome["status"] != "applied" or not held_id:
        raise StoreError("that item isn't an action waiting for an owner")
    words = cfg.language.messages
    with store.transaction() as tx:
        held = tx.get("action", held_id)
        question = tx.get("question", qid) if qid else None
        if held is None or held.data["status"] != "held" or question is None or question.data["status"] != "open":
            raise StoreError("that action isn't waiting for an owner any more")
        target = tx.get("action", into)
        if target is None or into == held_id:
            raise StoreError(f"there is no other action {into}")
        if target.data["status"] != "open":
            raise StoreError(f"action {into} isn't open")
        if target.version != read_version:
            raise StoreError(f"action {into} changed since it was read")
        cs_id = tx.new_id("changeset")
        summary = "Combined two to-dos"
        request = tx.create(
            "request",
            {
                "task": "notes",
                "origin": "pm",
                "state": "done",
                "note": summary,
                "created_at": store.clock(),
                "changeset": cs_id,
            },
            WriteContext("pm", "trusted", "screen.request"),
        )
        w = WriteContext("pm", "trusted", f"{FOLD_OP}#0", cs_id, request.id)
        quote = ((held.data.get("evidence") or {}).get("quote")) or ""
        line = words.folded_note.format(text=held.data["text"], quote=quote)
        notes = f"{target.data['notes']}\n{line}" if target.data.get("notes") else line
        whose = merged_todo.outside_fields(tx, target, held, {"notes": notes})
        write_worded(tx, "action", into, {"notes": notes}, w, whose, target.version)
        reason = words.folded_reason.format(text=target.data["text"])
        ended = {"status": "dropped", "dropped_reason": reason}
        quoted = _names_a_stranger(tx, into)
        write_worded(tx, "action", held_id, ended, w, quoted, held.version)
        write_worded(tx, "question", qid, ended, w, quoted, question.version)
        ended_questions.end(tx, held_id, w, done=False, merged_into=into)
        learn.record(
            tx,
            store.plugins.cfg,
            {
                "kind": "held_declined",
                "refs": [changeset_id, held_id, into],
                "changeset": changeset_id,
                "run": cs.data.get("run"),
                "note": f"{into}: {target.data['text']}",
                "at": now.isoformat(),
            },
            WriteContext(actor="pm", trust="trusted", op="held_declined"),
            now,
        )
        records = [{"kind": "action", "id": held_id}, {"kind": "action", "id": into}, {"kind": "question", "id": qid}]
        done = OpOutcome(0, {"op": FOLD_OP, "id": held_id, "into": into}, "applied", "op0", records=records)
        tx.create(
            "changeset",
            {
                "request": request.id,
                "summary": summary,
                "ops": [asdict(done)],
                "status": "applied",
                "trust": "trusted",
                "reviewed": True,
                "reviewed_by": "app",
                "created_at": store.clock(),
            },
            WriteContext("engine", "trusted", "changeset.record"),
            record_id=cs_id,
        )
    store.plugins.publish("changeset.applied", applied_payload(store, cs_id), follows=cs_id)
    return cs_id


def _record_routed(
    tx: Tx,
    cfg: Config,
    now: datetime,
    changeset_id: str | None,
    question_id: str,
    person: str | None,
    name: str | None,
    *,
    also: Iterable[str] = (),
    learned: list[str] | None = None,
    start: int | None = None,
) -> None:
    """Record that the person said who a name or an owner is, and queue what the assistant learns from it. `also` are
    the other questions the same answer settled; `start` is where the ledger stood before the answer, so its Undo takes
    back everything between (`engine.reversal`). The signal is the last thing written."""
    w = WriteContext(actor="pm", trust="trusted", op="routed")
    if person is not None:
        _keep_alias(tx, cfg, person, name, w, question_id)
    made = tx.get("changeset", changeset_id) if changeset_id else None
    data = {
        "kind": "routed",
        "refs": [r for r in (changeset_id, question_id, person, *also) if r],
        "changeset": changeset_id,
        "run": made.data.get("run") if made is not None else None,
        "note": name,
        "at": now.isoformat(),
        **({"learned": learned} if learned else {}),
        **({"from_entry": start} if start is not None else {}),
    }
    learn.record(tx, cfg, data, w, now)


def _keep_alias(tx: Tx, cfg: Config, person_id: str, name: str | None, w: WriteContext, question: str) -> None:
    """A second spelling the person said is someone becomes an alias on that person, so one person's promises never
    split into two lists. Only a name of two or more words: a bare first name could later match the wrong person
    without anyone being asked. One that every side has its own of ("Mr Smith", "Aunt May") is kept with the side of
    the message the question was about, where `People.resolve` holds it; with no side to hold it to, it isn't kept."""
    from engine import name_asks

    spelled = " ".join((name or "").split())
    person = tx.get("person", person_id)
    if person is None or len(spelled.split()) < 2:
        return
    data = person.data
    new = spelled.casefold() not in {n.casefold() for n in [data["full_name"], *data.get("aliases", [])]}
    words = name_asks.NameWords(cfg)
    changes: dict[str, Any] = {}
    # A saved name whole is its person's on any side, unless a title or a family word starts it.
    whole = spelled.casefold() == data["full_name"].casefold() and not words.titled(spelled)
    if not words.in_full(spelled) and not whole:
        side = name_asks.side_of(tx, cfg, question)
        said = data.get("alias_sides") or []
        if side is not None and (spelled.casefold(), side) not in {(n["name"].casefold(), n["side"]) for n in said}:
            changes["alias_sides"] = [*said, {"name": spelled, "side": side}]
        elif side is None and len(sides.side_ids(tx, cfg)) > 1 and not provenance.sides_about(tx, cfg, person)[0]:
            return
    if new:
        changes["aliases"] = [*data.get("aliases", []), spelled]
    if changes:
        tx.update("person", person_id, changes, w, read_version=person.version)


def _question_name(store: Store, qid: str) -> str | None:
    q = store.read().get("question", qid)
    return (q.data.get("resolves") or {}).get("name") if q else None


def _substitute(op: OpModel, name: str, person: str) -> OpModel:
    if isinstance(op, ActionAddOp):
        return op.model_copy(
            update={
                key: [person if _same_name(o, name) else o for o in getattr(op, key)]
                for key in ("owners", "promised_to")
            }
        )
    if isinstance(op, QuestionAddOp) and _same_name(op.to, name):
        return op.model_copy(update={"to": person})
    if isinstance(op, ActDraftOp):
        named = [
            r.model_copy(update={"person": person}) if r.person and _same_name(r.person, name) else r
            for r in op.target.recipients
        ]
        return op.model_copy(update={"target": op.target.model_copy(update={"recipients": named})})
    return op


def _without_name(op: OpModel, name: str) -> OpModel:
    """The held step without a name the person said is a business, or left as it is written: a to-do is owed by and
    promised to people only, and its words keep the name. A question or a message to that name still needs a person to
    go to, so it can't be answered this way."""
    if isinstance(op, ActionAddOp):
        return op.model_copy(
            update={
                "owners": [o for o in op.owners if not _same_name(o, name)],
                "promised_to": [o for o in op.promised_to if not _same_name(o, name)],
            }
        )
    raise StoreError("a question or a message goes to a person: pick who at the business it is for")


def _org_named(store: Store, op: OpModel, organization: str) -> OpModel:
    """The held step naming the organization the person said it is (by id, which no name can be taken for)."""
    if store.read().get("organization", organization) is None:
        raise StoreError(f"there is no organization {organization}")
    if isinstance(op, PersonAddOp):
        return op.model_copy(update={"org": organization})
    if isinstance(op, RecordSetOp) and op.field == _ORG_FIELDS.get(op.kind):
        return op.model_copy(update={"value": organization})
    if isinstance(op, ProjectAddOp):
        return op.model_copy(update={"organization": organization})
    raise StoreError("that step doesn't name an organization")


# ---- undo ------------------------------------------------------------------------------------------------------------


@dataclass
class UndoReport:
    restored: list[int] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    #: The acts this change (or a note drafted because of it) made that the undo left in place, each with where it
    #: stands: "sent" (it went out), "unsure" (it may have gone out) or "can_go" (approved, or waiting for a new yes
    #: or a retry, so it can still go out unless the person withdraws it).
    kept: list[dict[str, Any]] = field(default_factory=list)
    #: The fields an undone join of two entries could not put back, because they were changed since, and the company a
    #: to-do came with that is used or was changed since, so it stays: {kind, id, field}.
    left: list[dict[str, str]] = field(default_factory=list)


#: Why an Undo leaves who may read an area as it is, when only the settings can give it back.
READERS_STAY = "who may read an area is changed on the area's own page"


def _opens_an_area(tx: Tx, entries: list[dict[str, Any]]) -> bool:
    """Whether undoing these entries would take away a level made for an area that it has now, which would let every
    account it keeps out read the area again, those the person left out since among them."""
    from engine.ai.router import AREA_LEVEL

    for e in entries:
        if (e["kind"], e["field"]) != ("project", "content_levels"):
            continue
        current = tx.get("project", e["record_id"])
        now = {
            lv for lv in (current.data.get("content_levels") if current else None) or [] if lv.startswith(AREA_LEVEL)
        }
        if now - set(e["before"] or []):
            return True
    return False


def undo(
    store: Store, changeset_id: str, indices: list[int] | None = None, *, settings_back: bool = False
) -> UndoReport:
    """Undo applied ops of a changeset by group: all or nothing within a group, skipping a group with a conflict. A
    join of two entries for one person is taken back field by field instead (`person_same.take_back`). Who may read an
    area is given back in the settings first (`settings_back`, `area_readers.take_back`); the area keeps its level."""
    with store.transaction() as tx:
        report, after = undo_in(store, tx, changeset_id, indices, settings_back=settings_back)
    after()
    return report


def undo_in(
    store: Store, tx: Tx, changeset_id: str, indices: list[int] | None = None, *, settings_back: bool = False
) -> tuple[UndoReport, Callable[[], None]]:
    """`undo` inside a transaction the caller holds, so it commits or rolls back with the caller's other changes.
    Returns the report and what is left to do once the transaction has ended: telling the plugins, and undoing the notes
    that were drafted because of the change. That step completes the report."""
    from engine import organization_same, person_same

    cs = tx.get("changeset", changeset_id)
    if cs is None:
        raise StoreError(f"there is no changeset {changeset_id}")
    outcomes = cs.data["ops"]
    wanted = [o for o in outcomes if o["status"] == "applied" and (indices is None or o["index"] in indices)]
    groups: dict[str, list[dict[str, Any]]] = {}
    for o in outcomes:
        if o["status"] == "applied":
            groups.setdefault(o["group"], []).append(o)
    # Newest first, so a later op that refers to what an earlier one made is undone before it.
    chosen = sorted({o["group"] for o in wanted}, key=lambda g: -max(o["index"] for o in groups[g]))
    report = UndoReport()
    entries = _not_yet_undone(tx.changes_of(changeset_id))
    then: list[Callable[[], None]] = []
    for group in chosen:
        members = groups[group]
        idx = {o["index"] for o in members}
        same = members[0]["op"] if members[0]["op"].get("op") == person_same.OP and len(members) == 1 else None
        if same is not None:
            rows = [e for e in entries if _op_index(e["op"]) in idx]
            if why := redactions.undo_problem(tx, rows) or person_same.undo_problem(tx, same):
                report.skipped.append({"ops": sorted(idx), "reason": why})
                continue
            took = WriteContext(actor="pm", trust="trusted", op="undo", changeset=changeset_id)
            report.left += person_same.take_back(tx, rows, same, took)
            for o in members:
                o["status"] = "undone"
                report.restored.append(o["index"])
            continue
        if any(o["op"].get("op") == "area.reader" for o in members):
            if not settings_back:
                report.skipped.append({"ops": sorted(idx), "reason": READERS_STAY})
                continue
            for o in members:
                o["status"] = "undone"
                report.restored.append(o["index"])
            continue
        w = WriteContext(actor="pm", trust="trusted", op="undo", changeset=changeset_id)
        if any(o.get("settled") for o in members):
            # Who a name is was known because of this step: what it settled is asked again, together with it or not.
            before = copy.deepcopy(outcomes)
            try:
                with tx.part():
                    after_settled = added_settles.take_back(store, tx, changeset_id, outcomes, members)
                    entries = _not_yet_undone(tx.changes_of(changeset_id))
                    mine, conflict = _undoing(store, tx, entries, idx)
                    if conflict:
                        raise StoreError(conflict)
                    stayed = _take_back(tx, mine, w)
            except StoreError as why:
                for o, was in zip(outcomes, before, strict=True):
                    o.clear()
                    o.update(was)
                entries = _not_yet_undone(tx.changes_of(changeset_id))
                report.skipped.append({"ops": sorted(idx), "reason": str(why)})
                continue
            then += after_settled
            report.left += stayed
            for o in members:
                o["status"] = "undone"
                report.restored.append(o["index"])
            continue
        one = members[0]["op"] if members[0]["op"].get("op") == organization_same.OP and len(members) == 1 else None
        if one is not None:
            # What still waits for the person is put back step by step; an answer given since is no change of the join.
            rows = [e for e in entries if _op_index(e["op"]) in idx]
            mine, conflict = _undoing(store, tx, [e for e in rows if e["kind"] != "changeset"], idx)
            conflict = organization_same.undo_problem(tx, one) or conflict
        else:
            mine, conflict = _undoing(store, tx, entries, idx)
        if conflict:
            report.skipped.append({"ops": sorted(idx), "reason": conflict})
            continue
        if one is not None:
            mine = replace(mine, rows=organization_same.bring_back(tx, one, rows, w))
        report.left += _take_back(tx, mine, w)
        for o in members:
            o["status"] = "undone"
            report.restored.append(o["index"])
    remaining = [o for o in outcomes if o["status"] in ("applied", "held")]
    status = "undone" if not remaining else ("partly_undone" if report.restored else cs.data["status"])
    tx.update(
        "changeset",
        changeset_id,
        {"ops": outcomes, "status": status},
        WriteContext(actor="pm", trust="trusted", op="changeset.undo"),
        read_version=cs.version,
    )

    def after() -> None:
        for step in then:
            step()
        if report.restored:
            store.plugins.publish(
                "changeset.undone", {"id": changeset_id, "ops": report.restored}, follows=changeset_id
            )
            _undo_followups(store, cs.data.get("followups") or [], outcomes, report)
        if report.skipped:
            report.kept = _kept_acts(store, [changeset_id, *(cs.data.get("followups") or [])])

    return report, after


def _undoing(
    store: Store, tx: Tx, entries: list[dict[str, Any]], idx: set[int]
) -> tuple[companies.Undoing, str | None]:
    """What undoing these steps of a change reverts, and why it can't be, or None."""
    wrote = _with_draft_edits(store, tx, _with_answers(store, tx, [e for e in entries if _op_index(e["op"]) in idx]))
    said = fact_join.said_by_others(tx, wrote)
    wrote = [e for e in wrote if e["kind"] != "fact" or e["record_id"] not in said]
    undoing = replace(companies.undoing(tx, wrote, store.plugins._referrers(tx)), said=said)
    mine = undoing.rows
    conflict = (
        acts.undo_problem(tx, mine)
        or action_work.undo_problem(tx, mine)
        or redactions.undo_problem(tx, mine)
        or (READERS_STAY if _opens_an_area(tx, mine) else None)
        or _conflict(tx, mine)
        or _breaks_rules(store, tx, mine, leaving={("person", person) for person, _ in undoing.leave})
    )
    return undoing, conflict


def _take_back(tx: Tx, undoing: companies.Undoing, w: WriteContext) -> list[dict[str, str]]:
    """Revert what undoing some steps reverts. Returns what stays although they made it, as `UndoReport.left`."""
    for person, org in undoing.leave:
        companies.leave(tx, person, org, w)
    _revert(tx, undoing.rows, w)
    for fact, sources in undoing.said.items():
        fact_join.rest_on(tx, fact, sources, w)
    return [{"kind": "organization", "id": org, "field": "name"} for org in undoing.stay]


#: Where an act an undo left stands, by its status. A draft, a withdrawn or an undone act isn't listed.
_KEPT_STATE = {
    "sent": "sent",
    "sending": "unsure",
    "uncertain": "unsure",
    "approved": "can_go",
    "failed": "can_go",
    "stale": "can_go",
}


def _kept_acts(store: Store, changeset_ids: list[str]) -> list[dict[str, Any]]:
    """The acts these changes made that are still there after an undo and have moved on from a draft, each by its id
    with where it stands, so the person is told which already went and which can still go."""
    view = store.read()
    made: list[str] = []
    for cid in changeset_ids:
        if view.get("changeset", cid) is None:
            continue
        for e in view.changes_of(cid):
            if e["kind"] == "act" and e["version"] == 1 and e["record_id"] not in made:
                made.append(e["record_id"])
    kept = []
    for rid in made:
        act = view.get("act", rid)
        state = _KEPT_STATE.get(act.data["status"]) if act is not None else None
        if state:
            kept.append({"act": rid, "state": state})
    return kept


def _undo_followups(store: Store, followups: list[str], outcomes: list[dict[str, Any]], report: UndoReport) -> None:
    """When the drops of a change no longer stand, the notes drafted because of them go too: each follow-up change is
    undone, except one whose act has moved on (approved or sent), which stays and is reported as skipped."""
    if not followups or any(o["status"] == "applied" and o["op"].get("op") == "action.drop" for o in outcomes):
        return
    if not any(
        o["status"] == "undone" and o["op"].get("op") == "action.drop" and o["index"] in report.restored
        for o in outcomes
    ):
        return
    for followup in followups:
        if store.read().get("changeset", followup) is None:
            continue
        for skipped in undo(store, followup).skipped:
            report.skipped.append({**skipped, "changeset": followup})


def _with_draft_edits(store: Store, tx: Tx, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What undoing an op reverts when it drafted an act that is still an unsent draft: the act's later changes too (the
    person rewording it, a yes the rewording cleared), so the draft is taken away whatever was done to it since. Only an
    act these entries created is reached, by its id; an act that has moved on (approved, sent, withdrawn) keeps its
    later changes out, and the undo is refused for it as before."""
    created = {e["record_id"] for e in entries if e["kind"] == "act" and e["version"] == 1}
    if not created:
        return entries
    seen = {e["seq"] for e in entries}
    kept = list(entries)
    for rid in sorted(created):
        current = tx.get("act", rid, include_deleted=True)
        if current is None or current.deleted or current.data["status"] != "draft":
            continue
        for e in store.read().ledger(kind="act", record_id=rid):
            if e["seq"] not in seen:
                kept.append(e)
                seen.add(e["seq"])
    return kept


#: The person's answer to a routing question writes its choice onto the op's own record under this op name.
ANSWER_OPS = ("action.assign",)


def _with_answers(store: Store, tx: Tx, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What undoing an op reverts: its own ledger entries, without the routing question it waited on (the person's
    answer stands, and other ops may share the question), and with the person's answer written onto the op's own
    records (an owner picked), which belongs to the op and would otherwise read as a later change."""
    kept = []
    # A question that closed with the to-do the op ended comes back with it, unless something changed it since.
    ended = {
        (e["record_id"], e["version"])
        for e in entries
        if e["kind"] == "question" and e["field"] == "dropped_reason" and e["after"] in ended_questions.REASONS
    }
    for e in entries:
        if (e["record_id"], e["version"]) in ended and e["kind"] == "question":
            q = tx.get("question", e["record_id"], include_deleted=True)
            if q is not None and q.version == e["version"]:
                kept.append(e)
            continue
        if e["kind"] == "question" and not e["op"].startswith((f"{FOLD_OP}#", "question.drop")):
            q = tx.get("question", e["record_id"], include_deleted=True)
            if q is not None and q.data.get("kind") == "routing" and not _unanswered_owner_question(q):
                continue
        kept.append(e)
    # Only an answer to the op's own question belongs to it: an owner picked for an action this op made. An answer
    # given for an action that existed before stays, whatever later op is undone.
    created = {(e["kind"], e["record_id"]) for e in kept if e["kind"] != "question" and e["version"] == 1}
    seen = {e["seq"] for e in kept}
    for kind, rid in sorted(created):
        # An answer taken back since is no longer part of what the op left.
        for e in _not_yet_undone(store.read().ledger(kind=kind, record_id=rid), ("undo", "changeset.unrelease")):
            if e["op"] in ANSWER_OPS and e["seq"] not in seen:
                kept.append(e)
    return kept


def _unanswered_owner_question(q: Any) -> bool:
    """Whether a "Pick an owner" question is still waiting: it belongs to the one action it asks about, so undoing
    the op that made that action takes the question away too."""
    return (q.data.get("resolves") or {}).get("kind") == "owner" and q.data.get("status") in ("open", "sent")


def _breaks_rules(
    store: Store, tx: Tx, entries: list[dict[str, Any]], leaving: Collection[tuple[str, str]] = ()
) -> str | None:
    """Why undoing these entries would break a rule the records declare, or None: bringing back a record whose unique
    values another live record now has, or removing a record something else still refers to (`leaving` stop doing so
    with the undo)."""
    touched = {(e["kind"], e["record_id"]) for e in entries}
    for kind, rid in sorted(touched):
        current = tx.get(kind, rid, include_deleted=True)
        model = store.plugins.records.get(kind)
        if current is None or model is None:
            continue
        rows = [e for e in entries if (e["kind"], e["record_id"]) == (kind, rid)]
        if current.deleted and any(r["field"] is None and r["version"] == current.version for r in rows):
            for group in model.unique:
                equals = {f: current.data.get(f) for f in group}
                if [s for s in tx.find(kind, equals) if s.id != rid]:
                    shown = ", ".join(f"{f}={v}" for f, v in equals.items())
                    return f"another {kind} now has {shown}"
        elif not current.deleted and any(r["version"] == 1 for r in rows):
            users = [u for u in store.plugins._referrers(tx)(kind, rid) if u not in touched and u not in leaving]
            if users:
                return f"{kind} {rid} is now referred to by {users[0][0]} {users[0][1]}"
    return None


NO_LONGER_APPLIES = "This no longer applies"
CHANGED_SINCE = "you changed it yourself since this came in, so it stays as you have it"


def _changed_by_person_since(
    view: Any, changeset_id: str, op: OpModel, would: dict[tuple[str, str], set[str]] | None = None
) -> bool:
    """Whether the person changed what a held op would change after the change it came in with was saved. Their Keep
    of another op of that same change is not one, nor taking back their Keep of it: both are what they said yes to,
    not a change of their own. `would` is what the op would write now ({(kind, id): fields}); without it, any change
    of theirs to the record the op names counts."""
    target = _changed_record(op) or _named_record(op)
    first = view.ledger(kind="changeset", record_id=changeset_id)
    if not first:
        return False
    since = first[0]["seq"]
    if isinstance(op, RecordSetOp) and target is not None:
        targets: dict[tuple[str, str], set[str] | None] = {target: {op.field}}
    elif would:
        targets = {key: set(fields) for key, fields in would.items()}
    elif target is not None:
        targets = {target: None}
    else:
        return False
    for (kind, record_id), fields in targets.items():
        rows = view.ledger(kind=kind, record_id=record_id, fields=sorted(fields) if fields else None)
        mine = [
            row
            for row in rows
            if row["seq"] > since
            and _persons_write(view, row)
            and not (row.get("op") == "undo" and row.get("changeset") == changeset_id)
        ]
        if not mine:
            continue
        if not fields:
            return True
        # A change the person made and then undid leaves the field as the change found it: nothing of theirs to keep.
        found = view.get(kind, record_id)
        if found is None:
            return True
        for name in fields:
            theirs = [row for row in mine if row.get("field") == name]
            if theirs and found.data.get(name) != theirs[0].get("before"):
                return True
    return False


def _would_write(store: Any, ctx: Context, op: OpModel) -> dict[tuple[str, str], set[str]] | None:
    """What a held op would change now, from a dry run rolled back at once: {(kind, id): fields}, or None when it
    can't be tried (the Keep's own checks then report why)."""
    got: dict[tuple[str, str], set[str]] = {}
    try:
        with store.tried() as tx:
            start = len(tx.pending)
            _apply_op(tx, op, _on_trial(ctx, ctx.people), _wctx(ctx, "dry-run", 0, op), datetime.now(UTC).date())
            got = _changed_in_dry_run(tx.pending, start)
        return got
    except (Exception, SystemExit):
        return None


def _named_record(op: OpModel) -> tuple[str, str] | None:
    """The record an op names by its own kind and id (`action.tie` names a to-do, `person.away` a person)."""
    kind = op.op.rsplit("/", 1)[-1].split(".", 1)[0]
    record_id = getattr(op, "person", None) if kind == "person" else getattr(op, "id", None)
    return (kind, record_id) if isinstance(record_id, str) and record_id else None


def _target_refusals(op: OpModel, ctx: Context, parser: Any) -> list[str]:
    """Why an op waiting for the person can't be applied now because what it changes is gone or has moved on: the
    target checks a first apply makes, and nothing else (its evidence was checked when it came in)."""
    cs = parser.validate_python(
        {"ops": [op.model_dump(mode="json", exclude_none=True)]}, context={"op_models": ctx.store.plugins.ops}
    )
    allowed = replace(ctx, allowed_ops=(op.op,))
    return [p.message for p in check(cs, allowed) if p.check == "targets" and p.severity == "refuse"]


def _not_yet_undone(entries: list[dict[str, Any]], by: tuple[str, ...] = ("undo",)) -> list[dict[str, Any]]:
    """A change's ledger entries less those an earlier undo of the same change already reverted. An undo row that took
    the whole record away or brought it back (a row with no field) reverts every row on that record before it. An undo
    row on a field put it back to what the oldest row it reverted started from: it reverts the newest rows on that
    field before it, back to and including the one that started from that value (every one, when none did). So a yes
    that was taken back and given again is taken back as it was given the second time, without the first time's rows
    in the way; undoing one part leaves another part's fields on that record to be put back when that part is undone;
    and of two parts that wrote one field, undoing the later one leaves the earlier one to be put back. `by` are the
    ops that take something back."""
    whole: dict[tuple[str, str], int] = {}
    live: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    gone: set[int] = set()
    for e in sorted(entries, key=lambda e: e["seq"]):
        if e["op"] in by and e["field"] is None:
            key = (e["kind"], e["record_id"])
            whole[key] = max(whole.get(key, 0), e["seq"])
            continue
        if e["field"] is None:
            continue
        one = (e["kind"], e["record_id"], e["field"])
        if e["op"] not in by:
            live.setdefault(one, []).append(e)
            continue
        rows = live.get(one, [])
        start = next((i for i in range(len(rows) - 1, -1, -1) if rows[i]["before"] == e["after"]), 0)
        gone.update(r["seq"] for r in rows[start:])
        live[one] = rows[:start]
    return [e for e in entries if e["seq"] not in gone and e["seq"] > whole.get((e["kind"], e["record_id"]), 0)]


def _op_index(op_name: str) -> int | None:
    _, _, idx = op_name.rpartition("#")
    return int(idx) if idx.isdigit() else None


def _conflict(tx: Tx, entries: list[dict[str, Any]]) -> str | None:
    """Why undoing these entries would overwrite a later change, or None. A field written again since counts only
    while it holds something other than what these entries set: a later change that was itself undone has left it as
    they left it, and so has a join of two entries for one person, which only names them by the id that stayed."""
    from engine.person_same import followed

    by_record: dict[tuple[str, str], dict[str, Any]] = {}
    for e in entries:
        key = (e["kind"], e["record_id"])
        cur = by_record.setdefault(key, {"version": 0, "fields": set(), "set_to": {}})
        cur["version"] = max(cur["version"], e["version"])
        if e["field"]:
            cur["fields"].add(e["field"])
            cur["set_to"][e["field"]] = e["after"]
    for (kind, rid), info in by_record.items():
        current = tx.get(kind, rid, include_deleted=True)
        if current is None:
            continue
        if current.version > info["version"]:
            later = tx.sql(
                "SELECT field FROM ledger WHERE kind=? AND record_id=? AND version>? AND field IS NOT NULL",
                (kind, rid, info["version"]),
            ).fetchall()
            # Having looked at an entry is no change of it.
            clash = {
                f
                for f in ({r["field"] for r in later} & info["fields"]) - ({"seen_at"} if kind == "person" else set())
                if current.data.get(f) not in (info["set_to"].get(f), followed(tx, info["set_to"].get(f)))
            }
            if clash or current.deleted:
                return f"{kind} {rid} changed since ({', '.join(sorted(clash)) or 'deleted'})"
    return None


def _revert(tx: Tx, entries: list[dict[str, Any]], w: WriteContext) -> None:
    """Put every record these ledger entries wrote back to what it was before them, written as `w`."""
    from engine.person_same import followed

    by_record: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for e in entries:
        by_record.setdefault((e["kind"], e["record_id"]), []).append(e)
    for (kind, rid), rows in by_record.items():
        current = tx.get(kind, rid, include_deleted=True)
        if current is None:
            continue
        if current.deleted:
            # This changeset deleted it (its last row is the delete): bring it back under its own id.
            if any(r["field"] is None and r["version"] == current.version for r in rows):
                tx.undelete(kind, rid, w, read_version=current.version)
                named_now(tx, kind, rid, w)
            continue
        created = any(r["version"] == 1 for r in rows)
        if created:
            tx.delete(kind, rid, w, read_version=current.version)
            continue
        before: dict[str, Any] = {}
        for r in sorted(rows, key=lambda r: r["seq"]):
            if r["field"] and r["field"] not in before:
                before[r["field"]] = followed(tx, r["before"])
        tx.update(kind, rid, before, w, read_version=current.version)


def named_now(tx: Tx, kind: str, record_id: str, w: WriteContext) -> None:
    """A record just brought back names people as they are now: an entry that was joined into another while the record
    was away is named by the one that stayed."""
    from engine import person_same

    back = tx.get(kind, record_id)
    if back is None or kind in person_same.HISTORY:
        return
    changes = {f: new for f, v in back.data.items() if f != "same_as" and (new := person_same.followed(tx, v)) is not v}
    if changes:
        tx.update(kind, record_id, changes, w, read_version=back.version)


def move_stage(store: Store, op: StageMoveOp, *, actor: Literal["pm", "rule"] = "pm") -> str:
    """A person's explicit move or a deterministic rule's move, through the same op and ledger."""
    from engine.stages import apply_move

    with store.transaction() as tx:
        cs_id = tx.new_id("changeset")
        request = tx.create(
            "request",
            {
                "task": "notes",
                "origin": "pm" if actor == "pm" else "schedule",
                "state": "done",
                "created_at": store.clock(),
                "changeset": cs_id,
            },
            WriteContext(actor, "trusted", "stage.request"),
        )
        source = {"rule": f"stages/{op.record.kind}/{op.to}"} if actor == "rule" else None
        w = WriteContext(actor, "trusted", "stage.move#0", cs_id, request.id, source)
        records = apply_move(store, tx, op, w)
        tx.create(
            "changeset",
            {
                "request": request.id,
                "ops": [asdict(OpOutcome(0, op.model_dump(mode="json"), "applied", "op0", records=records))],
                "status": "applied",
                "trust": "trusted",
                "reviewed": actor == "pm",
                "reviewed_by": "person" if actor == "pm" else None,
                "created_at": store.clock(),
            },
            WriteContext("engine", "trusted", "changeset.record"),
            record_id=cs_id,
        )
    store.plugins.publish("changeset.applied", applied_payload(store, cs_id), follows=cs_id)
    return cs_id


def apply_as_person(
    store: Store,
    cfg: Config,
    ops: list[dict[str, Any]],
    summary: str,
    task: str = "notes",
    note: str = "",
    *,
    all_or_nothing: bool = True,
    corrections: bool = True,
    side_removal: bool = False,
    merging: str | None = None,
    merged_in: str | None = None,
    edit_signals: str = "each",
    answering: bool = False,
    still: Callable[[Tx], str | None] | None = None,
    about: dict[str, str] | None = None,
) -> str:
    """Apply ops the person made on screen (an edit, a review's choices) as theirs. Returns the changeset id. `note` is
    words the person wrote with the change, which an op may quote as its evidence. One op the applier refuses leaves
    every op of the change unapplied (`all_or_nothing`): the refusal is raised, so whoever called says it failed, and
    then nothing of it may have been saved. With `corrections` off, a drop writes no correction.
    `side_removal` marks the person removing a side, the one change that may move or end a side's anchor.
    `merging` names the to-do another is merged into, and `merged_in` that other (`Context.merging`).
    `edit_signals` says how many `edited` signals the change writes (`Context.edit_signals`), and `answering` that the
    change is part of the person's own answer to who somebody is (`Context.answering`). `still` says, as the change is
    written, why what the person saw is no longer so (`Context.still`). `about` is the record the change
    follows from (a kind and an id), kept on its request."""
    from engine.names import People
    from engine.ops import CHANGESET

    changeset = CHANGESET.validate_python({"summary": summary, "ops": ops}, context={"op_models": store.plugins.ops})
    with store.transaction() as tx:
        request = tx.create(
            "request",
            {
                "task": task,
                "origin": "pm",
                "state": "done",
                "note": summary,
                "created_at": store.clock(),
                **({"about": about} if about else {}),
            },
            WriteContext("pm", "trusted", "screen.request"),
        )
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        tuple(store.plugins.ops),
        Inputs(request.id, None, "", note, "trusted"),
        confirmed_by_pm=True,
        actor="pm",
        corrections=corrections,
        side_removal=side_removal,
        merging=merging,
        merged_in=merged_in,
        edit_signals=edit_signals,
        answering=answering,
        still=still,
    )

    def link(tx: Tx, cs_id: str) -> None:
        """The request names its change from the moment the change is recorded, a refused one too, so a refusal is
        never read as something the person did (`change_rows.never_done`)."""
        current = tx.get("request", request.id)
        tx.update(
            "request",
            request.id,
            {"changeset": cs_id},
            WriteContext("engine", "trusted", "screen.request"),
            read_version=current.version,
        )

    cs_id = apply_changeset(
        changeset,
        [],
        ctx,
        run=None,
        extra={"reviewed": True, "reviewed_by": "person"},
        all_or_nothing=all_or_nothing,
        finish=link,
    )
    refused = [o for o in store.read().get("changeset", cs_id).data["ops"] if o["status"] == "refused"]
    if refused:
        reasons = [str(o.get("reason") or "") for o in refused]
        # The reason of the op that was refused itself, not of one that was only in the same change.
        own = next((r for r in reasons if not r.startswith(REFUSED_WITH)), reasons[0].removeprefix(REFUSED_WITH))
        raise StoreError(own or "that couldn't be done")
    return cs_id


def apply_for_publisher(store: Store, cfg: Config, op: dict[str, Any], summary: str) -> str:
    """Apply one state change of an outward act as the publisher's own (design 6.12): a changeset in the ledger like any
    other, whose op only the publisher may write. Returns the changeset id; raises StoreError when the op is refused,
    and the act is left as it was."""
    from engine.ops import CHANGESET

    changeset = CHANGESET.validate_python({"summary": summary, "ops": [op]}, context={"op_models": store.plugins.ops})
    with store.transaction() as tx:
        request = tx.create(
            "request",
            {"task": "notes", "origin": "schedule", "state": "done", "note": summary, "created_at": store.clock()},
            WriteContext("publisher", "trusted", "publisher.request"),
        )
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        tuple(sorted(ACT_PUBLISHER_OPS)),
        Inputs(request.id, None, "", "", "trusted"),
        actor="publisher",
        via="publisher",
    )
    cs_id = apply_changeset(changeset, [], ctx, run=None, extra={"reviewed": False})
    outcome = store.read().get("changeset", cs_id).data["ops"][0]
    if outcome["status"] != "applied":
        raise StoreError(outcome.get("reason") or "that couldn't be done")
    with store.transaction() as tx:
        current = tx.get("request", request.id)
        tx.update(
            "request",
            request.id,
            {"changeset": cs_id},
            WriteContext("publisher", "trusted", "publisher.request"),
            read_version=current.version,
        )
    return cs_id


def apply_for_absence(store: Store, cfg: Config, ops: list[dict[str, Any]], summary: str) -> str:
    """Apply the days away the engine read from an absence calendar (design 5.1) as one change with Undo: a changeset in
    the ledger like any other, whose ops only the absence reading may write. What it read came from outside, so the
    change is marked untrusted. Returns the changeset id; raises
    StoreError when every op is refused."""
    from engine.names import People
    from engine.ops import CHANGESET

    changeset = CHANGESET.validate_python({"summary": summary, "ops": ops}, context={"op_models": store.plugins.ops})
    with store.transaction() as tx:
        request = tx.create(
            "request",
            {"task": "notes", "origin": "schedule", "state": "done", "note": summary, "created_at": store.clock()},
            WriteContext("absence", "untrusted", "absence.request"),
        )
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        ("away.read",),
        Inputs(request.id, None, "", "", "untrusted"),
        actor="absence",
        via="absence",
    )
    cs_id = apply_changeset(changeset, [], ctx, run=None, extra={"reviewed": False})
    with store.transaction() as tx:
        current = tx.get("request", request.id)
        tx.update(
            "request",
            request.id,
            {"changeset": cs_id},
            WriteContext("absence", "untrusted", "absence.request"),
            read_version=current.version,
        )
    return cs_id


#: The person's own ops the engine may use for its upkeep, each only as `apply_as_engine` allows.
ENGINE_OPS = ("record.edit", "record.delete", "area.reader")


def _own_upkeep(store: Store, op: dict[str, Any]) -> bool:
    """An edit of what the assistant learned, closing an area to an account (never letting one read it), or closing a
    question whose to-do has ended, or setting aside a password or a code learned from outside or asked of someone, or
    taking off a reminder set from deleted mail."""
    if op["op"] == "area.reader":
        return not op["may_read"] and op.get("content_levels") is None
    if op["op"] == "record.edit" and op["record"]["kind"] == "question":
        return ended_questions.upkeep(store.read(), op) or secrets_sweep.upkeep(store, op)
    if op["op"] in ("record.delete", "record.edit") and op["record"]["kind"] == "fact":
        return secrets_sweep.upkeep(store, op) or deleted_reminders.upkeep(store, op)
    if op["op"] == "record.edit" and op["record"]["kind"] == "action":
        return deleted_reminders.upkeep(store, op)
    return op["op"] == "record.edit" and op["record"]["kind"] in (*knowledge.KINDS, "rule")


def apply_as_engine(
    store: Store, cfg: Config, ops: list[dict[str, Any]], summary: str, *, via: str, topic: str = ""
) -> str:
    """Apply the engine's own upkeep (`record.edit` on what the assistant learned or on a question whose to-do ended,
    and an area closed to an account nobody ticked, and nothing else) as one change with Undo, in the ledger like any
    other. `topic` is what it did in a few words, which names it in the lists; without one its summary does. Returns
    the changeset id; raises StoreError for any other op, and when one is refused."""
    from engine.names import People
    from engine.ops import CHANGESET

    if not all(_own_upkeep(store, o) for o in ops):
        raise StoreError(
            "the engine changes only what the assistant learned, who may no longer read an area, questions about "
            "to-dos that ended, passwords learned from outside and reminders set from deleted mail"
        )
    said = {"summary": summary, "topic": topic, "ops": ops}
    changeset = CHANGESET.validate_python(said, context={"op_models": store.plugins.ops})
    with store.transaction() as tx:
        request = tx.create(
            "request",
            {"task": "notes", "origin": "schedule", "state": "done", "note": summary, "created_at": store.clock()},
            WriteContext("engine", "trusted", f"{via}.request"),
        )
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        ENGINE_OPS,
        Inputs(request.id, None, "", "", "trusted"),
        confirmed_by_pm=True,  # upkeep, not a proposal: nothing here is held
        actor="engine",
        via=via,
    )
    cs_id = apply_changeset(changeset, [], ctx, run=None, extra={"reviewed": True, "reviewed_by": "app"})
    refused = [o for o in store.read().get("changeset", cs_id).data["ops"] if o["status"] == "refused"]
    with store.transaction() as tx:
        current = tx.get("request", request.id)
        tx.update(
            "request",
            request.id,
            {"changeset": cs_id},
            WriteContext("engine", "trusted", f"{via}.request"),
            read_version=current.version,
        )
    if refused:
        raise StoreError(refused[0].get("reason") or "that couldn't be done")
    return cs_id


def apply_for_reminders(store: Store, cfg: Config, op: dict[str, Any], summary: str, *, standing: bool = False) -> str:
    """Apply one op of the engine's own reminders (design 6.12): drafting a reminder act, or approving one under the
    person's standing yes (`standing`). A changeset in the ledger like any other. The applier's checks decide whether it
    stands (`act-reminder` for a draft, `act-approval` for the approval): returns the changeset id, and raises
    StoreError when the op is refused or held, leaving everything as it was."""
    from engine.names import People
    from engine.ops import CHANGESET

    changeset = CHANGESET.validate_python({"summary": summary, "ops": [op]}, context={"op_models": store.plugins.ops})
    with store.transaction() as tx:
        request = tx.create(
            "request",
            {"task": "notes", "origin": "schedule", "state": "done", "note": summary, "created_at": store.clock()},
            WriteContext("reminders", "trusted", "reminders.request"),
        )
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        ("act.draft", "act.approve", "reminder.entry"),
        Inputs(request.id, None, "", "", "trusted"),
        actor="reminders",
        via="standing_yes" if standing else "reminders",
    )
    cs_id = apply_changeset(changeset, [], ctx, run=None, extra={"reviewed": False})
    outcome = store.read().get("changeset", cs_id).data["ops"][0]
    if outcome["status"] != "applied":
        raise StoreError(outcome.get("reason") or "that couldn't be done")
    with store.transaction() as tx:
        current = tx.get("request", request.id)
        tx.update(
            "request",
            request.id,
            {"changeset": cs_id},
            WriteContext("reminders", "trusted", "reminders.request"),
            read_version=current.version,
        )
    return cs_id


# ---- the first-week lints: quotes, names, links, version numbers, summaries, things made --------------------------


def _makes(op: OpModel, ctx: Context) -> bool:
    """Whether an op makes something the person can open: a file, or words written to be used (`ops.WRITTEN`: a draft of
    text, a message, a write-up, a drafted reply, a question written for someone else). A plugin's own op may make one
    too."""
    if op.op == "file.add" or "/" in op.op:
        return True
    if isinstance(op, QuestionAddOp) and (not op.to or ctx.people.resolve(op.to).person == ctx.people.pm):
        return False  # asked of the person, not written for them to send
    values = (getattr(op, name) for name in written_fields(type(op)))
    return any(v.strip() if isinstance(v, str) else any(str(p).strip() for p in (v or {}).values()) for v in values)


#: The kinds of record whose text and links count as ones the workspace holds.
LINK_KINDS = ("project", "source", "question", "fact", "note", "action", "event", "organization")
#: A host whose stored form is its own letters, so a record that holds it is found by looking for them.
_PLAIN_HOST = re.compile(r"[a-z0-9.:_-]+")


class _FirstWeek:
    """The lints on what a question or a draft says and on a project's summary, with what they compare against read
    once per check: the addresses the workspace holds and the names it knows."""

    def __init__(self, ctx: Context, view: Any, names: NamesAside | None = None):
        self.ctx = ctx
        self.view = view
        self.names = names or NamesAside(view)
        self._terms: list[str] | None = None
        self._people: list[list[str]] | None = None

    def known_links(self, links: Iterable[str]) -> draft_checks.KnownLinks:
        """The addresses the workspace holds, as far as these links ask: only a record whose stored words hold the
        host of one of them can hold the link, so only those are read."""
        known = draft_checks.KnownLinks()
        for text in (self.ctx.inputs.raw_input, self.ctx.inputs.note):
            known.add_text(text)
        hosts = {host for link in links if (host := draft_checks.link_key(link)[0])}
        # A host written in other than plain letters may be stored another way: every record is read for it.
        plain = all(_PLAIN_HOST.fullmatch(host) for host in hosts)
        for kind in LINK_KINDS if hosts else ():
            if plain:
                found = self.view.project(kind, (), mentioning=tuple(sorted(hosts)))
                records = self.view.get_many(kind, [row[0] for row in found]).values()
            else:
                records = self.view.shared_list(kind)
            for record in records:
                known.add_values(record.data)
        for source in self.ctx.cfg.watch.sources:
            known.add_values(source.settings)
        known.add_text(self.ctx.cfg.server.public_url or "")
        return known

    def known_terms(self) -> list[str]:
        """Names the workspace knows that aren't a person's: glossary terms, projects, organizations and teams."""
        if self._terms is None:
            self._terms = terms_of(self.view)
        return self._terms

    def people(self) -> list[list[str]]:
        if self._people is None:
            self._people = [draft_checks.person_names(p.data) for p in self.view.shared_list("person")]
        return self._people

    def problems(self, i: int, op: OpModel, lints: dict[str, Any]) -> list[Problem]:
        found: list[Problem] = []

        def add(name: str, message: str, passage: str | None = None, guidance: str | None = None) -> None:
            severity = lints.get(name, "off")
            if severity != "off":
                found.append(Problem(name, severity, i, message, passage, guidance))

        cfg = self.ctx.cfg
        summary = None
        if isinstance(op, ProjectAddOp):
            summary = op.summary
        elif isinstance(op, RecordSetOp) and op.kind == "project" and op.field == "summary":
            summary = op.value if isinstance(op.value, str) else None
        if summary:
            for reason in draft_checks.summary_problems(
                self.names.aside(summary),
                cfg.workspace.project.summary_max_lines,
                language_words(cfg.language, "findings_words"),
            ):
                add(
                    "summary-is-status",
                    f"A project's summary says where the project stands, and {reason}.",
                    guidance="Keep the summary to a few lines of status and record what was found as a fact.",
                )
        if summary and isinstance(op, RecordSetOp):
            project = self.view.get("project", op.id)
            lost = project_stop.left_out(
                project.data.get("summary") if project is not None else None,
                summary,
                "\n".join(self.ctx.inputs.texts()),
                language_words(cfg.language, "project_stop_words"),
                language_words(cfg.language, "project_restart_words"),
            )
            if lost is not None:
                add(
                    "summary-loses-stop",
                    "The new summary leaves out what the one there now says, and the input says nothing of it.",
                    outside_words(self.view, project, lost, "summary"),
                    "Keep it beside what changed, unless the input ends it.",
                )
        if isinstance(op, QuestionAddOp):
            texts, extra = [op.title, op.text], [link.url for link in op.links]
        elif isinstance(op, TextDraftOp):
            texts, extra = [op.text], []
        else:
            return found
        body = "\n".join(t for t in texts if t)
        inputs = self.ctx.inputs
        quotes = _quotes_in(op, self.ctx)
        # Quotation marks in long text are often the work itself (dialogue in a story), so only what the assistant asks
        # of someone is held to verbatim quotes.
        checked = body if isinstance(op, QuestionAddOp) else ""
        for passage in draft_checks.unverified_quotes(
            checked, [inputs.raw_input, inputs.note, *quotes], cfg.checks.tuning.unverified_quote.min_words
        ):
            add(
                "unverified-quote",
                "These words are in quotation marks but are not in the material you were given.",
                passage,
                "Quote the exact words, or say it is a paraphrase and leave the quotation marks off.",
            )
        for link in draft_checks.unknown_links(body, extra, self.known_links([*draft_checks.links_in(body), *extra])):
            add(
                "unknown-link",
                f"{link} is not a link the input, a record or a configured source holds.",
                link,
                "Link only pages you were given; leave out any other.",
            )
        if _reaches_someone_else(op, self.ctx):
            shown = words_of(body, quotes)
            for number in draft_checks.version_numbers(
                shown, language_words(cfg.language, "version_patterns"), self.known_terms()
            ):
                add(
                    "version-number",
                    f"{number} is a tool's version number, which doesn't belong in a message to someone else.",
                    number,
                    "Name the page, link it, and say what changed or when.",
                )
            asked = draft_checks.takes_away(
                self.names.aside(shown),
                language_words(cfg.language, "take_away_phrases"),
                [*language_words(cfg.language, "request_words"), *language_words(cfg.language, "ask_lead_words")],
            )
            if asked is not None:
                add(
                    "asks-to-take-away",
                    f"This asks someone else to take something away ({asked!r}).",
                    asked,
                    "Ask for the new thing to be added beside what is there, and leave what others rely on alone.",
                )
            for name in draft_checks.unverified_names(
                shown,
                self.people(),
                self.known_terms(),
                [inputs.raw_input, inputs.note],
                language_words(cfg.language, "name_skip_words"),
                cfg.language.messages.greeting,
            ):
                add(
                    "unverified-name",
                    f"{name} is not spelled as anyone on file or the input spells a name.",
                    name,
                    "Use a name as its person's record or the input has it; if you don't know it, ask instead.",
                )
        return found


def _summary_voice(cs: ChangesetIn, ctx: Context, lints: dict[str, Any]) -> list[Problem]:
    """A run's summary that speaks as the assistant ("I put ...", "You asked me to ..."): every summary is in one voice,
    plain past tense about what was done, the person as "you", never "I". Returned once; the answer to it stands."""
    severity = lints.get("summary-first-person", "off")
    if severity == "off" or not cs.summary.strip():
        return []
    word = draft_checks.speaks_in_first_person(cs.summary, language_words(ctx.cfg.language, "first_person_words"))
    if word is None:
        return []
    return [
        Problem(
            "summary-first-person",
            severity,
            None,
            f"The summary says {word!r}: it speaks as the assistant.",
            guidance='Write the summary in plain past tense about what was done, with the person as "you" and '
            'never "I" or "me" ("Put two actions on hold", "You asked for the date to move").',
        )
    ]


def _made_problems(cs: ChangesetIn, ctx: Context, lints: dict[str, Any]) -> list[Problem]:
    """A change whose summary says it made a draft, a write-up or a file but holds nothing it made."""
    severity = lints.get("unlinked-made", "off")
    if severity == "off":
        return []
    phrase = draft_checks.says_it_made(cs.summary, language_words(ctx.cfg.language, "made_phrases"))
    if phrase is None or any(_makes(op, ctx) for op in cs.ops):
        return []
    return [
        Problem(
            "unlinked-made",
            severity,
            None,
            f"The summary says {phrase!r}, but nothing in this change is a draft, write-up or file it made.",
            guidance="Make it as part of this change so the person can open it, or leave it out of the summary.",
        )
    ]
