"""The applier (design 6.7): check a proposed changeset, resolve names, hold what needs the PM, apply the rest in one
transaction with a ledger entry per field, and undo by op group.

Checks are invariants (always refuse the op) or lints (severity from config/checks.yaml). Refusals and lints that
would refuse or return are fed back to the AI by the dispatcher first; what still fails is decided here: refused ops are
dropped and shown, returned lints hold an op that would reach another person and only warn otherwise.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from email.utils import parseaddr
from typing import Any, Literal

from pydantic import ValidationError

from engine import (
    act_sides,
    acts,
    answer_pointed,
    audience,
    called_off,
    cross_side,
    dated_scan,
    decision_lines,
    deliveries,
    draft_checks,
    draft_offer,
    endings,
    fact_pause,
    fact_use,
    fact_wording,
    id_words,
    knowledge,
    learn,
    learning_effects,
    outward,
    person_facts,
    proposals,
    provenance,
    read_back,
    redactions,
    reminder_entries,
    reply_lines,
    rule_contradiction,
    scope,
    sender_link,
    sides,
    signature_contact,
    singling_out,
    stale_day,
    standing_yes,
    understand,
)
from engine import agenda as agenda_module
from engine import facts as facts_module
from engine import search as workspace_search
from engine import series as series_module
from engine.blocked import blocker_problem, hold_ends, standing_hold
from engine.check_text import numbered_questions, quoted_passages, without_links, words_of
from engine.cleaning import normalize
from engine.config import Config, ConfigError, load_config
from engine.config.yaml_edit import set_key
from engine.contacts import reach_lists, with_value
from engine.dates import MonthDay, is_month_day, is_month_day_maybe_timed, parse_month_day, resolve_range, with_year
from engine.entry_origin import cancel_match, not_from_mail_problem
from engine.intake import is_reported, source_text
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
    AwayReadOp,
    ChangesetIn,
    EventAddOp,
    EventCancelOp,
    EventGuestsOp,
    EventSetOp,
    EvidenceIn,
    FactOp,
    FileAddOp,
    FileForgetOp,
    ListMergeOp,
    MailRestoreOp,
    NoteOp,
    OpModel,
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
)
from engine.origin import marked_name
from engine.plugin_api import NeedsPerson
from engine.records import REGISTRY, entry_problem, model_for
from engine.replies_owed import questions_in
from engine.reply_split import split_message
from engine.review_batches import applied_payload
from engine.rule_use import RULE_CHECK, failing_rules
from engine.storage import Store, StoreError, WriteContext
from engine.storage.store import Tx
from engine.text_shape import error_problem, items_problem, text_problem
from engine.titles import title_for
from engine.today import local_day, zone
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

    def evidence_source(self, quote: str) -> str | None:
        """The source id (or what the input is cited as, or "note") that contains the quote, if any does."""
        q = normalize(quote)
        for part_source, words in self.parts:
            if q and q in normalize(words):
                return part_source
        cited = self.source or self.cites
        if cited and q and q in normalize(self.raw_input):
            return cited
        if q and q in normalize(self.note):
            return "note"
        return None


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
    # "pm" for a person action, whose exact proposal the person saw; "publisher" for the publisher's own state changes
    # "reminders" for the engine's own timed passes, reminders and notices: they draft a reminder or a notice act and,
    # under the person's standing yes, approve one that matches it exactly (design 6.12, 7.19), and may do nothing else.
    actor: Literal["assistant", "pm", "publisher", "reminders", "absence"] = "assistant"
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
    # Whether the change is the person removing a side (`sides.remove_with_work`), the one change that moves or ends a
    # side's anchor; every other change to it is limited to what a side keeps (design 6.32).
    side_removal: bool = False
    # The ops an add-on's project-ending or drop hook added to this change, by `endings.hook_key`, with what each is for
    # (`endings.ENDING_HOOK` or `endings.DROP_HOOK`); and what each hook returned, so it is asked once for a change.
    hook_ops: dict[str, str] = field(default_factory=dict)
    hook_calls: dict[tuple[str, str], list[Any]] = field(default_factory=dict)
    # For an AI run: each record its packet showed, as (kind, id) to the version it had then. Set by the engine from the
    # packet, never from the model's answer; empty for anything else (a person's own change, the publisher, a pass).
    reads: dict[tuple[str, str], int] = field(default_factory=dict)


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
    if ctx.actor != "pm" and not ctx.confirmed_by_pm and "fact" in ctx.allowed_ops:
        ops += _found_dates(ctx, view, ops)
    ops = [_without_businesses(op, view, ctx) for op in ops]
    if ctx.actor != "pm" and not ctx.confirmed_by_pm:
        req = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
        settled = req.data.get("project") if req is not None else None
        sorted_kind = req.data.get("mail_kind") if req is not None else None
        ops = sides.file_by_people(
            ops,
            view,
            ctx.cfg,
            ctx.people,
            _reporter(ctx),
            ctx.inputs.raw_input,
            settled=settled,
            source=ctx.inputs.source,
            mail_kind=sorted_kind,
        )
    else:
        # Only the filing above says why an item was filed; a reason arriving any other way is not kept.
        ops = sides.without_filed_by(ops)
    return cs if ops == list(cs.ops) else cs.model_copy(update={"ops": ops})


def check(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    leap = _leap_day_without_year(cs, ctx) + _away_span_too_long(cs, ctx)
    cs = endings.wind_down(restatements(with_years(cs, ctx), ctx), ctx)
    given = cs
    problems, cs, made = _validate_in_order(cs, ctx)
    problems += _required_ops(cs, ctx)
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
    problems += _reply_asked_back(cs, ctx)
    problems += _promise_as_fact(cs, ctx)
    problems += _due_move_missed(cs, ctx)
    problems += _due_reading_differs(cs, ctx)
    problems += _undated_todo(cs, ctx)
    problems += _message_as_todo(cs, ctx)
    problems += _hold_as_note(cs, ctx)
    problems += _undecided_as_note(cs, ctx)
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
    view = WithMade(ctx.store.read(), made) if made else ctx.store.read()
    plugins = ctx.store.plugins
    lints = ctx.cfg.checks.lints
    known_actions = view.list("action")
    similarity = ctx.cfg.checks.tuning.near_duplicate_action.similarity
    names_aside = NamesAside(view)
    first_week = _FirstWeek(ctx, view, names_aside)
    assistant_names = outward.assistant_names(view, ctx.cfg.workspace.assistant_name)
    record_names = outward.not_people(view, assistant_names)
    id_prefixes = id_words.prefixes(plugins.records)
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

    for i, op in enumerate(cs.ops):
        name = op.op
        if not _allowed(op, ctx):
            refuse(i, "allowed-ops", f"{name} isn't an op this task may use")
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
            if name in ACT_PUBLISHER_OPS and ctx.via != "publisher":
                refuse(i, "act-publisher-only", f"{name} is the publisher's alone: it records what happened to an act")
                continue
            if name in ("act.draft", "act.edit") and ctx.actor != "pm" and ctx.inputs.trust == "untrusted":
                refuse(
                    i,
                    "act-from-outside",
                    "content from outside never adds an act or a recipient: the person drafts it, or says to",
                )
                continue
            # An assistant's run drafts a message only from the person's own words (a note they typed, an Ask): a run
            # on anything else, trusted or not, never drafts one by itself.
            if name == "act.draft" and ctx.actor == "assistant" and not _from_pm(view, ctx):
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
                given = (
                    acts.run_records(ctx, op)
                    if isinstance(op, ActDraftOp)
                    else (held.data.get("records") or [] if held is not None else [])
                )
                who = acts.op_recipients(op)
                if who and (why := acts.audience_problem(view, ctx.people, drawn, who, given)) is not None:
                    refuse(i, "audience", why)
                    continue
        # The person's own note saying they already asked is theirs to file; outside content never is.
        if (
            name in PERSON_ONLY_OPS
            and ctx.actor != "pm"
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
        if ctx.actor != "pm" and (why := id_words.id_problem(op, view, id_prefixes)) is not None:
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
            target = view.get(op.record.kind, op.record.id)
            if target is None or target.version != op.read_version:
                refuse(i, "record-changed", f"{op.record.kind} {op.record.id} is gone or changed since it was read")
                continue
            users = ctx.store.plugins._referrers(view)(op.record.kind, op.record.id)
            if users:
                refuse(
                    i,
                    "still-referred-to",
                    f"{op.record.kind} {op.record.id} is still referred to by {users[0][0]} {users[0][1]}",
                )
                continue
        if isinstance(op, StageMoveOp):
            from engine.stages import validate_move, wording

            # Even a trusted PM note interpreted by AI is a proposal, never consent.
            messages = [wording(ctx.cfg, "confirm")]
            try:
                validate_move(ctx.store, op, view)
            except StoreError as err:
                messages.append(str(err))
            problems.append(Problem("stage-confirm", "hold", i, "; ".join(messages)))
        if isinstance(op, FactOp) and (why := _fact_problem(op, ctx)) is not None:
            refuse(i, "targets", why)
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
            # A status is an evidence field wherever it is set: one nobody stated stays unknown.
            or (isinstance(op, ProjectAddOp) and op.status is not None)
        )
        # Evidence backs claims taken from inputs; the person's own change (actor pm) isn't one.
        if needs and evidence is None and ctx.actor != "pm":
            refuse(i, "evidence", f"{name} needs evidence: the exact words from the input that justify it")
        if evidence is not None and ctx.inputs.evidence_source(evidence.quote) is None:
            refuse(i, "evidence", f"the quote {evidence.quote!r} isn't in the input; copy the words exactly")
        if isinstance(op, AnswerOp):
            for cite in op.cites:
                if ctx.inputs.evidence_source(cite.quote) is None:
                    refuse(i, "evidence", f"the quote {cite.quote!r} isn't in the material; copy the words exactly")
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
                    f"you discarded {discarded[0].id}, which says the same, on {on}; only your own words bring it back",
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
        if isinstance(op, SCHEDULE_OPS) and ctx.actor != "pm" and _request_data(ctx).get("source_invitation"):
            refuse(
                i,
                "from-deleted-mail",
                "this is an invitation in mail that was deleted, so it is read for learning only and puts no meeting "
                "on the schedule and changes none: leave the calendar entry out",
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
        if isinstance(op, (ActionMoveOp, ActionPartOp, ActionNewsOp)):
            why = action_hold_problem(view, op)
            if why:
                refuse(i, "targets", why)
            elif evidence is not None and not _about_action(evidence.quote, view.get("action", op.id), view, ctx):
                lint(i, "evidence-fit", f"the quote doesn't seem to be about action {op.id}")
        if isinstance(op, ActionRepeatOp):
            from engine import repeats

            if op.id.startswith("@"):
                why = _repeat_ref_problem(cs.ops, i)
            elif op.words is not None:
                why = None  # read in order, against what the earlier ops made (`_validate_in_order`)
            else:
                why = repeats.problem(view, op)
            if why:
                refuse(i, "targets", why)
            elif not _persons_own(view, ctx):
                # A repeat read from an input waits for the person's yes, like an ending read from one.
                said = f' The words: "{" ".join(op.words.split())}".' if op.words else ""
                problems.append(Problem("repeat-confirm", "hold", i, REPEAT_WAITS + said))
        if (suggested := endings.suggestion(op, ctx)) is not None:
            # What the quoted words suggest about how it ended is put to the assistant once; it decides (design 6.33).
            lint(i, "ending-reading", suggested)
        if (
            endings.ends_project(view, op)
            or (isinstance(op, (ActionDropOp, QuestionDropOp)) and op.reason == endings.PROJECT_ENDED)
        ) and not _persons_own(view, ctx):
            # A project ending read from what came in waits, with every drop it brings, as one proposal.
            problems.append(Problem(endings.PROJECT_ENDING_CHECK, "hold", i, endings.PROJECT_ENDING_WAITS))
        waits_for = ctx.hook_ops.get(endings.hook_key(op))
        if waits_for is not None and not _persons_own(view, ctx):
            # What an add-on closes with a project's ending or a dropped action waits like the ending or drop itself.
            if waits_for == endings.ENDING_HOOK:
                problems.append(Problem(endings.PROJECT_ENDING_CHECK, "hold", i, endings.PROJECT_ENDING_WAITS))
            else:
                problems.append(Problem("ending-confirm", "hold", i, ENDING_WAITS))
        if isinstance(op, ENDING_OPS) and not _persons_own(view, ctx):
            # How a promise ends is the person's to keep when it was read from what came in (design 6.33).
            problems.append(Problem("ending-confirm", "hold", i, ENDING_WAITS))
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
            elif evidence is not None and not _shares_words(evidence.quote, view.get("action", op.id).data["text"]):
                lint(i, "evidence-fit", f"the quote doesn't seem to be about action {op.id}")
            if isinstance(op, ActionDropOp) and not why and _waits_for_a_look(view, ctx, "action", op.id):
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
            elif target.data["status"] == "dropped" or (
                target.data["status"] == "answered" and not _judging_answer(view, ctx, op.id)
            ):
                refuse(i, "targets", f"question {op.id} is already closed")
            elif (why := answer_pointed.unread_problem(view, ctx.inputs.request, op.id, cs.ops)) is not None:
                # A reference in the answer that wasn't read keeps the question open, whatever else the answer says.
                refuse(i, "targets", why)
            elif evidence is not None and not _shares_words(evidence.quote, target.data["title"] + " " + op.answer):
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
            elif isinstance(op, QuestionDropOp) and _waits_for_a_look(view, ctx, "question", op.id):
                problems.append(Problem("reached-confirm", "hold", i, REACHED_WAITS))
        if isinstance(op, ListMergeOp):
            from engine import lists

            why = lists.merge_problem(view, op)
            if why:
                refuse(i, "targets", why)
        if isinstance(op, WorkDraftOp):
            from engine import action_work

            why = action_work.draft_problem(view, op.id)
            if why is None and not _from_pm(view, ctx):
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
            elif op.field not in SETTABLE[op.kind]:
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
        if isinstance(op, FactOp) and op.group == dated_scan.GROUP and not _persons_own(view, ctx):
            # A date the rules found in an input is not the person's own words: it waits for their yes.
            problems.append(Problem("dated-confirm", "hold", i, DATED_WAITS))
        about = (
            op.person
            if isinstance(op, PersonContactOp)
            else op.id
            if isinstance(op, RecordSetOp) and op.kind == "person"
            else None
        )
        if about is not None and not _persons_own(view, ctx) and (why := _from_another_side(view, ctx, op, about)):
            refuse(i, "targets", why)
        elif isinstance(op, PersonContactOp):
            why = contact_problem(view, ctx.cfg, op)
            if why:
                refuse(i, "targets", why)
            elif ctx.actor != "pm" and not ctx.confirmed_by_pm:
                # Whoever proposes it, a way to reach someone waits for the person.
                linked = sender_link.is_sender_link(view, ctx.inputs.raw_input, op)
                problems.append(Problem("contact-confirm", "hold", i, SENDER_WAITS if linked else CONTACT_WAITS))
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
            from engine import side_needed

            said = side_needed.check(ctx, op)
            if said:
                refuse(i, "targets", "; ".join(said))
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
                        f"{known.id} looks like the answer: {known.text} Draft the reply from it, naming where it "
                        "comes from in words (never the id)."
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
            if numbered_questions(op.text) >= minimum:
                lint(
                    i,
                    "several-questions",
                    f"the text holds {minimum} or more numbered questions; ask each as its own question, so each has "
                    "its own answer and follow-through",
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
                match = _near_duplicate_question(ctx, view, op.title, resolved.person, _item_sides(view, ctx, op))
                if match is not None:
                    state = "answered question" if match.data["status"] == "answered" else "open question"
                    lint(i, "near-duplicate-question", f"looks like {state} {match.id}: {match.data['title']}")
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
            if op.reply_owed and (why := _reply_owed_problem(view, ctx, op)) is not None:
                refuse(i, "reply-not-owed", why)
            elif (
                op.reply_owed
                and ctx.actor != "pm"
                and not ctx.confirmed_by_pm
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
                        "the person asked someone else to do this, so it isn't their promise: a request nobody has "
                        "accepted is no action",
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
                    lint(i, "near-duplicate-promise", _looks_like_promise(same, ctx))
            own_items = provenance.own_items(view, ctx.cfg, _item_sides(view, ctx, op))
            for existing in [] if same is not None or again else known_actions:
                if own_items(existing) and _similar(op.text, existing.data["text"]) >= similarity:
                    state = {"done": "done action", "dropped": "dropped action"}.get(
                        existing.data["status"], "open action"
                    )
                    lint(i, "near-duplicate-action", f"looks like {state} {existing.id}: {existing.data['text']}")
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
                    "rejected-ask",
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

            for name, level, found in ctx.store.plugins.lint_findings(op, view, severity, origin):
                problems.append(Problem(name, level, i, found.message, found.passage, found.guidance))
        # never shown
        text = " ".join(_texts(op)).lower()
        for word in ctx.hidden_words:
            if word and re.search(r"(?<![a-z0-9])" + re.escape(word.lower()) + r"(?![a-z0-9])", text):
                refuse(i, "never-shown", "text people will see mentions the AI model or service")
                break
        # tiers
        # A note typed on a button that relays someone else (They finished it, Followed up, an answer given for the
        # person a question went to) is content the person reports, so a change to how the product behaves from it
        # waits for the person like any input. An entry added to what the assistant learned is a proposal until the
        # person keeps it, so it needs no hold.
        if (
            ctx.store.plugins.tiers.get(name) == "system"
            and name not in KNOWLEDGE_ADD_OPS
            and not _describing_update_from_learning(view, ctx, op)
            and not _from_pm(view, ctx)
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
        # A fact that isn't the person's own words never replaces one they trust on its own: it waits, and theirs
        # stays the one in use.
        if (
            isinstance(op, FactOp)
            and ctx.actor != "pm"
            and not ctx.confirmed_by_pm
            and facts_module.outside_replaces_trusted(view, op.supersedes, _from_pm(view, ctx))
        ):
            problems.append(Problem("outside-replaces", "hold", i, FACT_REPLACE_WAITS))
        # A rule the person states that contradicts one in force waits even though they typed it: they say which wins.
        against = (
            rule_contradiction.contradicted(view, op)
            if isinstance(op, RuleAddOp) and op.contradicts and not ctx.confirmed_by_pm and _from_pm(view, ctx)
            else []
        )
        if against:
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
    # An ending held for a more particular reason says that reason alone.
    held_else = {p.op for p in problems if p.severity == "hold" and p.check != "ending-confirm"}
    problems = [p for p in problems if not (p.check == "ending-confirm" and p.op in held_else)]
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


def _waits_for_a_look(view: Any, ctx: Context, kind: str, record_id: str) -> bool:
    """Whether a drop of this record waits for the person: it was not made by the person (or confirmed by them) and the
    record already reached someone, who may still be waiting on it."""
    if ctx.actor == "pm" or ctx.confirmed_by_pm:
        return False
    found = view.get(kind, record_id)
    return found is not None and reached_someone(found)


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
    check. A day tied to a calendar entry is the entry's; the person's own to-dos are theirs to date."""
    if op.due is None or isinstance(op.due, MonthDay) or op.due_at_event or ctx.actor == "pm" or ctx.confirmed_by_pm:
        return False
    if (op.due_words or "").strip():
        return False
    from engine.dated_facts import states_the_day

    quote = op.evidence.quote
    return not (states_the_day(ctx.cfg, quote, op.due) or _states_day_without_year(ctx, quote, op.due))


def without_unstated_days(cs: ChangesetIn, ctx: Context) -> tuple[ChangesetIn, set[tuple[int, str]]]:
    """A fact whose day the quote doesn't state is kept without the day, not lost: the day is the only thing refused
    about it, so the rest of what the input says is recorded and the day is left out. Called when the answer is
    applied, after the assistant has had its round to quote the day. Returns the changeset and the (op index,
    message) of each refusal this settles."""
    ops = list(cs.ops)
    settled: set[tuple[int, str]] = set()
    for i, op in enumerate(ops):
        if isinstance(op, FactOp) and (why := unstated_day_problem(op, ctx)) is not None:
            ops[i] = op.model_copy(update={"on": None, "on_kind": None})
            settled.add((i, why))
    return (cs.model_copy(update={"ops": ops}) if settled else cs), settled


def _fact_problem(op: FactOp, ctx: Context) -> str | None:
    """Why a fact's `basis`, `said_by` and `reaches_children` don't fit with the rest, or None."""
    if op.reaches_children and not op.project:
        return "a fact that reaches the projects inside one needs the project it is about"
    if (op.on is None) != (op.on_kind is None):
        return "a dated fact needs both on (the day) and on_kind (what kind of day it is)"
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
    """Holds for ops that rest only on an inference (6.19): a close, a change of a date, an owner or a routing. An op
    rests on a fact of the changeset when the words it quotes and the fact's words overlap; it rests only on an
    inference when every fact it shares words with is one. The person's own acts and a confirmed op are never held."""
    if ctx.actor == "pm" or ctx.confirmed_by_pm:
        return []
    facts = [(_quote_key(op.evidence.quote), fact_basis(op, ctx, view)[0]) for op in cs.ops if isinstance(op, FactOp)]
    if not any(basis == "inferred" for _, basis in facts):
        return []
    held: list[Problem] = []
    for i, op in enumerate(cs.ops):
        closes = isinstance(op, (ActionCloseOp, QuestionDoneOp))
        changes = isinstance(op, RecordSetOp) and op.field in DATE_OR_OWNER_FIELDS
        if not (closes or changes or isinstance(op, RoutingAddOp)):
            continue
        evidence = _evidence(op)
        if evidence is None:
            continue
        quote = _quote_key(evidence.quote)
        shared = [basis for words, basis in facts if words in quote or quote in words]
        if shared and all(basis == "inferred" for basis in shared):
            held.append(Problem("inference-confirm", "hold", i, INFERENCE_WAITS))
    return held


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
    from engine import answer_effect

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


def _source_data(view: Any, request: Any) -> dict[str, Any] | None:
    """The source a request was made from, if it has one."""
    source = view.get("source", request.data["source"]) if request.data.get("source") else None
    return source.data if source is not None else None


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


def _persons_own(view: Any, ctx: Context) -> bool:
    """Whether a change is the person's own: made on a screen, confirmed by them, read from their own words, or read
    from their own work in a watched source (their edit, or mail they sent)."""
    if ctx.actor == "pm" or ctx.confirmed_by_pm or _from_pm(view, ctx):
        return True
    request = view.get("request", ctx.inputs.request) if ctx.inputs.request else None
    source = _source_data(view, request) if request is not None else None
    return bool(((source or {}).get("watched") or {}).get("by_you"))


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


def _resolved_repeat(
    tx: Any, op: ActionRepeatOp, ctx: Context, earlier: Sequence[tuple[str, Sequence[dict[str, Any]]]]
) -> ActionRepeatOp:
    """A repeat ready to apply: `@<n>` replaced by the to-do op `n` made (`earlier` is each earlier op's name and the
    records it wrote), and the input's words read with the repeat grammar from the to-do's due day, else the day the
    input was received on the person's own clock, into a rule, the words and a first day. An op that names a real
    action by a rule or stops one is returned as it is. Raises StoreError, refusing this op alone, when the to-do isn't
    there, the words aren't clear, or the action can't repeat."""
    from engine import repeats

    if not op.id.startswith("@") and op.words is None:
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
    open: one waiting for an owner is given one (or folded into another action) where it waits, and a finished or
    dropped one is closed already."""
    found = view.get("action", op.id)
    if found is None:
        return f"there is no action {op.id}"
    status = found.data["status"]
    if status == "held" and isinstance(op, ActionDropOp) and op.reason == endings.PROJECT_ENDED:
        return None  # an ended project drops what waits for an owner too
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
    (the name, the side and the candidates' ids)."""

    def __init__(self, message: str, asks: dict[str, Any]):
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
            raise NeedsPerson(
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
    own = provenance.own_items(view, ctx.cfg, _item_sides(view, ctx, op))
    for existing in view.list("action"):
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
    for existing in view.list("action"):
        if existing.data["status"] in ("open", "held") and _exact_repeat(existing, op, source, due, ctx):
            return existing
    return None


def _looks_like_promise(existing: Any, ctx: Context) -> str:
    """What the assistant is told when a new promise looks like an open one: the open promise, and the two ways to
    answer."""
    data = existing.data
    owners = ", ".join(_shown_name(ctx, o["person"]) for o in data.get("owners") or [] if o.get("person"))
    due = f", due {data['due']}" if data.get("due") else ""
    return (
        f"This looks like the open promise {existing.id} '{data['text']}' ({owners}{due}). If it is the same "
        f"promise, answer with action.move / action.news on {existing.id} instead of a new action; if it is a new "
        "one, keep the action.add."
    )


def _reply_owed_problem(view: Any, ctx: Context, op: ActionAddOp) -> str | None:
    """Why an action marked as a reply owed can't be one, or None: it is the person's own to do, the rules (design 6.35)
    find no reply owed for the message it answers (automatic mail, mail the person sent; a list or bulk mark is only a
    hint in the packet; a message whose headers can't be read is the model's reading, and so is a message that says no
    reply is needed: the `reply-not-needed` lint), and no open reply owed already answers that message."""
    for name in op.owners:
        found = ctx.people.resolve(name)
        if found.status == "ok" and found.person != ctx.people.pm:
            return "a reply owed is the person's own to do: it can't be owned by someone else"
    source = view.get("source", ctx.inputs.source) if ctx.inputs.source else None
    if source is not None:
        for other in view.list("action"):
            if (
                other.data.get("reply_owed")
                and other.data.get("replies_to") == source.id
                and other.data["status"] in ("open", "held")
            ):
                return f"{other.id} is already the reply owed for this message"
    received = (source.data.get("sent_at") or source.data["received_at"]) if source is not None else None
    when = datetime.fromisoformat(str(received)) if received else None
    return reply_lines.refusal(view, ctx.cfg, ctx.inputs.raw_input, when)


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
            who = parseaddr(name)[1].strip().lower() or None
        else:
            return kept, f"{name!r} isn't one known person or an address"
        if who is not None and who not in kept:
            kept.append(who)
    return kept, None


def _message_people(ctx: Context, source: Any) -> list[str]:
    """The people a source's message went to and came from, as its saved text says."""
    text = source_text(Workspace(ctx.store.path.parent), ctx.store, source.id)
    return audience.people_of(text, ctx.people)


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


def _waits_on_nothing(view: Any, question: Any) -> bool:
    """Whether nothing waits for a question's answer: a "Pick an owner" question whose action is gone (undone), or a
    question asking what a term means, which only adds a glossary term when answered."""
    resolves = question.data.get("resolves") or {}
    if resolves.get("kind") == "term":
        return True
    return resolves.get("kind") == "owner" and view.get("action", resolves.get("action")) is None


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
    ended = isinstance(op, QuestionDropOp) and op.reason == endings.PROJECT_ENDED
    if found.data.get("resolves") and not (
        isinstance(op, QuestionDropOp) and (ended or _waits_on_nothing(view, found))
    ):
        return f"question {qid} holds something that waits for the answer; answer it where that item waits"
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
    if to is None or op.term or ctx.actor == "pm":
        return None
    key = question_key(to, op.title)
    own = provenance.own_items(view, ctx.cfg, _item_sides(view, ctx, op))
    for question in view.list("question"):
        data = question.data
        if data["status"] not in ("answered", "dropped") or data["to"] != to or not own(question):
            continue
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
    if to is None or op.term or ctx.actor == "pm":
        return None
    tuning = ctx.cfg.checks.tuning.near_duplicate_question
    own = set(id_words.ID.findall(f"{op.title} {op.text}"))
    on_side = provenance.own_items(view, ctx.cfg, _item_sides(view, ctx, op))
    for question in view.list("question"):
        data = question.data
        if data["status"] not in ("answered", "dropped") or data["to"] != to or not on_side(question):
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
    ctx: Context, view: Any, title: str, to: str | None, sides_of: frozenset[str] | None = None
) -> Any | None:
    """The open question, or the one answered within the configured days, to the same person, on the new question's
    own sides, whose title is as alike as the configured similarity to `title`; None when there is none."""
    own = provenance.own_items(view, ctx.cfg, sides_of)
    tuning = ctx.cfg.checks.tuning.near_duplicate_question
    since = datetime.fromisoformat(ctx.store.clock()) - timedelta(days=tuning.days)
    answered: dict[str, datetime] | None = None
    for question in view.list("question"):
        if question.data["to"] != to or not own(question):
            continue
        status = question.data["status"]
        if status in ("open", "sent", "dropped"):
            pass
        elif status == "answered":
            if answered is None:
                answered = {
                    e["record_id"]: datetime.fromisoformat(e["at"])
                    for e in ctx.store.read().ledger(kind="question")
                    if e["field"] == "status" and e["after"] == "answered"
                }
            when = answered.get(question.id)
            if when is None or when < since:
                continue
        else:
            continue
        if _similar(title, question.data["title"]) >= tuning.similarity:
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
    by_kind: dict[str, Any] | None = None  # what was learned, applied here only because the item is of its kind
    asks: dict[str, Any] | None = None  # for a hold that asks which of the records kept a name means: what to ask


def _read_back(op: OpModel, view: Any, ctx: Context) -> dict[str, Any] | None:
    """The read-back of a rule being added, worked out before it is applied so its overlaps and its count are what the
    person's words would change (design 6.7). Nothing for any other op."""
    if not isinstance(op, RuleAddOp):
        return None
    return read_back.read_back(ctx.store, view, op.applies_to, op.constrains, people=ctx.people)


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


def edit_problem(store: Store, view: Any, op: Any) -> str | None:
    """Why a record.edit can't apply, or None: the fields must exist, be ordinary fields, and leave the record valid,
    its unique groups unique and its references pointing at records that exist."""
    from engine.records import ref_fields, values_at
    from engine.texts import long_text_fields

    model = store.plugins.records.get(op.record.kind)
    current = view.get(op.record.kind, op.record.id)
    if model is None or current is None:
        return f"there is no {op.record.kind} {op.record.id}"
    if not op.fields:
        return "nothing to change"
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
    for path, target in ref_fields(model):
        if path.split(".")[0].removesuffix("[]") in op.fields:
            for value in values_at(op.fields, path):
                if value is not None and view.get(target, value) is None:
                    return f"{path.replace('[]', '')} refers to {target} {value}, which doesn't exist"
    return None


def _without_guess(cur: Any, changes: dict[str, Any]) -> dict[str, Any]:
    """A change of a to-do's owners ends the guess from what was learned that set them: the owners are no longer the
    guess, so taking it back can never put the guessed owner over the ones given since."""
    if cur is None or not cur.data.get("by_kind") or "owners" not in changes:
        return changes
    return {**changes, "by_kind": None}


def edit_record(store: Store, tx: Tx, op: Any, w: WriteContext) -> None:
    why = edit_problem(store, tx, op)
    if why:
        raise StoreError(why)
    fields = dict(op.fields)
    if op.record.kind == "person":
        from engine import person_memberships, sides

        fields = sides.person_write(tx, store.plugins.cfg, fields)[0]  # `side` and `sides` are kept in step
        current = tx.get("person", op.record.id)
        try:  # with no side named, a side's own fields land on a person's only membership, and are refused for several
            fields = person_memberships.routed(dict(current.data) if current else {}, fields, None)
        except person_memberships.MembershipProblem as problem:
            raise StoreError(str(problem)) from None
    before_due = None
    if op.record.kind == "action" and "due" in fields and "text" not in fields:
        was = tx.get("action", op.record.id)
        before_due = was.data.get("due") if was is not None else None
    if op.record.kind == "action":
        fields = _without_guess(tx.get("action", op.record.id), fields)
    tx.update(op.record.kind, op.record.id, fields, w, read_version=op.read_version)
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

        keep_names_together(tx, op.record.kind, op.record.id, fields["name"], w)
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
) -> None:
    """Fold an identical repeat of an input into the open promise it already made (design 6.33): the same source, words
    and quote, so there is nothing to decide. A date that still differs (inside the window) is shown on the promise as
    news, never dropped silently; the person's own date stays."""
    data = cur.data
    changes: dict[str, Any] = {"also_said": [*data.get("also_said", []), ev]}
    own = _persons_own(tx, ctx)
    words = " ".join(op.due_words.split()) if op.due_words else None
    if due is not None and due.isoformat() != data.get("due"):
        said = words or due.isoformat()
        if data.get("due") and data.get("due_by_person") and not own:
            note = f"Another source gives {said}; your date stays"
        else:
            earlier = data.get("due_words") or data.get("due")
            changes |= {"due": due.isoformat(), "due_words": words, "due_check": check, "due_by_person": own}
            note = f"Said before: {earlier}" if earlier else None
        if note:
            entry = {"on": today.isoformat(), "text": note, "quote": ev["quote"], "source": source, "delivered": False}
            changes["news"] = [*data.get("news", []), entry]
    tx.update("action", cur.id, changes, w, read_version=cur.version)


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
    cs = endings.wind_down(restatements(with_years(cs, ctx, now), ctx), ctx)
    cs, undated = without_unstated_days(cs, ctx)
    problems = [p for p in problems if (p.op, p.message) not in undated]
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
            cs_id = tx.new_id("changeset")
            outcomes: list[OpOutcome] = []
            removed: set[tuple[str, str]] = set()  # what earlier steps of this change already removed
            seen = dict(ctx.reads)  # the version of each record the run read, as this change's own steps leave it
            news = NewRefs()  # the records earlier steps made, for the `$new:<n>` values of the steps after them
            guesses = {g.op: g.entry for g in cs.by_kind}  # steps decided by what was learned for a kind of work
            for i, op in enumerate(cs.ops):
                mine = list(by_op.get(i, [])) + [replace(p, op=i) for p in whole]
                waits_for = None
                try:
                    op = news.resolve(op, i, ctx.store)
                except StoreError as err:
                    # A step that names what an earlier step makes, when that step waits for the person, waits with it
                    # and comes in when the person says yes to it (`_release_waiting_on`); anything else is refused.
                    held_before = [
                        n
                        for n, dropped in referenced(op.model_dump(mode="json", exclude_none=True))
                        if not dropped and n < i and outcomes[n].status == "held"
                    ]
                    if held_before:
                        waits_for = held_before[0]
                        # What the checks found only because the reference isn't filled in yet goes; the step is
                        # checked in full when it comes in.
                        mine = [p for p in mine if p.check != "new-reference" and "$new:" not in p.message]
                    elif not any(p.check == "new-reference" for p in mine):
                        mine.append(Problem("new-reference", "refuse", i, str(err)))
                known = {p.message for p in mine if p.check == "plugin-validator"}
                mine += [
                    Problem("plugin-validator", "refuse", i, message)
                    for message in ctx.store.plugins.validators(op, view=tx, origin=origin_of(ctx))
                    if message not in known
                ]
                if changed := _changed_since_read(tx, op, seen, ctx):
                    mine.append(Problem("record-changed", "hold", i, changed))
                outcome = OpOutcome(
                    i,
                    op.model_dump(mode="json", exclude_none=True),
                    "applied",
                    op.group or f"op{i}",
                    problems=[asdict(p) for p in mine],
                    label=_label(op, tx, ctx.store),
                    read_back=_read_back(op, tx, ctx),
                )
                if any(p.severity == "refuse" for p in mine):
                    outcome.status = "refused"
                    outcome.reason = "; ".join(p.message for p in mine if p.severity == "refuse")
                elif any(p.severity == "hold" for p in mine) or _held_after_return(op, mine, ctx):
                    outcome.status = "held"
                    outcome.reason = "; ".join(p.message for p in mine if p.severity in ("hold", "return"))
                    who = _needs_person_choice(op, ctx) if isinstance(op, ActDraftOp) else None
                    if who is not None and who.startswith("who-is"):
                        # Who a draft goes to is asked first; the draft still waits for the yes once it is known.
                        outcome.reason = who
                else:
                    hold = _needs_person_choice(op, ctx)
                    if hold is not None:
                        outcome.status = "held"
                        outcome.reason = hold
                    elif waits_for is not None:
                        # Nothing of its own to ask: it comes in when the step it names does.
                        outcome.status, outcome.waits_for = "held", waits_for
                        outcome.reason = f"Comes in with: {outcomes[waits_for].label or outcomes[waits_for].op['op']}"
                if waits_for is not None and outcome.status == "applied":
                    outcome.status = "held"  # never applied with an unfilled reference
                gone = _removal_key(op)
                if outcome.status == "applied" and gone is not None and gone in removed:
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
                        outcome.records, question = _apply_op(tx, ready, ctx, wctx, today)
                        outcome.question = question
                        made = created_in(tx.pending[pending:], op.op)
                        stopped = _rule_problems(tx, ctx, i, op, outcome.records)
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
                elif outcome.status == "held" and outcome.reason and outcome.reason.startswith("who-is"):
                    outcome.question = _routing_question(tx, op, i, cs_id, ctx, outcome.reason)
                    outcome.reason = "Waiting for you to say who this is"
                if outcome.status == "held" and isinstance(op, ENDING_OPS):
                    outcome.reporter = _reporter(ctx)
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
                if outcome.status == "applied":
                    proposed = _proposed_reminder(tx, op, outcome.records, ctx, now)
                    if proposed is not None:
                        cs.ops.append(proposed)  # read as the next op: a reminder waits for the person's yes
            if labeler is not None and not labeler.ok:
                for outcome in outcomes:
                    outcome.answer_group = None
            status = "held" if any(o.status == "held" for o in outcomes) else "applied"
            if whole or (outcomes and all(o.status == "refused" for o in outcomes)):
                status = "rejected"  # nothing went through: it never reads as applied
            refused = [o for o in outcomes if o.status == "refused"]
            if all_or_nothing and refused:
                raise _AllOrNothing(outcomes)  # rolls back everything applied above
            _record_changeset(tx, cs_id, cs, outcomes, status, problems, ctx, run, now, extra)
            from engine import side_needed

            side_needed.keep_proposed(tx, ctx, cs_id, outcomes)
            if finish is not None:
                finish(tx, cs_id)
    except _AllOrNothing as stopped:
        why = "; ".join(o.reason for o in stopped.outcomes if o.status == "refused" and o.reason)
        for outcome in stopped.outcomes:
            if outcome.status != "refused":
                outcome.status, outcome.records, outcome.question = "refused", [], None
                outcome.reason = f"not applied, because another change in it was refused: {why}"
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
    ctx.store.plugins.publish("changeset.applied", applied_payload(ctx.store, cs_id), follows=cs_id)
    for done in outcomes:
        if done.status == "applied" and done.op.get("op") == "request.pick_side":
            # The person's pick of a side settles the steps that waited for it, each against the side they picked.
            from engine import side_needed

            side_needed.settle(ctx.store, ctx.cfg, done.op["id"])
    return cs_id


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
#: Lints that ask the assistant to decide something only it can (is this the same promise, which reading is right). They
#: are put once: whatever the assistant answers on the return round stands, and never costs another round or a stronger
#: tier.
JUDGMENT_LINTS = frozenset(
    {
        "near-duplicate-promise",
        "due-reading-differs",
        "undated-todo",
        "message-as-todo",
        "hold-as-note",
        "undecided-as-note",
        "owner-asked-after-given",
        "guess-not-applied",
        "own-note-kept-nothing",
        "promise-left-out",
        "due-on-day-off",
        "ending-reading",
        "reply-not-needed",
        "fact-from-notice",
        "project-unfiled",
        "vague-question",
        "question-reworded-before",
        "summary-first-person",
    }
)
#: Wording lints on an action, which reach whoever owns it: they are told it, in a message worded from its text.
OWNER_WORDING_LINTS = frozenset({"action-stands-alone", "reasoning-in-title"})
#: Lints that hold a to-do after the return round when someone else owns it; on one the person owns they only warn.
OWNER_HELD_LINTS = OWNER_WORDING_LINTS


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


def _stands_alone(text: str, ctx: Context) -> bool:
    """Whether an action's words (without links; the words quoted from the input count, being the action) can be read
    with nothing else in front of the reader: it has the fewest words the setting asks for, and no word that points at
    something unseen stands where its object belongs (right after its first word and any lead words, or last after a
    lead word) or sits in a phrase that does so anywhere."""
    words = re.findall(r"[\w'’-]+", text.lower())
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


def _proposed_reminder(
    tx: Tx, op: OpModel, records: list[dict[str, str]], ctx: Context, now: datetime
) -> OpModel | None:
    """The `record.set` that proposes a reminder for the dated fact or the to-do an op just made (`engine.dated_facts`),
    or None. It is added to the changeset as one more op, which waits for the person's yes like any proposed
    reminder; the person's own changes never get one."""
    if ctx.actor == "pm" or not records:
        return None
    from engine import dated_facts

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


def _changed_since_read(tx: Tx, op: OpModel, seen: dict[tuple[str, str], int], ctx: Context) -> str | None:
    """Why an op of a run is held: it overwrites a record the run read, and the record has changed since (an edit the
    person made while the run was working, or a record gone). The run's own earlier steps in the same change are
    allowed for in `seen`. None for an op that doesn't overwrite, a record the run never read, or a change that isn't a
    run's (`seen` is empty)."""
    for key in overwritten_by(op):
        if key not in seen:
            continue
        found = tx.get(*key)
        if found is None or found.version != seen[key]:
            from engine.sides import word

            name = (ctx.cfg.workspace.assistant_name or "").strip()
            key = "run.changed_meanwhile" if name else "run.changed_meanwhile.unnamed"
            return word(ctx.cfg, key).format(assistant=name)
    return None


def _held_after_return(op: OpModel, mine: list[Problem], ctx: Context) -> bool:
    """Whether a lint still returned after the fix round holds the op: one that reaches someone else, or one of the
    scope checks or a rule's check, which hold whoever the item reaches."""
    returned = [p for p in mine if p.severity == "return" and p.check not in JUDGMENT_LINTS]
    holds = scope.HELD_LINTS | {RULE_CHECK, "singling-out"}
    owned = any(p.check in OWNER_HELD_LINTS for p in returned) and _owned_by_someone_else(op, ctx)
    return bool(returned) and (_reaches_someone_else(op, ctx) or owned or any(p.check in holds for p in returned))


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
        if again.status == "ambiguous" and len(again.candidates) > 1 and person in again.candidates:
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
            return f"who-is:{name}:{','.join(r.candidates)}"
        if (written := _as_written(r.person, ctx)) is not None:
            form, candidates = written
            return f"who-is:{form}:{','.join(candidates)}"
    if isinstance(op, PersonAddOp) and ctx.inputs.trust == "untrusted" and not ctx.confirmed_by_pm:
        return "A new person named only in outside content: add them?"
    outside = ctx.actor != "pm" and ctx.inputs.trust != "trusted" and not ctx.confirmed_by_pm
    if isinstance(op, ActionOwnersOp) and outside:
        # Who owes a to-do changes on the person's own word; outside content only suggests it.
        return "Outside content says someone else owes this now: change who owes it?"
    return None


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
    as written it would apply to other work and never to the work it came from."""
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
    ]


def _learning_evidence(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A learning answer whose evidence is the app's own words about the correction (its reason for setting a message
    aside, its record of what the person did) is refused, so it gets a fix round: a lesson rests on the person's words
    or the message's, never on what the app itself said (design 6.22)."""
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
    for i, op in enumerate(cs.ops):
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


def _quoted_history(raw_input: str) -> str:
    """The input's quoted earlier messages as comparable text: line marks (">") removed, case, quotes and spacing
    normalized, so a quote matches however a mail program wrapped or marked it."""
    quoted = split_message(raw_input).quoted
    lines = (re.sub(r"^[\s>]+", "", line) for line in quoted.splitlines())
    return normalize(" ".join(line for line in lines if line))


def _about_action(quote: str, action: Any, view: Any, ctx: Context) -> bool:
    """Whether a quote reads as being about the action: it shares words with the action's text, or it comes from a
    reply whose quoted history holds the action's own recorded words, which makes the whole reply about it."""
    return _shares_words(quote, action.data["text"]) or action.id in _thread_linked(view, ctx, {action.id})


def _thread_linked(view: Any, ctx: Context, among: set[str] | None = None) -> dict[str, str]:
    """The open actions a reply's quoted history links by rule, each with its quote that the history holds: a
    quote the action was recorded with, at least `THREAD_PROMISE_MIN_WORDS` long. Empty for input with no quoted
    history. `among` limits it to those action ids."""
    if not ctx.inputs.raw_input.strip():
        return {}
    history = _quoted_history(ctx.inputs.raw_input)
    if not history:
        return {}
    open_ids = {a.id for a in view.list("action") if a.data["status"] == "open" and (among is None or a.id in among)}
    linked: dict[str, str] = {}
    for entry in view.ledger(kind="action"):
        quote = (entry.get("evidence") or {}).get("quote")
        action_id = entry["record_id"]
        if action_id not in open_ids or action_id in linked or not isinstance(quote, str):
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
        for i, op in enumerate(cs.ops)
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
        elif normalize(side.quote) not in normalize(text) and not (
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

    quoted = [normalize(e.quote) for op in cs.ops if owned_by_pm(op) and (e := _evidence(op)) is not None]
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
    for op in cs.ops:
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
        reads = "as waiting for something to happen, which is a promise on hold (waiting_for)"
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


def _undated_todo(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """A to-do added with no date, when the input gives dates the rules can read and the answer asks nobody for the
    to-do's date, goes back once: the assistant gives it the working day that fits its owner, or asks the person once.
    A rule that only points; the assistant's answer to it stands (`JUDGMENT_LINTS`). A to-do that waits for something,
    is tied to a calendar entry, carries words for its date, or is a reply the person owes is left alone."""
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
            "working day that fits, or ask the person for its date (one question.add with asks_about date, for all the "
            "to-dos with no date).",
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
    if not own_note_text(ctx.store.read(), ctx):
        return []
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
        if e.data.get("status") == "proposed"
        and e.data.get("guess_until_kept")
        and e.data.get("kind_of_work")
        and e.data.get("person")
        and e.data["person"] != pm
    ]
    if not entries:
        return []
    said = f"{ctx.inputs.note or ''}\n{ctx.inputs.raw_input or ''}"
    named = ctx.people.mentioned_in(said) - {pm}
    problems = []
    for i, op in enumerate(cs.ops):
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
                    f"{entry.id}, from the user's correction and not yet kept, says {kind} is {who}'s work, and this "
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
    if any(isinstance(op, ActDraftOp) for op in cs.ops):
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
    return [
        Problem(
            name,
            level,
            i,
            f"Is the person's own note asking for a message to someone ({words!r})? If it is, draft it for them to "
            "approve with act.draft (the copy channel when no mail channel is offered) in place of a to-do to write "
            "it. If it isn't, answer again with what you had: your answer stands either way.",
            op.evidence.quote,
        )
        for i, op in todos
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
    for i, op in enumerate(cs.ops):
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
}


def _project_unfiled(cs: ChangesetIn, ctx: Context) -> list[Problem]:
    """An action, question, fact or note the assistant gave no project, which the rules' signals would file anyway
    (`sides.file_by_people`, which has already stamped its guess as unsure), goes back once with that guess as a
    hint: the assistant files its own items. A guess from where the input arrived alone goes back to no one. Its
    second answer stands; if it still gives no project the guess is applied and stays marked unsure, for the person's
    review. The person's own settled project is not a guess and never comes here."""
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
            # Where the input arrived (a folder) says nothing of what an item is about: the guess is applied, marked
            # unsure for the person's review, without a model call to confirm an empty project that may be right.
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
                "File it there, or under another project, or leave it empty if you can't tell.",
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
    for project in ctx.store.read().list("project"):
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


def _claimant(sentence: str, words: list[str], ctx: Context) -> str | None:
    """The person on file a sentence says stated something ("Kit told me it ships on the 10th"): a name, or a bare
    first name only one person has, right before one of the claim words. None for the person themselves."""
    pattern = "|".join(re.escape(w) for w in words)
    for found in re.finditer(rf"((?:[A-Z][\w-]*\s+)?[A-Z][\w-]*)\s+(?i:{pattern})(?!\w)", sentence):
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
    for i, op in enumerate(cs.ops):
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
        for found in re.finditer(r"((?:[A-Z][\w-]*\s+)?[A-Z][\w-]*)['\u2019]s\b", text or ""):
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
    to = reply_lines._entries(headers["to"]) if headers.get("to") else (ctx.people.pm,)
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
    if not op.owners or {ctx.people.resolve(owner).person for owner in op.owners} != {ctx.people.pm}:
        return "off"
    head = reply_lines.leading_headers(ctx.inputs.raw_input)
    sender = head[0].get("from") if head else None
    if not sender or not reply_lines.sent_by_me(view, ctx.cfg, sender):
        return "off"
    return level if _asks_someone(evidence.quote, ctx) else "off"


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
    return op.filed_by.model_dump(mode="json") if op.filed_by is not None and op.project else None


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


class _DryRun(Exception):
    pass


def _validate_in_order(cs: ChangesetIn, ctx: Context) -> tuple[list[Problem], ChangesetIn, dict[tuple[str, str], Any]]:
    """Run plugin validators op by op against a transaction where the earlier ops are applied, then roll it all back,
    so a validator sees what earlier ops in the same changeset created. The checks of the active rules run on what
    each op wrote there. Nothing is kept and no event is published. Returns the problems found and the changeset with
    each `$new:<n>` value replaced by the id the earlier op made there, which the rest of the checks read, and those
    records as they were when made, so the checks that read saved records find them (`new_refs.WithMade`)."""
    found: list[Problem] = []
    news = NewRefs()
    resolved = list(cs.ops)
    try:
        with ctx.store.transaction(notify=False) as tx:
            earlier: list[tuple[str, list[dict[str, Any]]]] = []
            for i, op in enumerate(cs.ops):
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
                    written, _ = _apply_op(tx, op, ctx, _wctx(ctx, "dry-run", i, op), datetime.now(UTC).date())
                    found += _rule_problems(tx, ctx, i, op, written)
                    news.made(i, op.op, created_in(tx.pending[start:], op.op), tx)
                except NeedsPerson:  # held for the person by the real apply
                    tx.sql("ROLLBACK TO dry_op")
                    written = []
                    news.failed(i, op.op, "is waiting for you")
                except (Exception, SystemExit):  # the real apply meets the same failure and reports it
                    tx.sql("ROLLBACK TO dry_op")
                    written = []
                    news.failed(i, op.op, "was refused")
                finally:
                    tx.sql("RELEASE dry_op")
                    earlier.append((op.op, written))
            raise _DryRun
    except _DryRun:
        pass
    return found, (cs if resolved == list(cs.ops) else cs.model_copy(update={"ops": resolved})), news.seen()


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
    try:
        with ctx.store.transaction(notify=False) as tx:
            earlier: list[tuple[str, list[dict[str, Any]]]] = []
            for i, op in enumerate(cs.ops):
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
                    written, _ = _apply_op(
                        tx,
                        _resolved_repeat(tx, op, ctx, earlier) if isinstance(op, ActionRepeatOp) else op,
                        ctx,
                        _wctx(ctx, "dry-run", i, op),
                        today,
                    )
                    news.made(i, op.op, created_in(tx.pending[start:], op.op))
                except NeedsPerson:
                    tx.sql("ROLLBACK TO trial_op")
                    news.failed(i, op.op, "is waiting for you")
                except StoreError as err:
                    tx.sql("ROLLBACK TO trial_op")
                    found[i] = str(err)
                    news.failed(i, op.op, f"was refused: {err}")
                finally:
                    tx.sql("RELEASE trial_op")
                    earlier.append((op.op, written))
            raise _DryRun
    except _DryRun:
        pass
    return found


def _wctx(ctx: Context, cs_id: str, index: int, op: OpModel) -> WriteContext:
    evidence = _evidence(op)
    ev = None
    if evidence is not None:
        ev = {"source": ctx.inputs.evidence_source(evidence.quote), "quote": evidence.quote}
    return WriteContext(
        # The ledger records an approval under the standing yes as the person's, and the act names the yes.
        actor="pm" if ctx.actor == "reminders" and isinstance(op, ActApproveOp) else ctx.actor,
        trust=ctx.inputs.trust,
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

        return apply_move(ctx.store, tx, op, w), None
    if "/" in op.op:
        return ctx.store.plugins.apply(
            tx, op, w, links=lambda model, data: cross_side.check_record(tx, ctx.cfg, ctx, model, data)
        ), None
    if op.op in ("list.add", "list.rename", "list.merge", "list.retire"):
        from engine import lists

        return lists.apply(tx, op, w), None
    if isinstance(op, WorkDraftOp):
        from engine import action_work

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
    if op.op in ("view.add", "view.set", "view.remove"):
        from engine import views

        return views.apply(tx, ctx.cfg, op, w), None
    if isinstance(op, RuleAddOp):
        from engine.rules import add_rule

        ev = (
            {"source": w.evidence["source"] or ctx.inputs.source or "note", "quote": op.evidence.quote}
            if op.evidence is not None and w.evidence is not None
            else None
        )
        return add_rule(tx, ctx.store, op, w, _standing(tx, ctx, op), evidence=ev), None
    if isinstance(op, RuleRetireOp):
        from engine.rules import retire_rule

        return [{"kind": "rule", "id": retire_rule(tx, op, w)}], None
    if isinstance(op, RecordEditOp):
        edit_record(ctx.store, tx, op, w)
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
            from engine.organizations import adopt_name

            data["organization"] = _resolve_org(
                tx, ctx, w, op.organization, sides.side_of_project(tx, ctx.cfg, op.parent) if op.parent else None
            )
            adopt_name(tx, data["organization"], data["name"], w)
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
        )
        return [{"kind": "person", "id": op.person}], None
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
    trust = ctx.inputs.trust
    source = ctx.inputs.source
    touched: list[dict[str, Any]] = []

    def made(kind: str, rid: str) -> None:
        touched.append({"kind": kind, "id": rid})

    if isinstance(op, AnswerOp):
        cites = [{"quote": c.quote, "source": ctx.inputs.evidence_source(c.quote)} for c in op.cites]
        data = {"request": ctx.inputs.request, "text": op.text, "cites": cites}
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
            "supersedes": op.supersedes,
            "basis": basis,
            "said_by": said_by,
            "event": series_module.placement(tx, op.event, op.series, today, zone(ctx.cfg)),
            "series": op.series,
            "about": op.about,
            "reaches_children": op.reaches_children,
            "on": op.on.isoformat() if op.on else None,
            "on_kind": op.on_kind,
        }
        made("fact", tx.create("fact", data, w).id)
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
            kept = deliveries.match(tx.list("event"), op.delivery.order, op.delivery.tracking)
            if kept is not None:
                # A later mail about the same order or parcel: the entry already there changes, never a second one.
                changes = deliveries.merged(kept, op, received)
                if changes.keys() & {"start", "end", "delivery"}:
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
        if op.kind == "person" and op.field == "org":
            from engine import organizations, sides

            held = sides.person_sides(tx, ctx.cfg, cur.data)
            own = held[0] if len(held) == 1 else _single_side(_item_sides(tx, ctx, op))
            value = _resolve_org(
                tx, ctx, w, value, own, frozenset(organizations.domains_of_person(tx, ctx.cfg, op.id))
            )  # the assistant names an organization; people refer to it by id
        if w.actor != "pm" and model_for(op.kind).needs_person(op.field, value):
            raise NeedsPerson(f"only you can set {op.field} on a {op.kind}")
        changes = {op.field: value}
        if op.kind == "action":
            changes = _without_guess(cur, changes)
        if op.kind == "person" and op.field in ("side", "sides"):
            from engine import sides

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

            keep_names_together(tx, op.kind, op.id, value, w)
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
        owners = [{"person": ctx.people.resolve(n).person} for n in op.owners]
        if (
            not owners
            and ctx.people.pm
            and (_on_personal(tx, ctx.cfg, op.project) or ctx.actor == "pm" or _from_pm(tx, ctx))
        ):
            # On Personal, or in the person's own note, an action that names nobody is the person's own.
            owners = [{"person": ctx.people.pm}]
        ev = {"source": w.evidence["source"] or source or "note", "quote": op.evidence.quote}
        named = bool((op.waiting_for or "").strip()) or op.due_at_event
        due, check = _due(tx, ctx, source, op.due_words, op.due, settled=named)
        # A day nothing in the input says is the assistant's own reckoning: kept, and marked for the person to check.
        check = check or (due is not None and due_unstated(op, ctx))
        placed = series_module.placement(tx, op.event, op.series, today, zone(ctx.cfg))
        due_event = placed if op.due_at_event and placed else None
        if due_event:
            due, check = _event_day(tx, due_event, ctx.cfg), False
        same = _identical_open(tx, op, source, due, ctx)
        if same is not None:
            _merge_promise(tx, same, op, ctx, w, due, check, ev, today, source)
            made("action", same.id)
            return touched, None
        said = ctx.people.resolve(op.said_by) if op.said_by else None
        data = {
            "text": op.text,
            "owners": owners,
            "due": due.isoformat() if due else None,
            "due_words": " ".join(op.due_words.split()) if op.due_words else None,
            "due_check": check,
            "promised_to": [ctx.people.resolve(n).person for n in op.promised_to],
            "basis": op.basis,
            "said_by": said.person if said is not None and said.status == "ok" else None,
            "due_event": due_event,
            "due_by_person": due is not None and _persons_own(tx, ctx),
            "on_hold": {"waiting_for": " ".join(op.waiting_for.split()), "since": today.isoformat()}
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
            "reply": op.reply,  # a draft: it stays unreviewed until the person approves or rewords it
            "reply_reviewed": False,
            "reply_owed": op.reply_owed,
            "replies_to": source if op.reply_owed else None,
            "asker": reply_lines.asker_of(ctx.people, ctx.inputs.raw_input) if op.reply_owed else None,
        }
        action = tx.create("action", data, w)
        made("action", action.id)
        if not owners:
            q = _pm_question(
                tx,
                w,
                ctx,
                f"Pick an owner: {op.text}",
                "routing",
                options=[],
                resolves={"kind": "owner", "action": action.id, "changeset": w.changeset},
                projects=[op.project] if op.project else None,  # the question sits where the action it asks about does
            )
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
        _next_occurrence(tx, ctx, cur, w, made)
    elif isinstance(op, ActionHoldOp):
        cur = tx.get("action", op.id)
        hold = {"waiting_for": " ".join(op.waiting_for.split()), "since": today.isoformat()}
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
            changes |= {"due_event": None, "due_by_person": due is not None and _persons_own(tx, ctx)}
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
                answer = ", ".join(o["person"] for o in owners)
                tx.update("question", q.id, {"status": "answered", "answer": answer}, w, read_version=q.version)
                made("question", q.id)
    elif isinstance(op, ActionDropOp):
        cur = tx.get("action", op.id)
        reason = " ".join(op.reason.split())
        tx.update("action", op.id, {"status": "dropped", "dropped_reason": reason}, w, read_version=cur.version)
        made("action", op.id)
        _next_occurrence(tx, ctx, cur, w, made)
        if op.event or op.series:
            # Called off because it moved into a meeting: it goes on that meeting's agenda, linked, so it isn't lost.
            moved = AgendaAddOp(event=op.event, series=op.series, action=op.id)
            by = ctx.people.pm if _persons_own(tx, ctx) else None
            made(*agenda_module.add(tx, moved, w, by=by, at=ctx.store.clock()))
        if ctx.actor == "pm" and ctx.corrections:
            # Dropping a reply the assistant said was owed says none was: its own kind of correction.
            _record_dropped(
                tx, ctx, "action", op.id, reason, "no_reply_needed" if cur.data.get("reply_owed") else "dropped"
            )
    elif isinstance(op, ActionRepeatOp):
        if op.id.startswith("@") or op.words is not None:
            raise StoreError("the repeat was not read before it was applied")
        cur = tx.get("action", op.id)
        changes: dict[str, Any] = {"repeat": None}
        if op.rule is not None:
            changes = {
                "repeat": {"rule": op.rule, "phrase": " ".join(op.phrase.split()), "start": op.start.isoformat()}
            }
            if cur.data.get("due") is None:
                # A repeat starts on a day: a to-do with none is due on it.
                changes |= {"due": op.start.isoformat(), "due_words": None, "due_check": False, "due_event": None}
                changes["due_by_person"] = _persons_own(tx, ctx)
        tx.update("action", op.id, changes, w, read_version=cur.version)
        made("action", op.id)
    elif isinstance(op, ActionMoveOp):
        cur = tx.get("action", op.id)
        due, check = _due(tx, ctx, source, op.due_words, op.due)
        words = " ".join(op.due_words.split()) if op.due_words else None
        changes = {"due": due.isoformat() if due else None, "due_words": words, "due_check": check}
        changes |= {"due_event": None, "due_by_person": due is not None and _persons_own(tx, ctx)}
        tx.update("action", op.id, changes, w, read_version=cur.version)
        made("action", op.id)
    elif isinstance(op, ActionTieOp):
        from engine import entry_ties

        cur = tx.get("action", op.id)
        tx.update(
            "action",
            op.id,
            entry_ties.tied_fields(tx.get("event", op.event), zone(ctx.cfg)),
            w,
            read_version=cur.version,
        )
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
                "text": f"{cur.data['title']} {op.answer}",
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
        org = _resolve_org(tx, ctx, w, op.org, _single_side(_item_sides(tx, ctx, op)))
        data = {
            "full_name": op.full_name,
            "role": op.role,
            "org": org,
            "aliases": op.aliases,
            # The spelling is verified when the person gave it: their own change or their own note.
            "name_verified": ctx.actor == "pm" or _from_pm(tx, ctx),
        }
        if op.first_name:
            data["first_name"] = " ".join(op.first_name.split())
        new_person = tx.create("person", data, w).id
        made("person", new_person)
        if w.changeset != "dry-run":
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
        from engine import side_needed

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
        from engine import side_needed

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


def _found_dates(ctx: Context, view: Any, ops: list[OpModel]) -> list[OpModel]:
    """The dated facts the rules find in an input the assistant read, for the dates its answer lacks
    (`engine/dated_scan.py`): only for the extraction of an input that isn't the person's own words, never for mail the
    assistant's sorting or the person said is an automated notice. Each carries the group that holds it for the
    person's yes."""
    if origin_of(ctx).get("task") != "notes" or _persons_own(view, ctx) or not ctx.inputs.raw_input.strip():
        return []
    from engine.reply_split import split_message

    if _said_notice(ctx):
        return []
    head = reply_lines.leading_headers(ctx.inputs.raw_input)
    text = split_message(head[1] if head else ctx.inputs.raw_input).new
    today = local_day(datetime.fromisoformat(ctx.store.clock()), zone(ctx.cfg))
    return list(dated_scan.proposals(ctx.cfg, view, text, ctx.inputs.source, ops, today))


def _next_occurrence(tx: Tx, ctx: Context, ended: Any, w: WriteContext, made: Any) -> None:
    """When an action that repeats ends, its next occurrence is made in the same change, so Undo takes both back."""
    from engine import repeats

    if ended.data.get("repeat"):
        found = repeats.make_next(tx, ended, w, repeats.local_today(ctx.store, ctx.cfg))
        if found:
            made("action", found)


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
    from engine.due_phrases import load_holidays, resolve

    language = (ctx.cfg.workspace.language or "en-US").replace("_", "-")
    if not (words or "").strip() or not language.lower().startswith("en"):
        return None
    locale = "en_US" if language.lower().startswith("en-us") else "en_GB"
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
    )
    # One day read with doubt ("next Friday", a year-less date far ahead) is checked; a range is due at its end.
    doubtful = not found.exact and found.start == found.end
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
        # Words the rules can't read as a day: a date the assistant gave is kept for the person to check, unless the
        # op itself names the condition the words wait for.
        return given, given is not None and not settled
    if given is None:
        return None, False
    return given, reading.doubtful or reading.day != given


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
    if isinstance(op, QuestionUpdateOp):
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
    tx.update("question", qid, changes, w, read_version=cur.version)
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
    tx.update("action", op.id, {"reply": text, "reply_reviewed": True}, w, read_version=cur.version)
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
    waiting = found.data.get("status") == "proposed" and found.data.get("guess_until_kept")
    if not waiting and (found.data.get("status") != "active" or not found.data.get("kind_of_work")):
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
    """The not-yet-kept entry a to-do's owner came from when the run didn't say so: the run was given the entry (its
    knowledge log lists it), the entry names someone the to-do now names as an owner (a routing entry's person, a
    person its words or its scope name), and the input itself names nobody of them. Such a to-do is marked as a guess
    like one the run listed, so it is never an unmarked decision of a lesson the person hasn't kept."""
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
        if found is None or found.data.get("status") != "proposed" or not found.data.get("guess_until_kept"):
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
            "at": ctx.store.clock(),
        },
        WriteContext(actor="pm", trust="trusted", op="change_requested"),
        ctx.store.clock(),
    )


def _typed_note_evidence(ctx: Context, op: Any) -> bool:
    """Whether what an op quotes is in the note the person typed and nowhere in the outside content beside it."""
    quote = getattr(getattr(op, "evidence", None), "quote", None)
    if not quote or not ctx.inputs.note:
        return False
    said = normalize(quote)
    return bool(said) and said in normalize(ctx.inputs.note) and said not in normalize(ctx.inputs.raw_input)


def _describing_update_from_learning(view: Any, ctx: Context, op: Any) -> bool:
    """Whether a change to an entry of what was learned comes from learning about a correction and only describes,
    before and after the change: such a change applies at once, as an entry that learning adds does, and the person
    says "That's wrong" if it is (design 6.22). One that grants power, before or after, waits for the person."""
    if getattr(op, "op", None) not in KNOWLEDGE_UPDATE_OPS or not ctx.inputs.request:
        return False
    request = view.get("request", ctx.inputs.request)
    if request is None or not learn.is_learning(request.data.get("task")):
        return False
    current = view.get(knowledge.OP_KIND[op.op], op.id)
    if current is None:
        return False
    after = {**current.data, **op.changes()}
    return not learning_effects.grants_power(current.kind, current.data) and not learning_effects.grants_power(
        current.kind, after
    )


def _standing(tx: Tx, ctx: Context, op: Any = None) -> knowledge.Standing:
    """Who a knowledge op comes from, as the entry it adds records it: the person's own words or act, content they
    report or that came in, or the assistant's own generalization."""
    person = ctx.actor == "pm" or ctx.confirmed_by_pm or _from_pm(tx, ctx)
    request = tx.get("request", ctx.inputs.request) if ctx.inputs.request else None
    reported = request is not None and request.data["origin"] in ("input", "pm")
    if not person and request is not None and learn.is_learning(request.data["task"]):
        # Learning from a correction restates it in the assistant's own words: a proposal the person reads, and
        # whose wording is theirs once they keep it.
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
            corroborate=ctx.cfg.dispatch.knowledge.corroborate_messages,
            cfg=ctx.cfg,
        )
    if (
        not person
        and request is not None
        and request.data["origin"] == "pm"
        and not is_reported(_source_data(tx, request))
        and _typed_note_evidence(ctx, op)
    ):
        # The person typed this on an item that came in from outside: their words are theirs, offered for Keep, and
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
            corroborate=ctx.cfg.dispatch.knowledge.corroborate_messages,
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
        trust=ctx.inputs.trust,
        source=ctx.inputs.source,
        request=ctx.inputs.request or None,
        now=ctx.store.clock(),
        hold_days=ctx.cfg.dispatch.knowledge.discards_hold_days,
        alike=ctx.cfg.dispatch.knowledge.discard_similarity,
        corroborate=ctx.cfg.dispatch.knowledge.corroborate_messages,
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


def _routing_question(tx: Tx, op: OpModel, index: int, cs_id: str, ctx: Context, reason: str) -> str:
    _, name, candidates = reason.split(":", 2)
    waiting = _open_who_is(tx, cs_id, name)
    if waiting is not None:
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
        resolves={"kind": "held-op", "changeset": cs_id, "op": index, "name": name},
    )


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
) -> None:
    """Apply a held op, optionally saying who an unresolved name is. With `business`, the name is a business and no
    person: it is kept as an organization, and the to-dos waiting on it go ahead without it. With `organization`, a step
    held on "is this the same organization?" is applied naming that one (without it, the person's yes adds another
    organization). With `instead`, that op is applied in its place and written into the changeset as the op that was
    applied. With `ws`, the names in it are read in the context of the input's saved text, as they were when the
    changeset was made. Saying who a name is also applies every other op of the changeset waiting on the same question,
    and records one signal."""
    now = now or datetime.now(UTC)
    cs = store.read().get("changeset", changeset_id)
    if cs is None:
        raise StoreError(f"there is no changeset {changeset_id}")
    first = cs.data["ops"][index]
    qid = first.get("question")
    name = (qid and _question_name(store, qid)) or None
    others = []
    if (person is not None or business) and name is not None:
        others = [o["index"] for o in cs.data["ops"] if o["index"] != index and o["status"] == "held"]
        others = [i for i in others if cs.data["ops"][i].get("question") == qid]
    routed = {"question": qid, "person": person, "name": name} if person is not None and name is not None else None
    _release_one(
        store,
        cfg,
        changeset_id,
        index,
        person=person,
        now=now,
        ws=ws,
        routed=routed,
        instead=instead,
        organization=organization,
        business=business,
    )
    for other in others:
        _release_one(store, cfg, changeset_id, other, person=person, now=now, ws=ws, business=business)
    if person is not None and name is not None:
        _release_same_name_elsewhere(store, cfg, changeset_id, person, name, now=now, ws=ws)
    _release_waiting_on(store, cfg, changeset_id, index, now=now, ws=ws)


def _release_waiting_on(
    store: Store, cfg: Config, changeset_id: str, index: int, *, now: datetime, ws: Workspace | None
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
        if other["status"] != "held" or other["index"] == index:
            continue
        try:
            if other.get("waits_for") == index:
                _release_one(store, cfg, changeset_id, other["index"], person=None, now=now, ws=ws)
            elif (
                person
                and other.get("question")
                and any(_same_name(_question_name(store, other["question"]), n) for n in names if n)
            ):
                name = _question_name(store, other["question"])
                routed = {"question": other["question"], "person": person, "name": name}
                _release_one(store, cfg, changeset_id, other["index"], person=person, now=now, ws=ws, routed=routed)
            else:
                continue
        except StoreError:
            continue
        _release_waiting_on(store, cfg, changeset_id, other["index"], now=now, ws=ws)


def _release_same_name_elsewhere(
    store: Store, cfg: Config, changeset_id: str, person: str, name: str, *, now: datetime, ws: Workspace | None
) -> None:
    """A name asked about in more than one input is answered once: the held items of the other changesets waiting on the
    same name are released with the same person. One that can't be released now stays waiting on its own question."""
    for q in store.read().find("question", {"kind": "routing", "status": "open"}):
        r = q.data.get("resolves") or {}
        if r.get("kind") != "held-op" or r.get("changeset") == changeset_id or not _same_name(r.get("name"), name):
            continue
        other = store.read().get("changeset", r["changeset"])
        if other is None:
            continue
        held = [o["index"] for o in other.data["ops"] if o["status"] == "held" and o.get("question") == q.id]
        for n, index in enumerate(held):
            try:
                _release_one(
                    store,
                    cfg,
                    r["changeset"],
                    index,
                    person=person,
                    now=now,
                    ws=ws,
                    routed={"question": q.id, "person": person, "name": name} if n == 0 else None,
                )
            except StoreError:
                continue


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
) -> None:
    cs = store.read().get("changeset", changeset_id)
    if cs is None:
        raise StoreError(f"there is no changeset {changeset_id}")
    outcomes = cs.data["ops"]
    outcome = outcomes[index]
    if outcome["status"] != "held":
        raise StoreError("that item isn't waiting for you")
    if referenced(outcome["op"]):
        # What it names from earlier steps ($new:<n>) is filled in from the records those steps made once applied.
        made: dict[int, str] = {}
        for n, _ in referenced(outcome["op"]):
            earlier = outcomes[n] if 0 <= n < len(outcomes) else None
            records = (earlier or {}).get("records") or [] if earlier and earlier["status"] == "applied" else []
            if not records:
                said = (earlier or {}).get("label") or "an earlier step"
                raise StoreError(f"it comes in with {said}, which isn't in yet")
            # The record of the step's own kind (a project for project.add, though its organization came first).
            own = str(earlier["op"].get("op", "")).rsplit("/", 1)[-1].split(".", 1)[0]
            made[n] = next((r["id"] for r in records if r.get("kind") == own), records[0]["id"])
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
    if instead is not None:
        op = instead
        outcome["op"] = op.model_dump(mode="json", exclude_none=True)
    if business:
        if name is None:
            raise StoreError("that item isn't waiting to hear who someone is")
        op = _as_business(op, name)
        outcome["op"] = op.model_dump(mode="json", exclude_none=True)
    req = store.read().get("request", cs.data["request"])
    text = source_text(ws, store, req.data.get("source")) if ws is not None and req is not None else ""
    people = People.for_input(
        store, cfg, cs.data["request"], text, learns=request_learns(store, req.data) if req is not None else True
    )
    inputs = Inputs(cs.data["request"], req.data.get("source") if req else None, "", "", cs.data["trust"])
    ctx = Context(store, cfg, people, tuple(), inputs, confirmed_by_pm=True, reporter=outcome.get("reporter"))
    refusals = store.plugins.validators(op)
    if refusals:
        raise StoreError("; ".join(refusals))
    with store.transaction() as tx:
        if outcome.get("question"):
            q = tx.get("question", outcome["question"])
            if q and q.data["status"] == "open":
                tx.update(
                    "question",
                    q.id,
                    {"status": "answered", "answer": person or ("business" if business else "added")},
                    WriteContext(actor="pm", trust="trusted", op="question.answer"),
                    read_version=q.version,
                )
        if business and name is not None:
            from engine import organizations

            if organizations.find(tx, name) is None:
                organizations.resolve(tx, name, WriteContext(actor="pm", trust="trusted", op="question.answer"))
        if routed is not None:
            _record_routed(tx, cfg, now, changeset_id, routed["question"], routed["person"], routed["name"])
        still = _needs_person_choice(op, ctx)
        if still is not None and still.startswith("who-is"):
            outcome["op"] = op.model_dump(mode="json", exclude_none=True)
            outcome["question"] = _routing_question(tx, op, index, changeset_id, ctx, still)
            tx.update(
                "changeset",
                changeset_id,
                {"ops": outcomes},
                WriteContext(actor="pm", trust="trusted", op="changeset.release"),
                read_version=cs.version,
            )
            return
        w = WriteContext(
            actor="pm",
            trust="trusted",
            op=f"{op.op}#{index}",
            changeset=changeset_id,
            request=cs.data["request"],
            evidence=outcome["op"].get("evidence")
            and {"source": inputs.source, "quote": outcome["op"]["evidence"]["quote"]},
        )
        if isinstance(op, ActionRepeatOp):
            op = _resolved_repeat(tx, op, ctx, [(o["op"]["op"], o.get("records") or []) for o in outcomes[:index]])
        records, question = _apply_op(tx, op, ctx, w, now.date())
        if not outcome.get("question"):
            # What it was held for, so taking back the person's yes puts the question back as it was (`unrelease_held`).
            outcome["held_reason"] = outcome.get("reason")
            outcome.pop("taken_back", None)
        outcome.update(status="applied", records=records, reason=None)
        if question:
            outcome["question"] = question
        status = "held" if any(o["status"] == "held" for o in outcomes) else "applied"
        tx.update(
            "changeset",
            changeset_id,
            {"ops": outcomes, "status": status},
            WriteContext(actor="pm", trust="trusted", op="changeset.release"),
            read_version=cs.version,
        )

    store.plugins.publish("changeset.applied", applied_payload(store, changeset_id), follows=changeset_id)


DECLINED_REASON = "You kept it as it was."


def unrelease_held(store: Store, changeset_id: str, index: int) -> UndoReport:
    """Take back the person's yes to a held question: what it did is undone as `undo` does, and the question waits for
    them again, as it was. It is marked `taken_back`, so the gate's count of endings still counts the yes as undone."""
    cs = store.read().get("changeset", changeset_id)
    if cs is None:
        raise StoreError(f"there is no changeset {changeset_id}")
    outcomes = cs.data["ops"]
    if not 0 <= index < len(outcomes) or outcomes[index]["status"] != "applied" or "held_reason" not in outcomes[index]:
        raise StoreError("that item wasn't answered, so there is nothing to take back")
    report = undo(store, changeset_id, [index])
    if index not in report.restored:
        return report
    cs = store.read().get("changeset", changeset_id)
    assert cs is not None
    outcomes = cs.data["ops"]
    outcomes[index].update(status="held", reason=outcomes[index].pop("held_reason"), taken_back=True)
    with store.transaction() as tx:
        tx.update(
            "changeset",
            changeset_id,
            {"ops": outcomes, "status": "held"},
            WriteContext(actor="pm", trust="trusted", op="changeset.unrelease"),
            read_version=cs.version,
        )
    return report


def decline_held(store: Store, changeset_id: str, index: int, *, now: datetime | None = None) -> None:
    """Keep things as they are for a held op: it is not applied, it leaves the person's list, and one `held_declined`
    signal records the choice for the assistant to learn from. Undo is `undecline_held`."""
    decline_held_many(store, changeset_id, [index], now=now)


def decline_held_many(store: Store, changeset_id: str, indices: list[int], *, now: datetime | None = None) -> None:
    """Keep things as they are for several held ops of one changeset at once, in one write: none is applied, they leave
    the person's list, and each has its own `held_declined` signal. Nothing changes when any of them isn't waiting."""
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
    for index in chosen:
        chosen += [
            o["index"]
            for o in outcomes
            if o["status"] == "held"
            and o["index"] not in chosen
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
    declined = []
    for index in chosen:
        outcome = outcomes[index]
        target = outcome["op"].get("id") or outcome["op"].get("question") or ""
        outcome.update(status="undone", held_reason=outcome.get("reason"), reason=DECLINED_REASON)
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
        for outcome, target in declined:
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


def undecline_held(store: Store, changeset_id: str, index: int) -> None:
    """Take back keeping things as they are: the op waits for the person again, and what the assistant would have
    learned from the choice is netted out."""
    cs = store.read().get("changeset", changeset_id)
    if cs is None:
        raise StoreError(f"there is no changeset {changeset_id}")
    outcomes = cs.data["ops"]
    if (
        not 0 <= index < len(outcomes)
        or outcomes[index]["reason"] != DECLINED_REASON
        or outcomes[index]["status"] != "undone"
    ):
        raise StoreError("that item wasn't kept as it was")
    outcome = outcomes[index]
    outcome.update(status="held", reason=outcome.pop("held_reason", None))
    with store.transaction() as tx:
        tx.update(
            "changeset",
            changeset_id,
            {"ops": outcomes, "status": "held"},
            WriteContext(actor="pm", trust="trusted", op="changeset.undecline"),
            read_version=cs.version,
        )
    learn.net_out(store, "held_declined", [changeset_id])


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
        tx.update("action", action_id, {"owners": [{"person": person}], "status": "open"}, w, read_version=a.version)
        tx.update("question", question_id, {"status": "answered", "answer": person}, w, read_version=q.version)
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
        tx.update("action", into, {"notes": notes}, w, read_version=target.version)
        reason = words.folded_reason.format(text=target.data["text"])
        tx.update("action", held_id, {"status": "dropped", "dropped_reason": reason}, w, read_version=held.version)
        tx.update("question", qid, {"status": "dropped", "dropped_reason": reason}, w, read_version=question.version)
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
    tx: Tx, cfg: Config, now: datetime, changeset_id: str | None, question_id: str, person: str, name: str | None
) -> None:
    """Record that the person said who a name or an owner is, and queue what the assistant learns from it."""
    refs = [r for r in (changeset_id, question_id, person) if r]
    w = WriteContext(actor="pm", trust="trusted", op="routed")
    made = tx.get("changeset", changeset_id) if changeset_id else None
    data = {
        "kind": "routed",
        "refs": refs,
        "changeset": changeset_id,
        "run": made.data.get("run") if made is not None else None,
        "note": name,
        "at": now.isoformat(),
    }
    learn.record(tx, cfg, data, w, now)
    _keep_alias(tx, person, name, w)


def _keep_alias(tx: Tx, person_id: str, name: str | None, w: WriteContext) -> None:
    """A second spelling the person said is someone becomes an alias on that person, so one person's promises never
    split into two lists. Only a name of two or more words: a bare first name could later match the wrong person
    without anyone being asked."""
    spelled = " ".join((name or "").split())
    person = tx.get("person", person_id)
    if person is None or len(spelled.split()) < 2:
        return
    known = [person.data["full_name"], *person.data.get("aliases", [])]
    if spelled.casefold() in {n.casefold() for n in known}:
        return
    aliases = [*person.data.get("aliases", []), spelled]
    tx.update("person", person_id, {"aliases": aliases}, w, read_version=person.version)


def _question_name(store: Store, qid: str) -> str | None:
    q = store.read().get("question", qid)
    return (q.data.get("resolves") or {}).get("name") if q else None


def _substitute(op: OpModel, name: str, person: str) -> OpModel:
    if isinstance(op, ActionAddOp):
        return op.model_copy(update={"owners": [person if _same_name(o, name) else o for o in op.owners]})
    if isinstance(op, QuestionAddOp) and _same_name(op.to, name):
        return op.model_copy(update={"to": person})
    if isinstance(op, ActDraftOp):
        named = [
            r.model_copy(update={"person": person}) if r.person and _same_name(r.person, name) else r
            for r in op.target.recipients
        ]
        return op.model_copy(update={"target": op.target.model_copy(update={"recipients": named})})
    return op


def _as_business(op: OpModel, name: str) -> OpModel:
    """The held step without the name the person said is a business: a to-do is owed by and promised to people only.
    A question or a message to that name still needs a person to go to, so it can't be answered this way."""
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
    if isinstance(op, RecordSetOp) and op.kind == "person" and op.field == "org":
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


def undo(store: Store, changeset_id: str, indices: list[int] | None = None) -> UndoReport:
    """Undo applied ops of a changeset by group: all or nothing within a group, skipping a group with a conflict."""
    cs = store.read().get("changeset", changeset_id)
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
    entries = store.read().changes_of(changeset_id)
    with store.transaction() as tx:
        for group in chosen:
            members = groups[group]
            idx = {o["index"] for o in members}
            mine = _with_draft_edits(
                store, tx, _with_answers(store, tx, [e for e in entries if _op_index(e["op"]) in idx])
            )
            conflict = (
                acts.undo_problem(tx, mine)
                or redactions.undo_problem(tx, mine)
                or _conflict(tx, mine)
                or _breaks_rules(store, tx, mine)
            )
            if conflict:
                report.skipped.append({"ops": sorted(idx), "reason": conflict})
                continue
            _revert(tx, mine, changeset_id)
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
    if report.restored:
        store.plugins.publish("changeset.undone", {"id": changeset_id, "ops": report.restored}, follows=changeset_id)
        _undo_followups(store, cs.data.get("followups") or [], outcomes, report)
    if report.skipped:
        report.kept = _kept_acts(store, [changeset_id, *(cs.data.get("followups") or [])])
    return report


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
    for e in entries:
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
        for e in store.read().ledger(kind=kind, record_id=rid):
            if e["op"] in ANSWER_OPS and e["seq"] not in seen:
                kept.append(e)
    return kept


def _unanswered_owner_question(q: Any) -> bool:
    """Whether a "Pick an owner" question is still waiting: it belongs to the one action it asks about, so undoing
    the op that made that action takes the question away too."""
    return (q.data.get("resolves") or {}).get("kind") == "owner" and q.data.get("status") in ("open", "sent")


def _breaks_rules(store: Store, tx: Tx, entries: list[dict[str, Any]]) -> str | None:
    """Why undoing these entries would break a rule the records declare, or None: bringing back a record whose unique
    values another live record now has, or removing a record something else still refers to."""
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
            users = [u for u in store.plugins._referrers(tx)(kind, rid) if u not in touched]
            if users:
                return f"{kind} {rid} is now referred to by {users[0][0]} {users[0][1]}"
    return None


def _op_index(op_name: str) -> int | None:
    _, _, idx = op_name.rpartition("#")
    return int(idx) if idx.isdigit() else None


def _conflict(tx: Tx, entries: list[dict[str, Any]]) -> str | None:
    """Why undoing these entries would overwrite a later change, or None. A field written again since counts only
    while it holds something other than what these entries set: a later change that was itself undone has left it as
    they left it."""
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
            clash = {
                f for f in {r["field"] for r in later} & info["fields"] if current.data.get(f) != info["set_to"].get(f)
            }
            if clash or current.deleted:
                return f"{kind} {rid} changed since ({', '.join(sorted(clash)) or 'deleted'})"
    return None


def _revert(tx: Tx, entries: list[dict[str, Any]], changeset_id: str) -> None:
    w = WriteContext(actor="pm", trust="trusted", op="undo", changeset=changeset_id)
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
            continue
        created = any(r["version"] == 1 for r in rows)
        if created:
            tx.delete(kind, rid, w, read_version=current.version)
            continue
        before: dict[str, Any] = {}
        for r in sorted(rows, key=lambda r: r["seq"]):
            if r["field"] and r["field"] not in before:
                before[r["field"]] = r["before"]
        tx.update(kind, rid, before, w, read_version=current.version)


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
    all_or_nothing: bool = False,
    corrections: bool = True,
    side_removal: bool = False,
    edit_signals: str = "each",
) -> str:
    """Apply ops the person made on screen (an edit, a review's choices) as theirs. Returns the changeset id. `note` is
    words the person wrote with the change, which an op may quote as its evidence. With `all_or_nothing`, one op the
    applier refuses leaves every op of the change unapplied. With `corrections` off, a drop writes no correction.
    `side_removal` marks the person removing a side, the one change that may move or end a side's anchor.
    `edit_signals` says how many `edited` signals the change writes (`Context.edit_signals`)."""
    from engine.names import People
    from engine.ops import CHANGESET

    changeset = CHANGESET.validate_python({"summary": summary, "ops": ops}, context={"op_models": store.plugins.ops})
    with store.transaction() as tx:
        request = tx.create(
            "request",
            {"task": task, "origin": "pm", "state": "done", "note": summary, "created_at": store.clock()},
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
        edit_signals=edit_signals,
    )
    cs_id = apply_changeset(
        changeset, [], ctx, run=None, extra={"reviewed": True, "reviewed_by": "person"}, all_or_nothing=all_or_nothing
    )
    refused = [o for o in store.read().get("changeset", cs_id).data["ops"] if o["status"] == "refused"]
    if refused:
        raise StoreError(refused[0].get("reason") or "that couldn't be done")
    with store.transaction() as tx:
        current = tx.get("request", request.id)
        tx.update(
            "request",
            request.id,
            {"changeset": cs_id},
            WriteContext("engine", "trusted", "screen.request"),
            read_version=current.version,
        )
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

#: The ops that make something the person can open: a draft of text, a message to send, a write-up or a file. A
#: plugin's own op may make one too.
MAKING_OPS = frozenset(
    {"text.draft", "text.propose", "text.edit", "file.add", "report.draft", "act.draft", "action.reply"}
)
#: The kinds of record whose text and links count as ones the workspace holds.
LINK_KINDS = ("project", "source", "question", "fact", "note", "action", "event", "organization")


class _FirstWeek:
    """The lints on what a question or a draft says and on a project's summary, with what they compare against read
    once per check: the addresses the workspace holds and the names it knows."""

    def __init__(self, ctx: Context, view: Any, names: NamesAside | None = None):
        self.ctx = ctx
        self.view = view
        self.names = names or NamesAside(view)
        self._links: draft_checks.KnownLinks | None = None
        self._terms: list[str] | None = None
        self._people: list[list[str]] | None = None

    def known_links(self) -> draft_checks.KnownLinks:
        if self._links is None:
            known = draft_checks.KnownLinks()
            for text in (self.ctx.inputs.raw_input, self.ctx.inputs.note):
                known.add_text(text)
            for kind in LINK_KINDS:
                for record in self.view.list(kind):
                    known.add_values(record.data)
            for source in self.ctx.cfg.watch.sources:
                known.add_values(source.settings)
            known.add_text(self.ctx.cfg.server.public_url or "")
            self._links = known
        return self._links

    def known_terms(self) -> list[str]:
        """Names the workspace knows that aren't a person's: glossary terms, projects, organizations and teams."""
        if self._terms is None:
            self._terms = terms_of(self.view)
        return self._terms

    def people(self) -> list[list[str]]:
        if self._people is None:
            self._people = [draft_checks.person_names(p.data) for p in self.view.list("person")]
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
        for link in draft_checks.unknown_links(body, extra, self.known_links()):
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
    if phrase is None or any(op.op in MAKING_OPS or "/" in op.op for op in cs.ops):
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
