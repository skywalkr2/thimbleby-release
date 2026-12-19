"""API routes for the launch slice: hand in, What changed, review, Follow-ups, status and live updates.

Responses carry data, not wording: labels for what the assistant did come from the UI's wording sheet.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from api.schemas import (
    AccountChoice,
    AccountReadinessView,
    ActionApplied,
    ActionApply,
    ActionChoice,
    ActionGroup,
    ActionItem,
    ActionPreviewItem,
    ActionProposalView,
    ActionRequestView,
    ActionRun,
    ActionState,
    ActSideView,
    AgendaItemView,
    AgendaSpanView,
    AiState,
    Answer,
    AnswerGroupDone,
    AnswerGroupView,
    AnyChange,
    Applied,
    AppliedEntryView,
    ArrivedView,
    Ask,
    AssistantAccountRuns,
    AssistantChain,
    AssistantPaused,
    AssistantStatus,
    AuthorSpan,
    BackgroundLoopView,
    BackupCopyView,
    BackupStatus,
    BackupsView,
    BackupTargetView,
    BatchConfirmed,
    BatchConfirmIn,
    BatchUnconfirmed,
    BatchUnconfirmIn,
    BlockerView,
    ChangeItem,
    ChangesetView,
    CheckProblem,
    ChoiceOption,
    Created,
    CreateDraft,
    DeferIn,
    DocumentBlock,
    DocumentView,
    DropDone,
    EndingAnswer,
    EntryTodoMade,
    FieldView,
    FileChanged,
    FileEdit,
    FileForget,
    FileKindView,
    FileRemove,
    FileUse,
    FileUsedBy,
    FileView,
    FirstGoSorting,
    FirstGoStarted,
    FollowedUp,
    FollowupAction,
    FollowupAllowSides,
    FollowupQuestion,
    FollowupSection,
    GenericRecordView,
    Handed,
    HandedFile,
    HandedImage,
    HandIn,
    HandoverChoice,
    HandoverSideView,
    HandoverView,
    HeldChanged,
    HeldIn,
    HeldMessageChanged,
    HeldMessageIn,
    HeldMessageRestore,
    HeldSide,
    HeldWork,
    HoldChanged,
    HoldIn,
    HoldRestore,
    HoldsUpView,
    ImportantDateView,
    InboxCheckView,
    InboxView,
    ItemTitle,
    JobView,
    KeptAct,
    KindView,
    LeftOpenItem,
    LeftOutView,
    LimitedOutView,
    ListRenameIn,
    ListSuggestionView,
    ListValueIn,
    MadeView,
    MembershipFields,
    MembershipJoinIn,
    NetworkWait,
    Noted,
    NoteIn,
    NoteView,
    NudgeRecorded,
    NudgeSent,
    NudgeUnsent,
    NudgeView,
    Ok,
    OmittedOpView,
    OpMeta,
    Option,
    OpView,
    OrganizationIn,
    OrganizationPatch,
    OrganizationView,
    Origin,
    OutsideEditView,
    OwnerNameView,
    OwnerPick,
    OwnerSuggestionView,
    PanelRow,
    PanelView,
    PendingRestoreView,
    PeopleLeaveOutIn,
    PeoplePasteDone,
    PeoplePasteEntry,
    PeoplePasteIn,
    PeoplePasteMatch,
    PeoplePastePreview,
    PeopleSuggestionsView,
    PersonActionView,
    PersonChoice,
    PersonFactsSide,
    PersonForget,
    PersonForgotten,
    PersonIn,
    PersonLookCostView,
    PersonMemberships,
    PersonMembershipView,
    PersonPatch,
    PersonRemoval,
    PersonSuggestion,
    PersonView,
    PickSide,
    PluginStatusView,
    PointedView,
    ProjectEndingChoice,
    ProjectEndingDone,
    ProjectEndingItem,
    ProjectEndingView,
    ProjectIn,
    ProjectPatch,
    ProjectRoleIn,
    ProjectView,
    ProposedFile,
    ProposedOp,
    QuestionHold,
    QueueLineView,
    ReadVersion,
    RecordEdit,
    RecordPageView,
    RecordRef,
    RecordReference,
    RecordView,
    Reply,
    RequestChanged,
    RequestCounts,
    Requeued,
    RestoreCopyIn,
    RestoreStaged,
    RetryRequest,
    RoleIO,
    RuleAnswer,
    RuleAnswered,
    SendBack,
    SentCounts,
    SentText,
    SetupPersonIn,
    SideHolidayIn,
    SideHolidays,
    SideHolidayView,
    SidePeople,
    SidePerson,
    SidePersonOption,
    SnoozeDayView,
    SnoozeDone,
    SortingCostView,
    SourceLimit,
    SourceLimitPerson,
    SourceView,
    SourceWiden,
    SpendStatus,
    StageHistoryEntry,
    StageMove,
    StageMoved,
    StageRequestView,
    StageView,
    Status,
    StillWaitingView,
    StopCauseView,
    StoppedRoundView,
    SyncView,
    TakenBack,
    TaskKindView,
    TaskStart,
    TaskStarted,
    TeamMemberIn,
    TeamView,
    TextChoices,
    TextEdit,
    TextFieldView,
    TextRegion,
    TextReview,
    TextVersionView,
    TierAvailabilityView,
    TodayLineView,
    TodoView,
    UndoChoice,
    UndoReport,
    Unfollow,
    Unmark,
    ValueListView,
    WorkingCopyFormatView,
    WorkingCopyOut,
    WorkingCopyView,
)
from api.scoped import read_scoped
from engine import (
    act_sides,
    answer_groups,
    answer_hold,
    change_rows,
    deferral,
    endings,
    held_ask,
    learned,
    new_terms,
    open_items,
    own_edits,
    person_facts,
    provenance,
    repeats,
    restore_in_app,
    review_batches,
    rule_contradiction,
    week_ahead,
)
from engine import actions as person_actions
from engine import backup as backup_module
from engine import organizations as org_names
from engine.ai.smoke import ai_state
from engine.answer_state import answer_states
from engine.applier import move_stage, pick_owner, release
from engine.assistant_status import assistant_state
from engine.backup import run_backup, state
from engine.config import Config, ConfigError
from engine.config.current import load_config_now
from engine.contacts import all_values, reach_lists, values_of
from engine.corrections import answered_assistant
from engine.dispatcher import (
    dismiss,
    grant_first_go,
    is_waiting_for_network,
    maybe_charged_on,
    reopened_nothing_to_do,
    retry,
    send_back,
    signal,
    spent_on,
    undismiss,
    undo_changeset,
    waits_on_first_go,
)
from engine.drop_notes import note_the_drops
from engine.files import description_of
from engine.followups import (
    COPY_AGAIN,
    UNTOLD_STANCES,
    CopyClaim,
    CopyVoided,
    Held,
    actions_to_send,
    copy_basis,
    follow_up,
    hold_message,
    hold_question,
    mark_followed_up,
    mark_sent,
    put_on_hold,
    restore_hold,
    restore_holds,
    section_of,
    sections_by_side,
    take_off_hold,
    they_finished,
    undo_follow_up,
    unmark_followed_up,
    unmark_sent,
    waiting_on,
)
from engine.intake import IntakeError, hand_in, note_as_input, source_text
from engine.language_words import language_words
from engine.made import made_by
from engine.names import People, render_owner
from engine.next_steps import add_project as add_held_project
from engine.next_steps import unfile_missing
from engine.ops import StageMoveOp
from engine.origin import origins
from engine.owners import suggest_owner
from engine.plugin_api import CORE_LINE_ACTIONS
from engine.plugin_host import check_about
from engine.promises import ENDING_NAMES
from engine.prompts import render
from engine.records import Scope, referrers
from engine.route_words import said
from engine.scope import stance_of
from engine.stages import approve_stage_request, card_details, record_status, stage_history
from engine.storage import Store, StoreError, WriteContext
from engine.storage.store import id_number
from engine.texts import text_presence
from engine.usage import spend
from engine.views import views_of_agenda_item, views_of_line
from engine.worker import Events, Worker
from engine.workspace import Workspace

log = logging.getLogger(__name__)
_PM = WriteContext(actor="pm", trust="trusted", op="ui")


def backup_status(b: Any) -> BackupStatus:
    """The backup's one state, as every screen gets it (the folder by its name, never its full path)."""
    return BackupStatus(
        configured=b.configured,
        last_success=b.last_success,
        age_hours=b.age_hours,
        needs_attention=b.needs_attention,
        last_error=b.last_error,
        encrypted=b.encrypted,
        folder=b.folder or "",
        newest_hours=b.newest_hours,
        newest_at=b.newest_at,
        problem=b.problem,
        key_pending=b.key_pending,
        place_asked=b.place_asked,
    )


def content_disposition(kind: str, name: str) -> str:
    """A Content-Disposition value: an ASCII-only fallback name plus the full name in UTF-8 (RFC 6266)."""
    ascii_name = "".join(c for c in name if c.isascii() and (c.isalnum() or c in " ._-")).strip() or "file"
    return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"


def _field_type(annotation: Any) -> tuple[str, list[str]]:
    """What kind of value a field's annotation holds, and a choice's options."""
    import datetime as dt
    import types
    from typing import Annotated, Literal, Union, get_args, get_origin

    origin = get_origin(annotation)
    if origin is Annotated:
        return _field_type(get_args(annotation)[0])
    if origin is Union or isinstance(annotation, types.UnionType):
        inner = [a for a in get_args(annotation) if a is not type(None)]
        return _field_type(inner[0]) if len(inner) == 1 else ("other", [])
    if origin is Literal:
        return "choice", [str(v) for v in get_args(annotation)]
    if origin in (list, tuple, set):
        return "list", []
    if annotation is bool:
        return "yes_no", []
    if annotation in (int, float):
        return "number", []
    if annotation in (dt.date, dt.datetime):
        return "date", []
    if annotation is str:
        return "text", []
    return "other", []


def build_router(ws: Workspace, cfg: Config, store: Store, events: Events, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))

    @r.get("/plugins")
    def plugin_status() -> list[PluginStatusView]:
        return [
            PluginStatusView(
                name=s.name, state=s.state, version=s.version, reason=s.reason, tools=s.tools, notes=s.notes
            )
            for s in store.plugins.status.values()
        ]

    def changed() -> None:
        events.changed()

    def current() -> Config:
        """The settings as the files hold them now: a sign-in or the person's own change adds sources after the app
        started, and what a screen shows about them must include those."""
        try:
            return load_config_now(ws.config_dir, env=os.environ)
        except ConfigError:
            return cfg

    def need(kind: str, record_id: str) -> None:
        if store.read().get(kind, record_id) is None:
            raise HTTPException(status_code=404, detail=said("routes.no_such_record", kind=kind, record_id=record_id))

    def guard(fn: Any) -> Any:
        try:
            return fn()
        except (StoreError, IntakeError, ValueError, KeyError) as err:
            raise HTTPException(status_code=409, detail=str(err)) from None

    def hand_note(item: tuple[str, str], text: str | None, route: str, author: str | None = None) -> str | None:
        """Hand the note typed with a change to the assistant once the change is saved: the person's own words, or,
        on a button that relays someone else, content reported about `author`."""
        request = guard(lambda: note_as_input(ws, store, cfg, item=item, text=text or "", route=route, author=author))
        if request is not None:
            worker.poke()
        return request

    def file_view(record: Any) -> FileView:
        kinds = store.plugins.file_kinds()
        kind = kinds.get(record.data["file_kind"])
        label = (kind.label if kind else "") or record.data["file_kind"].rsplit("/", 1)[-1].replace(
            "-", " "
        ).capitalize()
        return FileView(
            id=record.id,
            version=record.version,
            kind_label=label,
            **{
                k: record.data.get(k)
                for k in (
                    "name",
                    "media_type",
                    "size",
                    "file_kind",
                    "project",
                    "meta",
                    "origin",
                    "replaces",
                    "from_person",
                    "added_at",
                )
            },
            data_level=record.data.get("sensitivity", "internal"),
            description=description_of(store, record),
        )

    def _last_refused(request_id: str) -> bool:
        runs = store.read().find("run", {"request": request_id})
        return bool(runs) and runs[-1].data["outcome"] == "refused"

    def _summary_of(changeset_id: str | None) -> str | None:
        found = store.read().get("changeset", changeset_id) if changeset_id else None
        return found.data.get("summary") if found is not None else None

    def _applied_views(ids: list[str]) -> list[AppliedEntryView]:
        """The entries a run said it applied that still exist, in plain words."""
        found = []
        for kind, stored in learned.applied_entries(store.read(), ids):
            scope = stored.data.get("applies_to")
            found.append(
                AppliedEntryView(
                    id=stored.id,
                    kind=kind,
                    version=stored.version,
                    text=stored.data.get("text", ""),
                    status=stored.data.get("status", "active"),
                    applies_to=Scope.model_validate(scope) if scope else None,
                )
            )
        return found

    def _independence(cs: Any, known: Any = ()) -> str | None:
        """How independent the change's run was, from the run among `known` (the runs already read) when it is there."""
        if not cs.data.get("run"):
            return None
        run = next((r for r in known if r.id == cs.data["run"]), None) or store.read().get("run", cs.data["run"])
        return run.data.get("independence") if run is not None else None

    #: Kinds whose pages are shown but never edited through the generic form: what came in (a saved message) stays as it
    #: was read.
    read_only = {"source"}

    def shown_kinds() -> set[str]:
        """Kinds a screen may show any record of: those written to the synced folder, projects and organizations,
        running plugins' own, the kinds of their panels, and the read-only ones."""
        kinds = {
            k
            for k, m in store.plugins.records.items()
            if getattr(m, "layout", None) or k in ("project", "organization")
        }
        kinds |= read_only & set(store.plugins.records)
        for plugin, registrar in store.plugins.registrars.items():
            if store.plugins.active(plugin):
                kinds |= set(registrar.records) | {p.kind for p in registrar.panels.values()}
        return kinds

    @r.get("/kinds/{kind:path}")
    def kind_view(kind: str) -> KindView:
        from engine.records import list_fields, ref_fields
        from engine.settings import CHOICE_LISTS
        from engine.texts import long_text_fields

        if kind not in shown_kinds():
            raise HTTPException(status_code=404, detail=said("routes.not_found"))
        model = store.plugins.records[kind]
        fixed = set(getattr(model, "fixed_fields", ())) & {"agenda", "captured_at"}
        texts, refs = long_text_fields(model), dict(ref_fields(model))
        bound = {field: name for field, name, _ in list_fields(model)}
        offered = {r.data["name"]: r.data["values"] for r in store.read().list("value_list")}
        fields = []
        for name, info in model.model_fields.items():
            if name == "ext":
                continue
            value_type, options = _field_type(info.annotation)
            extra = info.json_schema_extra if isinstance(info.json_schema_extra, dict) else {}
            if value_type == "number" and isinstance(extra.get("choices"), (list, tuple)):
                # A number with a known set of values is a list to pick from.
                options = [str(v) for v in extra["choices"]]
            elif value_type == "text" and isinstance(extra.get("choices"), str) and extra["choices"] in CHOICE_LISTS:
                # A text with a named list of values (the holiday calendars) is a list to pick from.
                value_type, options = "choice", [str(v) for v in CHOICE_LISTS[extra["choices"]]()]
            if value_type == "text" and extra.get("day_or_time") is True:
                # A day, with a time when the source gave one: picked, never typed.
                value_type = "day_or_time"
            if name in texts:
                value_type = "long_text"
            elif name in refs:
                value_type = "reference"
            elif name in bound:
                value_type, options = "choice", list(offered.get(bound[name], []))
            fields.append(
                FieldView(
                    name=name,
                    description=info.description or "",
                    long_text=texts.get(name),
                    refers_to=refs.get(name),
                    type=value_type,
                    options=options,
                    value_list=bound.get(name),
                    required=info.is_required(),
                    editable=kind not in read_only
                    and name not in ("id", "stage")
                    and name not in texts
                    and name not in fixed,
                )
            )
        return KindView(kind=kind, fields=fields)

    @r.get("/record")
    def generic_record(kind: str, id: str) -> GenericRecordView:
        from engine.texts import long_text_fields

        if kind not in shown_kinds():
            raise HTTPException(status_code=404, detail=said("routes.not_found"))
        need(kind, id)
        record = store.read().get(kind, id)
        texts = long_text_fields(store.plugins.records[kind])
        written = store.read().ledger(kind=kind, record_id=id)
        return GenericRecordView(
            kind=kind,
            changed_at=datetime.fromisoformat(written[-1]["at"]) if written else None,
            id=record.id,
            version=record.version,
            fields={k: v for k, v in record.data.items() if k not in texts and k != "ext"},
            long_text=list(texts),
            origin=origins(store.read(), kind, [id]).get(id) if kind in ("action", "question") else None,
        )

    @r.get("/lists")
    def value_lists() -> list[ValueListView]:
        """Every value list, with the fields that use it."""
        from engine.lists import is_status_list
        from engine.records import list_fields

        users: dict[str, list[str]] = {}
        for kind, model in store.plugins.records.items():
            for field, name, _ in list_fields(model):
                users.setdefault(name, []).append(f"{kind}.{field}")
        return [
            ValueListView(
                id=r.id,
                name=r.data["name"],
                label=r.data["label"],
                values=r.data["values"],
                retired=r.data["retired"],
                used_by=users.get(r.data["name"], []),
                status=is_status_list(store.read(), r.data["name"]),
                tones=r.data.get("tones") or {},
                meanings=r.data.get("meanings") or {},
            )
            for r in sorted(store.read().list("value_list"), key=lambda r: r.data["label"].casefold())
        ]

    def list_op(op: dict[str, Any], summary: str) -> Applied:
        from engine.applier import apply_as_person

        cs_id = guard(lambda: apply_as_person(store, cfg, [op], summary))
        changed()
        return Applied(changeset=cs_id)

    @r.post("/lists/{name:path}/add")
    def list_add(name: str, body: ListValueIn) -> Applied:
        """Add a value to a list (or offer a retired one again), with Undo."""
        op = {"op": "list.add", "list": name, "value": body.value}
        op |= {k: v for k, v in (("tone", body.tone), ("meaning", body.meaning)) if v}
        return list_op(op, "Added to a list")

    @r.get("/list-suggestion")
    def list_suggestion(list: str, value: str) -> ListSuggestionView:
        """The tone, and for a status list the meaning, offered for a value being added; the person can change both."""
        from engine.lists import is_status_list, suggest

        offered = suggest(value)
        status = is_status_list(store.read(), list)
        return ListSuggestionView(tone=offered["tone"], meaning=offered["meaning"] if status else None)

    @r.post("/lists/{name:path}/rename")
    def list_rename(name: str, body: ListRenameIn) -> Applied:
        """Rename a value on a list and on every record that holds it, with Undo."""
        return list_op({"op": "list.rename", "list": name, "value": body.value, "to": body.to}, "Renamed on a list")

    @r.post("/lists/{name:path}/retire")
    def list_retire(name: str, body: ListValueIn) -> Applied:
        """Stop offering a value; records that hold it keep it. Undo offers it again."""
        return list_op({"op": "list.retire", "list": name, "value": body.value}, "Retired from a list")

    @r.post("/records/edit")
    def record_edit(body: RecordEdit) -> Applied:
        """The person's own change to fields of a shown record, with Undo."""
        from engine.applier import apply_as_person

        if body.kind not in shown_kinds():
            raise HTTPException(status_code=404, detail=said("routes.not_found"))
        if body.kind in read_only:
            raise HTTPException(status_code=409, detail=said("routes.cant_edit_here"))
        op = {
            "op": "record.edit",
            "record": {"kind": body.kind, "id": body.id},
            "fields": body.fields,
            "read_version": body.read_version,
        }
        before = store.read().get(body.kind, body.id)
        cs_id = guard(lambda: apply_as_person(store, cfg, [op], "Changed on screen"))
        saved = store.read().get("changeset", cs_id).data["ops"][0]["status"] == "applied"
        if saved and body.kind == "action" and "notes" in body.fields and before is not None:
            added = _added_text(before.data.get("notes"), body.fields["notes"])
            hand_note(("action", body.id), added, "notes_edited")
        changed()
        return Applied(changeset=cs_id)

    @r.get("/sync")
    def sync_status() -> SyncView:
        from engine import outside
        from engine.handover import conflict_copies
        from engine.sync import folder_problem

        folder = cfg.storage.sync.folder.strip()
        result = worker.sync_result
        problem = worker.sync_problem or (folder_problem(ws, cfg) if folder else None)
        edits, copies = [], []
        if folder and problem is None:
            from pathlib import Path

            edits = [
                OutsideEditView(
                    path=path, proposal=note.get("changeset"), version=note.get("version"), problem=note.get("problem")
                )
                for path, note in sorted(outside.pending(cfg).items())
            ]
            copies = conflict_copies(Path(folder).expanduser().resolve())
        return SyncView(
            folder=folder,
            problem=problem,
            stopped=worker.sync_lost,
            changed_outside=list(result.changed_outside) if result else [],
            removed_outside=list(result.removed_outside) if result else [],
            rebuilt=list(result.rebuilt) if result else [],
            outside_edits=edits,
            conflict_copies=copies,
            shared=cfg.storage.sync.shared,
            handover=(worker.handover_state() or (None,))[0],  # type: ignore[arg-type]
        )

    def handover_view() -> HandoverView:
        """Why the folder isn't being used and what the person can choose; the sides come from comparing the two
        histories, which only reads."""
        from engine import handover
        from engine.today import zone

        here = zone(cfg)
        state = worker.handover_state()
        folder_set = bool(cfg.storage.sync.folder.strip())
        checked = worker.sync_checked_at.astimezone(here) if worker.sync_checked_at else None
        if state is None:
            return HandoverView(state="clear", folder_set=folder_set, last_checked=checked)
        found = handover.situation(ws, cfg) if state[0] != "taken" else None

        def side(entry: Any) -> HandoverSideView | None:
            if entry is None:
                return None
            latest = datetime.fromisoformat(entry.latest).astimezone(here) if entry.latest else None
            return HandoverSideView(computer=entry.computer, changes=entry.changes, latest=latest)

        view = HandoverView(
            state=state[0],  # type: ignore[arg-type]
            computer=state[1],
            chosen=handover.chosen(ws),
            folder_set=folder_set,
            last_checked=checked,
        )
        if found is not None and found.kind == "diverged":
            view.here, view.folder = side(found.here), side(found.folder)
        elif found is not None and found.kind == "elsewhere":
            view.computer = found.computer
            view.last_seen = datetime.fromisoformat(found.last_seen).astimezone(here) if found.last_seen else None
            view.minutes_left = found.minutes_left
        return view

    @r.get("/sync/handover")
    def sync_handover() -> HandoverView:
        return handover_view()

    @r.post("/sync/check")
    def sync_check_now() -> HandoverView:
        """Look over the synced folder now instead of at the next pass: write what changed and say what was found."""
        if cfg.storage.sync.folder.strip() and not worker.sync_held and not worker.sync_lost:
            # A folder that can't be written is set as the page's problem line by the pass. The pass is the worker's:
            # it waits for the background pass that may be writing, so the press answers at once and the page updates
            # when the pass ends.
            worker.do_apart("checking the synced folder", worker.sync_if_changed)
            changed()
        return handover_view()

    @r.post("/sync/handover")
    def sync_handover_choose(body: HandoverChoice) -> HandoverView:
        """Note which copy to keep. It is carried out at the next start, before the database is opened, through the
        same checks the command line has; nothing about the workspace changes until then."""
        from engine import handover

        if not worker.sync_held:
            raise HTTPException(status_code=409, detail=said("routes.no_copy_choice"))
        try:
            handover.choose(ws, cfg, body.which)
        except handover.Refused as err:
            raise HTTPException(status_code=409, detail=str(err)) from None
        changed()
        return handover_view()

    @r.delete("/sync/handover")
    def sync_handover_unchoose() -> HandoverView:
        """Take the choice back before the restart carries it out."""
        from engine import handover

        handover.clear_choice(ws)
        changed()
        return handover_view()

    @r.get("/today/agenda")
    def today_agenda() -> list[AgendaItemView]:
        """Events from watched calendars, then the app's own calendar entries, on today and the next configured days,
        in the person's time zone. Last come the deliveries with no date yet, which are on no day (`days` is empty)."""
        from engine import sides, today

        view = store.read()
        return [
            AgendaItemView(
                **vars(a),
                side=sides.side_of_agenda_item(view, cfg, a),
                views=views_of_agenda_item(view, a),
            )
            for a in today.agenda(store, cfg, worker.now(), undated=True)
        ]

    @r.get("/today/agenda-span")
    def today_agenda_span() -> AgendaSpanView:
        """The first and last day the agenda covers, so an empty agenda can say which days it looked at."""
        from engine import today

        first, last = today.agenda_span(cfg, worker.now())
        return AgendaSpanView(first=first, last=last)

    @r.post("/events/{event_id}/todo")
    def entry_todo(event_id: str) -> EntryTodoMade:
        """Make the to-do a plain calendar entry is offered as (its title starts with a task verb), as the person's own
        change: owned by them, due on the entry's day and moving with it. Undo takes the changeset."""
        from engine import entry_todo as make_todo

        need("event", event_id)
        action, changeset = guard(lambda: make_todo.make(store, cfg, event_id))
        changed()
        return EntryTodoMade(action=action, changeset=changeset)

    @r.get("/today/todo")
    def today_todo() -> list[TodoView]:
        """The person's own open actions: overdue, due today, then the rest."""
        with store.read_scope():
            return _today_todo()

    def _today_todo() -> list[TodoView]:
        from engine import today

        found = today.todo(store, cfg, worker.now())
        origin = origins(store.read(), "action", [t.action for t in found])
        return [
            TodoView(
                **{k: v for k, v in vars(t).items() if k != "blocker"},
                blocker=BlockerView(**asdict(t.blocker)) if t.blocker is not None else None,
                origin=origin[t.action],
            )
            for t in found
        ]

    @r.get("/today/arrived")
    def today_arrived() -> InboxView:
        """Messages from watched mailboxes received within the configured hours, newest first."""
        from engine import today

        inbox = today.arrived(store, cfg, worker.now())
        return InboxView(
            items=[_arrived_view(store, cfg, a) for a in inbox.items],
            left_out=inbox.left_out,
            set_aside=inbox.set_aside,
        )

    @r.post("/today/arrived/check")
    def today_arrived_check() -> InboxCheckView:
        """Read every source that is on, now, and return Came in as it stands. A source that can't be read never
        stops the others; its problem shows on the source as after any read."""
        from engine import acquisition, today, watch
        from engine.acquisition import LastCheck, Problem

        counts = {"read": 0, "failed": 0, "offline": 0, "throttled": 0, "busy": 0}
        new = changed = removed = older = 0
        problems: list[Problem] = []
        live = current()

        def held(kind: str, source_id: str, name: str, why: str | None = None) -> Problem:
            """A source this check couldn't read, with when it is tried again and when it was last read."""
            last, good = watch.last_run(store, source_id), watch.last_read(store, source_id)
            retry = last.data.get("retry_at") if last is not None and kind == "throttled" else None
            return Problem(
                kind,
                name,
                why,
                until=str(retry) if retry else None,
                last_read=str(good.data["started_at"]) if good is not None else None,
            )

        for source in [s for s in live.watch.sources if s.enabled]:
            name = source.label or source.id
            try:
                result = watch.refresh(ws, store, live, source.id)
            except Exception:  # one source's failure must not stop the rest
                log.exception("reading a source failed")
                counts["failed"] += 1
                problems.append(held("failed", source.id, name))
                continue
            if result.outcome == "busy":
                counts["busy"] += 1
                continue
            if result.outcome in ("failed", "offline", "throttled"):
                counts[result.outcome] += 1
                why = watch.problem_text(store, source.id) if result.outcome == "failed" else None
                problems.append(held(result.outcome, source.id, name, why))
            else:
                counts["read"] += 1
            new += len(result.new)
            changed += len(result.changed)
            removed += len(result.removed)
            older += len(result.taken_in)
        events.changed()
        if new or changed or removed or older:
            worker.poke()
        now = worker.now()
        acquisition.keep_last_check(
            store,
            LastCheck(
                at=now.isoformat(),
                new=new,
                changed=changed,
                removed=removed,
                older_found=older,
                read=counts["read"],
                failed=counts["failed"],
                offline=counts["offline"],
                throttled=counts["throttled"],
                busy=counts["busy"],
                problems=problems,
            ),
        )
        inbox = today.arrived(store, cfg, now)
        return InboxCheckView(
            items=[_arrived_view(store, cfg, a) for a in inbox.items],
            left_out=inbox.left_out,
            set_aside=inbox.set_aside,
            new_items=new,
            changed_items=changed,
            removed_items=removed,
            older_found=older,
            checked_at=now,
            sources_read=counts["read"],
            sources_failed=counts["failed"],
            sources_offline=counts["offline"],
            sources_throttled=counts["throttled"],
            sources_busy=counts["busy"],
            problems=[CheckProblem(**vars(p)) for p in problems],
        )

    @r.get("/handled/batches")
    def handled_batches(side: str | None = None) -> list[QueueLineView]:
        """The batches of the assistant's work that need no decision, which are Handled's and not lines of Today, in the
        same shape as a line of Today so the batch review sheet opens them as it does there. With `side`, as for
        `/today/queue`. Reads only."""
        from engine import sides as sides_module
        from engine.today_queue import UNASSIGNED_SIDE

        with store.read_scope():
            if side is not None and side != UNASSIGNED_SIDE and side not in sides_module.side_ids(store.read(), cfg):
                raise HTTPException(status_code=422, detail=said("routes.not_a_side_of_workspace"))
            return _today_queue(side, routine=True)

    @r.get("/today/queue")
    def today_queue(side: str | None = None) -> list[QueueLineView]:
        """What needs the person, ranked: decide, then risk, review, and send and follow up (design 7.7). With `side`
        (a side's id, or `unassigned`), a row's reason, time and rank come only from that side's work."""
        from engine import sides as sides_module
        from engine.today_queue import UNASSIGNED_SIDE

        with store.read_scope():
            if side is not None and side != UNASSIGNED_SIDE and side not in sides_module.side_ids(store.read(), cfg):
                raise HTTPException(status_code=422, detail=said("routes.not_a_side_of_workspace"))
            return _today_queue(side)

    def _today_queue(side: str | None = None, routine: bool = False) -> list[QueueLineView]:
        from engine import areas, line_maker, sides
        from engine.today import zone
        from engine.today_queue import queue, routine_queue

        people = People(store, cfg)
        view = store.read()
        projects = sides.project_names(view, cfg)
        parents = {p.id: projects.get(p.data.get("parent") or "") for p in view.list("project")}
        here = zone(cfg)

        def shown(line: Any) -> QueueLineView:
            data = {k: v for k, v in vars(line).items() if k not in ("title", "since", "items", "parts", "side")}
            if line.until:
                # A time of the person's own clock, so the screen shows it as they would say it.
                data["until"] = datetime.fromisoformat(line.until).astimezone(here)
            if line.kind == "away" and line.since:
                data["since"] = datetime.fromisoformat(line.since).astimezone(here)
            if line.waiting_since:
                data["waiting_since"] = datetime.fromisoformat(line.waiting_since).astimezone(here)
            about = view.get("action", line.actions[0]) if len(line.actions) == 1 else None
            side = sides.side_of_line(view, cfg, line)
            data["sides"] = sides.sides_of_line(view, cfg, line) or line.sides
            # A line on a side that names no project (the overdue line of one side) still names the side, so it is drawn
            # in its grey line like every other line with a side.
            side_name = sides.side_name_of(view, cfg, line.project)
            if side_name is None and not line.project:
                side_name = sides.side_name_of(view, cfg, side)
            return QueueLineView(
                **data,
                told_names=endings.told_names(view, cfg, people, about) if about is not None else [],
                items=[shown(item) for item in line.items],
                parts=[shown(part) for part in line.parts],
                title=_title_view(line.title, people),
                person_name=people.name(line.person) if line.person else None,
                project_name=projects.get(line.project or ""),
                parent_name=parents.get(line.project or ""),
                side_name=side_name,
                notes=(about.data.get("notes") or None) if about is not None else None,
                side=side,
                views=views_of_line(view, line),
                area=(area := areas.area_of_line(view, line)),
                area_name=(view.get("project", area).data["name"] if area else None),
                made_by=line_maker.of_line(view, line, here),
            )

        if routine:
            return [shown(line) for line in routine_queue(ws, store, cfg, worker.now(), side)]
        return [
            shown(line)
            for line in queue(
                ws,
                store,
                cfg,
                worker.now(),
                handover=worker.handover_state(),
                stuck=worker.stuck_since_text(),
                side=side,
            )
        ]

    @r.get("/today/held")
    def today_held() -> HeldWork:
        """What waits for the person's working hours (design 6.35): how many lines, and when the first arrives."""
        from engine import sides as side_rules
        from engine.today import zone
        from engine.today_queue import held_by_side

        with store.read_scope():
            groups = held_by_side(ws, store, cfg, worker.now())
            names = side_rules.side_names(store.read(), cfg)
        count = sum(n for _, n, _ in groups)
        until = min((first for _, _, first in groups), default=None)
        here = zone(cfg)
        return HeldWork(
            count=count,
            until=until.astimezone(here) if until else None,
            sides=[
                HeldSide(side=side, name=names.get(side) if side else None, count=n, until=first.astimezone(here))
                for side, n, first in groups
            ],
        )

    @r.get("/plugin-today")
    def plugin_today() -> list[TodayLineView]:
        """Lines running plugins add to Today."""
        lines = []
        for plugin, line in store.plugins.today():
            registrar = store.plugins.registrars[plugin]
            action_is = None
            if line.action in CORE_LINE_ACTIONS:
                action_is = "core"
            elif line.action is not None:
                action_is = "action" if line.action in registrar.actions else "task"
            lines.append(
                TodayLineView(
                    plugin=plugin,
                    id=line.id,
                    text=line.text,
                    about=RecordReference(kind=line.about[0], id=line.about[1]) if line.about else None,
                    action=line.action,
                    action_is=action_is,
                    why=line.why,
                    until=line.until,
                    group=line.group,
                )
            )
        return lines

    @r.get("/panels")
    def panels(project: str | None = None) -> list[PanelView]:
        """The screens running plugins add; with a project, only those its add-on lists on that project."""
        found = []
        for plugin, registrar in sorted(store.plugins.registrars.items()):
            if store.plugins.active(plugin):
                found += [
                    PanelView(
                        name=p.name,
                        title=p.title,
                        tab=p.tab,
                        kind=p.kind,
                        view=p.view,
                        columns=list(p.columns),
                        column_labels=dict(p.computed_labels),
                        primary_action=p.primary_action,
                        row_actions=list(p.row_actions),
                        new_action=p.new_action,
                    )
                    for p in registrar.panels.values()
                    if project is None or store.plugins.panel_shown_for(p, project)
                ]
        return found

    @r.get("/panels/{name:path}/document")
    def panel_document(name: str, project: str | None = None) -> DocumentView:
        """A document panel's blocks for the project in view, or the workspace."""
        found = guard(lambda: store.plugins.panel_document(name, project))
        return DocumentView(blocks=None if found is None else [DocumentBlock(**b) for b in found])

    @r.get("/panels/{name:path}/rows")
    def panel_rows(name: str, project: str | None = None) -> list[PanelRow]:
        rows = guard(lambda: store.plugins.panel_rows(name, project))
        return [PanelRow(**row) for row in rows]

    @r.get("/jobs")
    def jobs() -> list[JobView]:
        """Plugins' scheduled work: whether it runs, how often, and how its last run went."""
        found = []
        for plugin, registrar in sorted(store.plugins.registrars.items()):
            if not store.plugins.active(plugin):
                continue
            for name in sorted(registrar.jobs):
                enabled, every = store.plugins.job_settings(name)
                last = store.plugins.last_job_run(name)
                found.append(
                    JobView(
                        name=name,
                        plugin=plugin,
                        enabled=enabled,
                        every_minutes=every,
                        last_run_at=str(last.data["started_at"]) if last else None,
                        last_outcome=last.data["outcome"] if last else None,
                        last_error=last.data.get("error") if last else None,
                    )
                )
        return found

    @r.get("/task-kinds")
    def task_kinds(kind: str | None = None, id: str | None = None) -> list[TaskKindView]:
        """Plugin AI work the person can start on a record of `kind` (or on the workspace with no kind); with `id`,
        only the work offered on that record."""
        record = store.read().get(kind, id) if kind and id else None
        if kind and id and record is None:
            raise HTTPException(status_code=404, detail=said("routes.no_such_record", kind=kind, record_id=id))
        found = [
            k
            for name, k in store.plugins.tasks.items()
            if "/" in name
            and store.plugins.active(name.split("/", 1)[0])
            and ((kind in k.on_kinds) if kind else not k.on_kinds)
            and (record is None or k.startable_on(record, text_presence(store, store.read(), record)))
        ]
        return [
            TaskKindView(
                name=k.name,
                label=k.label or k.name.rsplit("/", 1)[-1].replace("-", " ").capitalize(),
                on=kind,
                needs_note=k.needs_note,
            )
            for k in sorted(found, key=lambda k: k.label or k.name)
        ]

    @r.post("/task-kinds/{name:path}/start")
    def task_start(name: str, body: TaskStart) -> TaskStarted:
        about = body.about.model_dump() if body.about else None

        def start() -> str:
            if "/" not in name:
                raise StoreError("start a plugin's kind of work here; hand things in for the core's")
            kind = store.plugins.task_kind(name)
            if kind.needs_note and not body.note.strip():
                raise StoreError("This work needs your note first: say what you want it to do.")
            with store.transaction() as tx:
                check_about(tx, kind, about, store, starting=True)
                return tx.create(
                    "request",
                    {
                        "task": name,
                        "note": body.note.strip() or None,
                        "about": about,
                        "origin": "pm",
                        "state": "queued",
                        "waiting": "With the assistant, starting now",
                        "created_at": store.clock(),
                    },
                    _PM,
                ).id

        request_id = guard(start)
        worker.poke()
        changed()
        return TaskStarted(request=request_id)

    def _version_view(v: Any) -> TextVersionView:
        return TextVersionView(
            id=v.id,
            number=v.data["number"],
            version=v.version,
            status=v.data["status"],
            source=v.data["source"],
            words=v.data["words"],
            base=v.data.get("base"),
            note=v.data.get("note"),
            unmapped=v.data.get("unmapped") or [],
            questions=v.data.get("questions") or [],
            created_at=str(v.data["created_at"]),
        )

    @r.get("/texts")
    def text_field(kind: str, id: str, field: str) -> TextFieldView:
        from engine import texts

        view = store.read()
        if view.get(kind, id) is None:
            raise HTTPException(status_code=404, detail=said("routes.no_such_record", kind=kind, record_id=id))
        every = texts.versions(view, kind, id, field)
        now = texts.current(view, kind, id, field)
        return TextFieldView(
            text=texts.read_text(store, now.data["sha256"]) if now else "",
            current=now.data["number"] if now else None,
            authorship=[
                AuthorSpan(**{k: s[k] for k in ("start", "end", "kind")}, words=s.get("words", 0))
                for s in (now.data["authorship"] if now else [])
            ],
            versions=[_version_view(v) for v in every],
        )

    @r.get("/text-versions/{version_id}/review")
    def text_review(version_id: str) -> TextReview:
        from engine import texts

        found = guard(lambda: texts.review(store, store.read(), version_id))
        b_text, b_units, _ = found["texts"]["base"]
        c_text, c_units, _ = found["texts"]["current"]
        p_text, p_units, _ = found["texts"]["pending"]

        def stretch(text: str, units: list, start: int, end: int) -> str:
            return "".join(text[u.start : u.end] for u in units[start:end]).strip()

        base, now = found["base"], found["current"]
        return TextReview(
            version=_version_view(found["pending"]),
            current=now.data["number"] if now else None,
            three_way=(base.id if base else None) != (now.id if now else None),
            regions=[
                TextRegion(
                    id=g.id,
                    side=g.side,
                    base=stretch(b_text, b_units, g.b1, g.b2),
                    current=stretch(c_text, c_units, g.c1, g.c2),
                    pending=stretch(p_text, p_units, g.p1, g.p2),
                )
                for g in found["regions"]
            ],
            pending_text=p_text,
        )

    @r.post("/text-versions/{version_id}/accept")
    def text_accept(version_id: str, body: TextChoices) -> Applied:
        from engine.applier import apply_as_person

        op = {"op": "text.accept", "version": version_id, "read_version": body.read_version, "choices": body.choices}
        cs_id = guard(lambda: apply_as_person(store, cfg, [op], "Accepted text changes"))
        changed()
        return Applied(changeset=cs_id)

    @r.post("/text-versions/{version_id}/discard")
    def text_discard(version_id: str, body: TextChoices) -> Applied:
        from engine.applier import apply_as_person

        op = {"op": "text.discard", "version": version_id, "read_version": body.read_version}
        cs_id = guard(lambda: apply_as_person(store, cfg, [op], "Set a text version aside"))
        changed()
        return Applied(changeset=cs_id)

    @r.post("/texts/edit")
    def text_edit(body: TextEdit) -> Applied:
        from engine.applier import apply_as_person

        op = {"op": "text.edit", "record": {"kind": body.kind, "id": body.id}, "field": body.field, "text": body.text}
        cs_id = guard(lambda: apply_as_person(store, cfg, [op], "Edited text"))
        changed()
        return Applied(changeset=cs_id)

    def _copy_view(c: Any) -> WorkingCopyView:
        from engine import working

        try:
            label = working._format(store, c.data["format"])[1].label
        except StoreError:
            label = c.data["format"]
        return WorkingCopyView(
            id=c.id,
            format=c.data["format"],
            label=label,
            field=c.data["field"],
            base=c.data.get("base"),
            status=c.data["status"],
            stale=working.stale(store, c),
            file=c.data["file"],
            proposal=c.data.get("proposal"),
            handed_at=str(c.data["handed_at"]),
            returned_at=str(c.data["returned_at"]) if c.data.get("returned_at") else None,
        )

    @r.get("/working-copies/formats")
    def working_copy_formats(kind: str, field: str) -> list[WorkingCopyFormatView]:
        from engine import working

        return [
            WorkingCopyFormatView(name=w.name, label=w.label, extension=w.extension)
            for w in working.formats_for(store, kind, field)
        ]

    @r.get("/working-copies")
    def working_copies(kind: str, id: str) -> list[WorkingCopyView]:
        found = [
            c for c in store.read().list("working_copy") if (c.data["owner_kind"], c.data["owner_id"]) == (kind, id)
        ]
        return [_copy_view(c) for c in sorted(found, key=lambda c: str(c.data["handed_at"]), reverse=True)]

    @r.post("/working-copies")
    def working_copy_out(body: WorkingCopyOut) -> WorkingCopyView:
        from engine import working

        copy = guard(lambda: working.hand_out(store, cfg, body.format, body.kind, body.id, body.field))
        changed()
        return _copy_view(copy)

    @r.post("/working-copies/{copy_id}/return")
    async def working_copy_return(copy_id: str, request: Request, name: str | None = None) -> TakenBack:
        """Bring a working copy back: the request body is the file's bytes."""
        from engine import working

        data = await request.body()
        result = guard(lambda: working.take_back(store, cfg, copy_id, data, name))
        changed()
        return TakenBack(**result)

    @r.post("/working-copies/{copy_id}/drop")
    def working_copy_drop(copy_id: str) -> Ok:
        from engine import working

        guard(lambda: working.drop(store, copy_id))
        changed()
        return Ok(ok=copy_id)

    @r.get("/plugin-actions")
    def plugin_actions(kind: str | None = None, id: str | None = None) -> list[PersonActionView]:
        found = person_actions.available(store, kind, id)
        return [PersonActionView(name=a.name, label=a.label, on=a.on) for a in found]

    @r.post("/plugin-actions/{name:path}/preview")
    def person_action_preview(name: str, body: ActionRun) -> ActionProposalView:
        target = body.target.model_dump() if body.target else None
        pending = guard(
            lambda: person_actions.preview(
                store, cfg, name, target, body.choices, previous=body.previous, kept=body.kept
            )
        )
        return ActionProposalView(
            token=pending.token,
            action=pending.action,
            summary=pending.summary,
            requests=[
                ActionRequestView(
                    id=r["id"],
                    task=r["task"],
                    label=store.plugins.task_kind(r["task"]).label or r["task"],
                    about=RecordReference(**r["about"]) if r["about"] and "kind" in r["about"] else None,
                    note=r["note"],
                    kept=r["kept"],
                    group=r["group"],
                    item=(r["about"] or {}).get("item"),
                )
                for r in pending.requests
            ],
            ops=[ProposedOp(**o) for o in guard(lambda: person_actions.labels(store, pending))],
            items=[
                ActionItem(
                    id=i["id"],
                    label=i["label"],
                    group=i["group"],
                    kept=i["kept"],
                    ops=[ProposedOp(**o) for o in guard(lambda i=i: person_actions.labels(store, pending, i["ops"]))],
                    refused=i.get("refused"),
                )
                for i in pending.items
            ],
            groups=[ActionGroup(**g) for g in pending.groups],
            problems=pending.problems,
            files=[
                ProposedFile(**{k: f[k] for k in ("name", "media_type", "size", "file_kind")}) for f in pending.files
            ],
            previews=[
                ActionPreviewItem(
                    name=p["name"],
                    media_type=p["media_type"],
                    caption=p["caption"],
                    alt=p.get("alt") or p["caption"],
                    data_base64=base64.b64encode(p["data"]).decode("ascii"),
                )
                for p in pending.previews
            ],
            choices=[
                ActionChoice(
                    id=c["id"],
                    label=c["label"],
                    value=c["value"],
                    options=[ChoiceOption(**o) for o in c["options"]],
                    help=c["help"],
                    group=c["group"],
                    text=c.get("text", False),
                    max_length=c.get("max_length", 200),
                )
                for c in pending.choice_list
            ],
            notes=pending.notes,
            expires_at=pending.expires_at,
        )

    @r.post("/plugin-actions/apply")
    def person_action_apply(body: ActionApply) -> ActionApplied:
        cs_id = guard(lambda: person_actions.apply(store, cfg, body.token, body.kept, body.kept_requests))
        ops = store.read().get("changeset", cs_id).data["ops"]
        changed()
        return ActionApplied(
            changeset=cs_id,
            **{status: sum(o["status"] == status for o in ops) for status in ("applied", "held", "refused")},
        )

    @r.get("/file-kinds")
    def file_kinds() -> list[FileKindView]:
        limits = cfg.storage.files
        return [
            FileKindView(
                name=k.name,
                label=k.label or k.name.rsplit("/", 1)[-1].replace("-", " ").capitalize(),
                accept=[t for t in k.accept if t in limits.accepted_types] if k.accept else list(limits.accepted_types),
                max_mb=min(limits.max_file_mb, k.max_mb or limits.max_file_mb),
                details_schema=k.details.model_json_schema(),
            )
            for k in store.plugins.file_kinds().values()
        ]

    @r.get("/files")
    def files(project: str | None = None, kind: str | None = None) -> list[FileView]:
        out = [f for f in store.read().list("file") if project is None or f.data.get("project") == project]
        out = [f for f in out if kind is None or f.data["file_kind"] == kind]
        return [file_view(f) for f in sorted(out, key=lambda f: f.data["added_at"], reverse=True)]

    @r.post("/files")
    async def add_file_route(
        request: Request,
        name: str,
        kind: str = "attachment",
        project: str | None = None,
        meta: str = "{}",
        replaces: str | None = None,
        from_person: str | None = None,
        data_level: Literal["open", "internal", "restricted"] | None = None,
    ) -> FileView:
        """Add a file: the request body is the file's bytes, its Content-Type the media type, details as JSON. Without
        a `data_level` the file takes its kind's level (internal unless the kind says otherwise). `from_person` names
        the person it came from, such as the page it was added from."""
        import json

        from engine.files import add_file

        cap = cfg.storage.files.max_file_mb * 1024 * 1024
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > cap:
            raise HTTPException(
                status_code=413, detail=said("routes.too_large", name=name, limit=cfg.storage.files.max_file_mb)
            )
        data = await request.body()
        try:
            details = json.loads(meta)
        except ValueError:
            raise HTTPException(status_code=422, detail=said("routes.details_not_json")) from None
        media_type = (request.headers.get("content-type") or "application/octet-stream").split(";")[0].strip()
        record = guard(
            lambda: add_file(
                store,
                cfg,
                data,
                name=name,
                media_type=media_type,
                file_kind=kind,
                project=project,
                meta=details,
                replaces=replaces,
                from_person=from_person,
                data_level=data_level,
            )
        )
        changed()
        return file_view(record)

    @r.get("/files/{file_id}/content")
    def file_content(file_id: str) -> Response:
        """A file's bytes. Images may show in the app; everything else downloads; nothing is rendered as a page."""
        from engine.files import read_bytes

        need("file", file_id)
        record, data = guard(lambda: read_bytes(store, file_id))
        media = record.data["media_type"]
        inline = media in ("image/png", "image/jpeg", "image/gif", "image/webp")
        disposition = content_disposition("inline" if inline else "attachment", record.data["name"])
        headers = {"Content-Disposition": disposition, "X-Content-Type-Options": "nosniff"}
        return Response(content=data, media_type=media if inline else "application/octet-stream", headers=headers)

    def file_changed(ops: list[dict[str, Any]], summary: str) -> FileChanged:
        from engine.applier import apply_as_person

        cs_id = guard(lambda: apply_as_person(store, cfg, ops, summary))
        changed()
        return FileChanged(changeset=cs_id)

    @r.post("/files/{file_id}/edit")
    def file_edit(file_id: str, body: FileEdit) -> FileChanged:
        """Rename a file or change its description, as the person's own change with Undo. The bytes are not touched."""
        from engine.files import edit_fields

        need("file", file_id)
        record = store.read().get("file", file_id)
        if record.version != body.read_version:
            return FileChanged(refused="changed")
        fields = guard(lambda: edit_fields(store, record, name=body.name, description=body.description))
        op = {
            "op": "record.edit",
            "record": {"kind": "file", "id": file_id},
            "fields": fields,
            "read_version": body.read_version,
        }
        return file_changed([op], "Renamed a file" if set(fields) == {"name"} else "Changed a file")

    @r.post("/files/{file_id}/remove")
    def file_remove(file_id: str, body: FileRemove) -> FileChanged:
        """Take a file out of the list, with Undo bringing it back. Its bytes stay where they are, so Undo has them;
        nothing here ever deletes stored bytes. Refused when another record still refers to the file."""
        need("file", file_id)
        record = store.read().get("file", file_id)
        if record.version != body.read_version:
            return FileChanged(refused="changed")
        if store.plugins._referrers(store.read())("file", file_id):
            return FileChanged(refused="referred_to")
        op = {"op": "record.delete", "record": {"kind": "file", "id": file_id}, "read_version": body.read_version}
        return file_changed([op], "Removed a file")

    @r.post("/files/{file_id}/forget")
    def file_forget(file_id: str, body: FileForget) -> FileChanged:
        """Remove a file and forget its stored copy: its name and details leave the history, its bytes are deleted from
        the workspace and the synced folder unless another file holds them, and nothing can bring it back. Refused,
        like Remove, when another record still refers to the file."""
        from engine.files import forget_file

        need("file", file_id)
        record = store.read().get("file", file_id)
        if record.version != body.read_version:
            return FileChanged(refused="changed")
        if store.plugins._referrers(store.read())("file", file_id):
            return FileChanged(refused="referred_to")
        cs_id = guard(
            lambda: forget_file(
                ws, store, cfg, file_id, read_version=body.read_version, summary="Removed a file and forgot its copy"
            )
        )
        changed()
        return FileChanged(changeset=cs_id)

    @r.get("/files/{file_id}/used-by")
    def file_used_by(file_id: str) -> FileUsedBy:
        """What refers to a file: newer versions of it, working copies made from it, and add-on records that name it."""
        from engine.records import kind_label
        from engine.stages import record_title

        need("file", file_id)
        view = store.read()
        found = []
        for kind, record_id in store.plugins._referrers(view)("file", file_id):
            record = view.get(kind, record_id)
            if record is not None:
                found.append(
                    FileUse(
                        kind=kind,
                        id=record_id,
                        kind_label=kind_label(store.plugins.records.get(kind), kind),
                        label=record_title(record),
                    )
                )
        return FileUsedBy(items=found)

    def staged(kind: str) -> None:
        # Only kinds that move through stages are served here; bookkeeping records have their own routes.
        if kind not in store.plugins.stages.types:
            raise HTTPException(status_code=404, detail=said("routes.not_found"))

    @r.get("/records/{record_id}")
    def record_view(record_id: str, kind: str) -> RecordView:
        staged(kind)
        need(kind, record_id)
        record = store.read().get(kind, record_id)
        return RecordView(
            kind=kind,
            id=record.id,
            version=record.version,
            data=record.data,
            stages=StageView(**record_status(store, record)),
            stage_history=[StageHistoryEntry(**row) for row in stage_history(store, kind, record.id)],
        )

    @r.get("/record-pages/{record_id}")
    def record_page(record_id: str, kind: str) -> RecordPageView:
        """Any record's page: core or a plugin's, by its kind."""
        from engine.record_page import page
        from engine.today import zone

        here = zone(cfg)
        found = page(
            store,
            kind,
            record_id,
            pm=cfg.workspace.user.person,
            owner_format=cfg.workspace.owner_format,
            today=worker.now().astimezone(here).date(),
            here=here,
            second_move_days=cfg.steward.second_move_days,
            cfg=cfg,
        )
        if found is None:
            raise HTTPException(
                status_code=404, detail=said("routes.no_such_record_there", kind=kind, record_id=record_id)
            )
        return RecordPageView(**found)

    @r.get("/records/{record_id}/stage-history")
    def record_stage_history(record_id: str, kind: str) -> list[StageHistoryEntry]:
        staged(kind)
        need(kind, record_id)
        return [StageHistoryEntry(**row) for row in stage_history(store, kind, record_id)]

    @r.get("/stages/ready")
    def ready_stages() -> list[StageView]:
        result = []
        for kind in store.plugins.stages.types:
            for record in store.read().list(kind):
                status = record_status(store, record)
                # Only an item already in a stage is suggested a move; starting one is the Stages view's job.
                if status["ready"] and status["current"] is not None:
                    result.append(StageView(**status))
        return result

    @r.get("/stages/records")
    def stage_records() -> list[StageView]:
        from engine import sides

        result = []
        people = People(store, cfg)
        projects = sides.project_names(store.read(), cfg)
        groups = sides.side_names(store.read(), cfg)
        for kind in store.plugins.stages.types:
            if "/" in kind and not store.plugins.active(kind.split("/")[0]):
                continue
            for record in store.read().list(kind):
                if kind == "project" and record.id in groups:
                    continue  # a side is a group, never a card on a board of projects
                card = card_details(record, people, projects, groups)
                result.append(StageView(**record_status(store, record), **card))
        return sorted(result, key=lambda view: (view.record.kind, view.title.casefold(), view.record.id))

    @r.post("/stages/move")
    def stage_move(body: StageMove) -> StageMoved:
        op = StageMoveOp(**body.model_dump())
        cs = guard(lambda: move_stage(store, op))
        record = store.read().get(body.record.kind, body.record.id)
        changed()
        from engine import sides

        projects = sides.project_names(store.read(), cfg)
        card = card_details(record, People(store, cfg), projects, sides.side_names(store.read(), cfg))
        return StageMoved(changeset=cs, stages=StageView(**record_status(store, record), **card))

    @r.get("/stages/requests")
    def stage_requests() -> list[StageRequestView]:
        return [
            StageRequestView(
                id=r.id,
                version=r.version,
                estimate_usd=r.data.get("estimate_usd"),
                **{key: r.data[key] for key in ("task", "state", "approval", "waiting", "stage_start")},
            )
            for r in store.read().marked("request", "stage_start")
            if r.data.get("stage_start")
        ]

    @r.post("/requests/{request_id}/go")
    def stage_request_go(request_id: str, body: ReadVersion) -> Ok:
        guard(lambda: approve_stage_request(store, request_id, body.read_version))
        worker.poke()
        changed()
        return Ok(ok="queued")

    @r.get("/runs/first-go")
    def first_go_sorting() -> FirstGoSorting:
        """What the first go's sorting run would add to the estimate of the runs waiting for it, so the person approves
        the whole spend. Nothing when no run waits for the go or no mail needs sorting."""
        from engine import watch

        if not any(waits_on_first_go(x.data) for x in store.read().list("request")):
            return FirstGoSorting(runs=0)
        runs, estimate, unpriced = watch.first_go_sorting(ws, store, cfg)
        return FirstGoSorting(runs=runs, estimate_usd=estimate, unpriced=unpriced)

    @r.get("/watch/sorting-cost")
    def sorting_cost_of_a_day() -> SortingCostView:
        """About what the assistant's sorting costs a typical day of mail, shown beside the switch that turns it on."""
        from engine import sorting_cost
        from engine.ai.router import Router

        live = current()
        found = sorting_cost.cost_of_a_day(ws, store, live, Router(live, store, env=os.environ))
        return SortingCostView(
            kind=found.kind,
            messages=found.messages,
            runs=found.runs,
            estimate_usd=found.estimate_usd,
            measured=found.measured,
        )

    @r.get("/knowledge/person-look-cost")
    def person_look_cost() -> PersonLookCostView:
        """About what the weekly look at who the person deals with costs a week, shown in the dialog of the line under
        People's title that sets how often it looks."""
        from engine import person_look
        from engine.ai.router import Router

        live = current()
        found = person_look.cost_of_a_week(ws, store, live, Router(live, store, env=os.environ), worker.now())
        return PersonLookCostView(
            kind=found.kind,  # type: ignore[arg-type]
            every_days=live.dispatch.knowledge.person_look_every_days,
            looks_a_week=round(found.looks_a_week, 2),
            per_look_usd=found.per_look_usd,
            per_week_usd=found.per_week_usd,
        )

    @r.post("/runs/first-go")
    def first_go() -> FirstGoStarted:
        """The person's first go: every run still waiting for it starts, and no run waits for it again. The mail handed
        in unsorted while it was pending is marked, and the worker sorts it under this go before any of it runs:
        nothing is asked of the assistant here, so the press answers at once."""
        from engine import setup, watch

        setup.give_first_go(ws)
        started = grant_first_go(store, watch.awaiting_sorting_ids(ws, store, cfg))
        worker.poke()
        changed()
        return FirstGoStarted(started=started)

    @r.get("/status")
    def status() -> Status:
        from engine.ai.account_state import account_states, availability, readiness_fields
        from engine.today import zone

        view = store.read()
        b = state(ws, cfg)
        by_state = view.unfinished_requests_by_state()
        counts = {s: by_state.get(s, 0) for s in ("queued", "running", "review", "needs_you")}
        ai, detail = ai_state(ws, cfg, store)
        spent = spend(store, cfg)
        # The fields the assistant's state reads of the same requests are asked for here too, so the rows are read once.
        queued = [
            {"state": "queued", "cause": cause, "dismissed": dismissed}
            for _, cause, dismissed, *_ in view.project(
                "request", ("cause", "dismissed", "set_aside", "approval", "created_at"), {"state": "queued"}
            )
        ]
        waiting = [x["cause"]["since"] for x in queued if is_waiting_for_network(x)]
        alive = assistant_state(
            store, cfg, loop_restarted_at=worker.loop_restarted_at, loop_stuck_since=worker.stuck_since()
        )
        states = account_states(ws, store, cfg, worker.now())
        return Status(
            has_stages=any(v.stages for v in store.plugins.stages.types.values()),
            ai=AiState(state=ai, detail=detail),
            assistant=AssistantStatus(
                last_run_at=alive.last_run_at,
                last_run_failed=alive.last_run_failed,
                runs_today=[AssistantAccountRuns(**vars(x)) for x in alive.runs_today],
                queued=alive.queued,
                oldest_queued_since=alive.oldest_queued_since,
                chains=[AssistantChain(**vars(x)) for x in alive.chains],
                paused=[AssistantPaused(**vars(x)) for x in alive.paused],
                readiness=[
                    AccountReadinessView(**readiness_fields(name, found.readiness, zone(cfg)))
                    for name, found in states.items()
                ],
                availability=[TierAvailabilityView(**vars(a)) for a in availability(cfg, states)],
                loop_restarted_at=alive.loop_restarted_at,
                loop_stuck_since=alive.loop_stuck_since,
                background=[BackgroundLoopView(**loop) for loop in worker.loop_states()],
                working_on=alive.working_on,
                working_count=alive.working_count,
                older_waiting=alive.older_waiting,
                older_held=alive.older_held,
                new_waiting=alive.new_waiting,
                reading=alive.reading,
            ),
            spend=SpendStatus(
                today_usd=spent.today_usd,
                month_usd=spent.month_usd,
                per_day_usd=spent.per_day_usd,
                per_month_usd=spent.per_month_usd,
                warn=spent.warn,
                warn_today=spent.warn_today,
                warn_month=spent.warn_month,
                maybe_today_usd=round(spent.maybe_today_usd, 4),
                maybe_month_usd=round(spent.maybe_month_usd, 4),
                equivalent_today_usd=round(spent.equivalent_today_usd, 4),
                equivalent_month_usd=round(spent.equivalent_month_usd, 4),
                day_state=spent.day_state,
                month_state=spent.month_state,
                day_resets_at=spent.day_resets_at,
                month_resets_at=spent.month_resets_at,
            ),
            backup=backup_status(b),
            requests=RequestCounts(**counts),
            network_wait=NetworkWait(count=len(waiting), since=min(waiting)) if waiting else None,
            version=events.version,
            # A restart already asked for starts by itself between requests: nothing is asked of the person meanwhile.
            restart_needed=None if worker.restart_requested else worker.restart_needed,
            can_restart=worker.can_restart,
            restart_for=[] if worker.restart_requested else list(worker.restart_for),
        )

    @r.get("/notes")
    def notes() -> list[NoteView]:
        """Every filed note, newest first, with the project it was filed under (if any)."""
        from engine import sides

        projects = sides.project_names(store.read(), cfg)
        filed: dict[str, str] = {}
        for entry in store.read().ledger(kind="note"):
            filed.setdefault(entry["record_id"], str(entry["at"]))
        rows = [
            NoteView(
                id=n.id,
                text=n.data["text"],
                project=n.data.get("project"),
                project_name=projects.get(n.data.get("project")),
                side_name=sides.side_name_of(store.read(), cfg, n.data.get("project")),
                created_at=filed.get(n.id),
                trust=n.data.get("trust", "trusted"),
            )
            for n in store.read().list("note")
        ]
        return sorted(rows, key=lambda n: (n.created_at or "", n.id), reverse=True)

    def _pointed_receipt(kept: dict | None, project: str | None) -> PointedView | None:
        from engine import pointed_parts

        found = pointed_parts.describe(store, cfg, {"pointed": kept, "project": project}) if kept else None
        return PointedView(**found) if found else None

    @r.post("/handin")
    def handin(body: HandIn) -> Handed:
        handed = guard(
            lambda: hand_in(
                ws,
                store,
                note=body.note,
                pasted=body.pasted,
                data_level=body.data_level,
                project=body.project,
                cfg=cfg,
            )
        )
        changed()
        worker.poke()
        return Handed(
            request=handed.request, source=handed.source, pointed=_pointed_receipt(handed.pointed, project=body.project)
        )

    @r.post("/handin/audio")
    async def handin_audio(
        request: Request,
        name: str,
        project: str | None = None,
        person: str | None = None,
        data_level: Literal["open", "internal", "restricted"] | None = None,
    ) -> Handed:
        """Hand in a voice note: the request body is the sound, its Content-Type the type. It is kept as the person's
        own upload and a request to turn it into text is queued; nothing is sent anywhere until it runs, and it waits
        for the person's go under the usual cost rules. Refused in plain words when the file isn't sound or is too
        large."""
        from engine import transcribe

        cap = cfg.steward.capture.max_audio_mb * 1024 * 1024
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > cap:
            raise HTTPException(
                status_code=413, detail=said("routes.too_large", name=name, limit=cfg.steward.capture.max_audio_mb)
            )
        data = await request.body()
        media_type = (request.headers.get("content-type") or "").split(";")[0].strip()
        handed = guard(
            lambda: transcribe.hand_in(
                store,
                cfg,
                data,
                name=name,
                media_type=media_type,
                project=project,
                data_level=data_level,
                from_person=person,
            )
        )
        changed()
        worker.poke()
        return Handed(request=handed, source=None)

    @r.post("/handin/image")
    async def handin_image(
        request: Request,
        name: str,
        note: str = "",
        project: str | None = None,
        person: str | None = None,
        data_level: Literal["open", "internal", "restricted"] | None = None,
    ) -> HandedImage:
        """Keep a picture and queue reading it through a listed account.

        Keep it with a plain reason when no account can read it.
        """
        from engine import read_image

        cap = cfg.storage.files.max_file_mb * 1024 * 1024
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > cap:
            raise HTTPException(
                status_code=413, detail=said("routes.too_large", name=name, limit=cfg.storage.files.max_file_mb)
            )
        data = await request.body()
        if len(data) > cap:
            raise HTTPException(
                status_code=413, detail=said("routes.too_large", name=name, limit=cfg.storage.files.max_file_mb)
            )
        media_type = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
        handed = guard(
            lambda: read_image.hand_in(
                ws,
                store,
                cfg,
                worker.router_factory(),
                data,
                name=name,
                media_type=media_type,
                note=note,
                project=project,
                data_level=data_level,
                from_person=person,
            )
        )
        changed()
        if handed.request:
            worker.poke()
        return HandedImage(
            status=handed.status,
            request=handed.request,
            file=handed.file,
            reason=handed.reason,
        )

    @r.post("/handin/file")
    async def handin_file(
        request: Request,
        name: str,
        note: str = "",
        project: str | None = None,
        person: str | None = None,
        data_level: Literal["open", "internal", "restricted"] | None = None,
    ) -> HandedFile:
        """Read a document as outside content, or keep it in the person's files if no reader can take it."""
        from engine import handed_file
        from engine.extract.core import ExtractError
        from engine.intake import hand_in

        limits = cfg.storage.files
        cap = limits.max_file_mb * 1024 * 1024
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > cap:
            raise HTTPException(status_code=413, detail=said("routes.too_large", name=name, limit=limits.max_file_mb))
        data = await request.body()
        if len(data) > cap:
            raise HTTPException(status_code=413, detail=said("routes.too_large", name=name, limit=limits.max_file_mb))
        media_type = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
        try:
            text = handed_file.read_text(ws, store, cfg, data, name, media_type)
        except ExtractError as err:
            record = guard(
                lambda: handed_file.keep_unread(
                    store,
                    cfg,
                    data,
                    name=name,
                    media_type=media_type,
                    project=project,
                    from_person=person,
                    data_level=data_level,
                )
            )
            note_request = None
            if note.strip():
                note_request = guard(
                    lambda: hand_in(
                        ws,
                        store,
                        note=note,
                        data_level=data_level,
                        project=project,
                        cfg=cfg,
                    )
                ).request
            changed()
            if note_request:
                worker.poke()
            return HandedFile(
                name=record.data["name"],
                status="kept",
                request=note_request,
                source=None,
                file=record.id,
                reason=err.reason,
            )
        pasted = f"Attached file: {name}\n{text}\nEnd of attached file: {name}"
        handed = guard(
            lambda: hand_in(
                ws,
                store,
                note=note,
                pasted=pasted,
                data_level=data_level,
                project=project,
                cfg=cfg,
            )
        )
        changed()
        worker.poke()
        return HandedFile(
            name=name,
            status="read",
            request=handed.request,
            source=handed.source,
            file=None,
            reason=None,
            pointed=_pointed_receipt(handed.pointed, project=project),
        )

    @r.get("/changes")
    def changes() -> list[ChangeItem]:
        """Every change listed, each with what its row says: what the assistant did in one line per item. What the
        person reads when a change is opened (each item in full, its groups, what it was told, its second opinion) is
        `GET /api/changes/{id}`."""
        with store.read_scope():
            return _changes()

    @r.get("/changes/any")
    def any_change() -> AnyChange:
        """Whether `GET /api/changes` lists anything, answered without building the list: the requests are taken newest
        first and the first one the list would show ends the read."""
        with store.read_scope():
            reader = store.read()
            cutoff = change_rows.window_start(cfg, worker.now())
            for req in reader.requests_listed_newest_first(cutoff):
                cs_id = req.data.get("changeset")
                cs = reader.get("changeset", cs_id) if cs_id else None
                if not change_rows.hidden(req.data, cs.data if cs is not None else None, cfg, cutoff):
                    return AnyChange(any=True)
        return AnyChange(any=False)

    @r.get("/changes/asking/{question}")
    def change_asking(question: str) -> ChangeItem:
        """The change, opened in full, that holds a question: the one the question was made by, or else the one with an
        item that asks it. This is what a Today line that names only its question opens."""
        with store.read_scope():
            reader = store.read()
            asked = reader.get("question", question)
            cs_id = ((asked.data.get("resolves") or {}).get("changeset")) if asked is not None else None
            if cs_id:
                owners = reader.requests_of_changesets([cs_id])
            else:
                owners = []
                for cs in reader.list("changeset"):
                    if any(o.get("question") == question for o in cs.data["ops"]):
                        owners = reader.requests_of_changesets([cs.id])
                        break
            found = _changes(only=owners[0].id) if owners else []
        if not found:
            raise HTTPException(status_code=404, detail=said("routes.not_found"))
        return found[0]

    @r.get("/changes/{request_id}")
    def change_details(request_id: str) -> ChangeItem:
        """One change as its list row, with the details of what the assistant did, in full: the items as they are
        read when the change is opened."""
        with store.read_scope():
            found = _changes(only=request_id)
        if not found:
            raise HTTPException(status_code=404, detail=said("routes.not_found"))
        return found[0]

    def _changes(only: str | None = None) -> list[ChangeItem]:
        from engine import sides
        from engine.titles import head_of, subject_of, title_for
        from engine.today import zone
        from engine.today_queue import kind_of_snapshots, request_project

        here = zone(cfg)
        people = People(store, cfg)
        projects = sides.project_names(store.read(), cfg)
        to_send = actions_to_send(store, cfg)

        # What is still open, and what was made in the last `ui.changes_recent_days` days: older finished work isn't
        # listed here (its records, and what it changed, are still kept and found where they are named). What each
        # listed request needs from other records (its input, the snapshots of its item, its runs) is read for all of
        # them at once, so the reads don't grow with the number of requests.
        reader = store.read()
        cutoff = change_rows.window_start(cfg, worker.now())
        # The details of one change (`only`) are for a change the person opened, whatever its age.
        details = only is not None
        if details:
            wanted = reader.get("request", only)
            listed = {wanted.id: wanted} if wanted is not None else {}
        else:
            listed = {r.id: r for r in reader.requests_listed(cutoff)}
        listed_newest_first = sorted(listed.values(), key=lambda r: (id_number(r.id) or 0, r.id), reverse=True)
        # What the history leaves out is known from the request and its change alone, so only the rows listed have
        # their input, the snapshots of their item, their runs and what their changes wrote read.
        changes = reader.get_many(
            "changeset", [r.data["changeset"] for r in listed_newest_first if r.data.get("changeset")]
        )
        newest_first = [
            r
            for r in listed_newest_first
            if details
            or not change_rows.hidden(
                r.data, changes[r.data["changeset"]].data if r.data.get("changeset") in changes else None, cfg, cutoff
            )
        ]
        sources = {
            k: v.data
            for k, v in reader.get_many(
                "source", [r.data["source"] for r in newest_first if r.data.get("source")]
            ).items()
        }
        snapshots = reader.snapshot_marks_by_key(
            {
                (w["source"], w["key"])
                for s in sources.values()
                if (w := s.get("watched")) and w.get("source") and w.get("key")
            }
        )
        runs = reader.runs_of([r.id for r in newest_first])
        # The records the listed changes' items name (what an item is about, the question it waits on) are read for all
        # of them at once, kind by kind, so a row's items never cost a read each.
        named: dict[str, set[str]] = {}
        for r in newest_first:
            cs_row = changes.get(r.data["changeset"]) if r.data.get("changeset") else None
            for o in cs_row.data["ops"] if cs_row is not None else ():
                for ref in o.get("records") or ():
                    if ref["kind"] in _ITEM_RECORD_KINDS:
                        named.setdefault(ref["kind"], set()).add(ref["id"])
                if o.get("question"):
                    named.setdefault("question", set()).add(o["question"])
                if (o.get("op") or {}).get("op") in ENDING_NAMES and (o.get("op") or {}).get("id"):
                    named.setdefault("action", set()).add(o["op"]["id"])
        for kind, ids in named.items():
            reader.get_many(kind, ids)
        # The changes the listed requests made, and what each wrote, are read for all of them at once.
        change_ids = [r.data["changeset"] for r in newest_first if r.data.get("changeset")]
        if details:
            reader.changes_of_many(change_ids)

        def mail_item(source: str | None, key: str | None) -> str | None:
            """The snapshot of a mail item that is still there, by its source and key (the latest one made)."""
            found = None
            for s in snapshots.get((source or "", key or ""), []):
                if s.data.get("message") and not s.data.get("deleted") and not s.data.get("gone"):
                    found = s.id
            return found

        def message_link(source: str | None, key: str | None) -> str | None:
            """The address that opens a mail item, from its latest snapshot that has one."""
            found = None
            for s in snapshots.get((source or "", key or ""), []):
                if s.data.get("message") and s.data.get("link"):
                    found = s.data["link"]
            return found

        out: list[ChangeItem] = []
        edited: dict[str, tuple[str, str]] = {}  # request id to the one record the person's own edit changed
        for req in newest_first:
            d = req.data
            view = None
            cs = changes.get(d["changeset"]) if d.get("changeset") else None
            source = sources.get(d.get("source") or "")
            watched = (source or {}).get("watched") or {}
            if d.get("changeset"):
                # One ledger read for all of the change's ops, only for a change opened: a row names its items alone.
                written = _written_by_op(store.read().changes_of(cs.id)) if details else None
                view = ChangesetView(
                    id=cs.id,
                    summary=cs.data["summary"],
                    status=cs.data["status"],
                    reviewed=cs.data["reviewed"],
                    trust=cs.data["trust"],
                    partial=not details,
                    ops=[
                        _op_view(
                            o, store, people, projects, cfg, to_send, written=written, request=req.id, slim=not details
                        )
                        for o in cs.data["ops"]
                        if not change_rows.bookkeeping_op(o, cs.data["ops"])
                    ],
                    groups=[AnswerGroupView(**vars(g)) for g in answer_groups.groups_of(cs.data["ops"])]
                    if details
                    else [],
                    made=[
                        MadeView(
                            kind=m.kind, id=m.id, label=m.label, record=RecordRef(kind=m.record[0], id=m.record[1])
                        )
                        for m in made_by(store.read(), cs.data["ops"])
                    ],
                    second_opinion=_independence(cs, runs.get(req.id, [])),
                    applied=_applied_views(cs.data.get("applied") or []) if details else [],
                    first_on_account=cs.data.get("first_on_account") if details else None,
                    omitted=[OmittedOpView(**o) for o in cs.data.get("omitted") or []] if details else [],
                )
                target = own_edits.edited_record(d, cs.data)
                if target is None and own_edits.added_a_person(d, cs.data):
                    target = own_edits.ADDED_PEOPLE
                if target is not None:
                    edited[req.id] = target
            out.append(
                ChangeItem(
                    id=req.id,
                    version=req.version,
                    state=d["state"],
                    dismissed=bool(d.get("dismissed")),
                    waiting=d.get("waiting"),
                    created_at=str(d["created_at"]),
                    note=d.get("note"),
                    source=d.get("source"),
                    source_title=sources.get(d.get("source"), {}).get("title"),
                    approval=d.get("approval"),
                    stage_task=bool(d.get("stage_start")),
                    own=d.get("origin") == "pm" and not d.get("source"),
                    first_go=waits_on_first_go(d),
                    estimate_usd=d.get("estimate_usd"),
                    range_usd=d.get("range_usd"),
                    range_account=_account_name(cfg, d.get("range_account")),
                    spent_usd=spent_on(runs.get(req.id, [])),
                    maybe_charged_usd=maybe_charged_on(runs.get(req.id, [])),
                    refused=d["state"] == "needs_you" and _last_refused(req.id),
                    cause=_cause_view(d, reader, cfg),
                    stopped_rounds=[StoppedRoundView(**r) for r in d.get("stopped_rounds") or []],
                    stopped_answer=d.get("stopped_answer") if d["state"] in ("needs_you", "failed") else None,
                    follows=d.get("follows"),
                    follows_summary=_summary_of(d.get("follows")),
                    redoes=learned.request_changeset(store.read(), d.get("previous")),
                    changeset=view,
                    views=change_rows.views_of(d, cs.data if cs is not None else None),
                    review=review_batches.review_of(cs.data)
                    if cs is not None and d["state"] in ("review", "done")
                    else None,
                    mail_item=mail_item(watched.get("source"), watched.get("key")) if watched else None,
                    link=message_link(watched.get("source"), watched.get("key")) if watched else None,
                    intake=d.get("intake"),
                    project=request_project(store.read(), req, cs.data if cs is not None else {}, source),
                    title=_title_view(
                        title_for(
                            d,
                            source,
                            cs.data if cs is not None else None,
                            people=people,
                            skip=list(language_words(cfg.language, "title_skip")),
                            min_words=cfg.language.title_min_words,
                            head=lambda source=source: head_of(ws.sources_dir, (source or {}).get("content_hash")),
                            watched_kind=kind_of_snapshots(
                                snapshots.get((watched.get("source") or "", watched.get("key") or ""), [])
                            ),
                            subject=subject_of(store.read(), d)
                            if source is None and (d.get("origin") != "pm" or d.get("task") == "action-work")
                            else "",
                        ),
                        people,
                    ),
                )
            )
        return _fold_own_edits(out, edited, here)

    @r.post("/changesets/{cs_id}/looks-good")
    def approve(cs_id: str) -> Ok:
        need("changeset", cs_id)
        # The same step as the review's Keep all: the change is marked reviewed and one `confirmed` signal is recorded.
        guard(lambda: review_batches.confirm(store, [cs_id], worker.now()))
        changed()
        return Ok(ok=cs_id)

    @r.post("/changesets/confirm")
    def confirm_batch(body: BatchConfirmIn) -> BatchConfirmed:
        """The person's "All looks good" for a batch on Today: each changeset is marked reviewed and one `confirmed`
        signal is recorded for its request. Undo is POST /api/changesets/unconfirm."""
        for cs_id in body.changesets:
            need("changeset", cs_id)
        found = guard(lambda: review_batches.confirm(store, body.changesets, worker.now()))
        changed()
        return BatchConfirmed(changesets=found.changesets, signals=found.signals)

    @r.post("/changesets/dismiss")
    def dismiss_batch(body: BatchConfirmIn) -> BatchConfirmed:
        """The person's "Dismiss" for a batch whose every item was refused: the line leaves Today and a `dismissed`
        signal is recorded (not a confirmation). Undo is POST /api/changesets/unconfirm."""
        for cs_id in body.changesets:
            need("changeset", cs_id)
        found = guard(lambda: review_batches.dismiss(store, body.changesets, worker.now(), routine=body.routine))
        changed()
        return BatchConfirmed(changesets=found.changesets, signals=found.signals)

    @r.post("/changesets/unconfirm")
    def unconfirm_batch(body: BatchUnconfirmIn) -> BatchUnconfirmed:
        """Undo a batch's "All looks good": its changesets are to be looked over again."""
        for cs_id in body.changesets:
            need("changeset", cs_id)
        count = guard(lambda: review_batches.unconfirm(store, body.changesets, body.signals))
        changed()
        return BatchUnconfirmed(reopened=count)

    @r.post("/changesets/{cs_id}/reopen")
    def reopen(cs_id: str) -> Ok:
        need("changeset", cs_id)

        def do() -> None:
            with store.transaction() as tx:
                cs = _existing(tx, "changeset", cs_id)
                tx.update("changeset", cs_id, {"reviewed": False, "reviewed_by": None}, _PM, read_version=cs.version)
                req = tx.get("request", cs.data["request"])
                tx.update("request", req.id, {"state": "review"}, _PM, read_version=req.version)

        guard(do)
        guard(lambda: review_batches.take_back(store, cs_id))  # Undo of Looks good takes its signal back
        guard(lambda: reopened_nothing_to_do(store, cs_id))
        changed()
        return Ok(ok=cs_id)

    @r.post("/changesets/{cs_id}/undo")
    def undo(cs_id: str, body: UndoChoice) -> UndoReport:
        need("changeset", cs_id)
        report = guard(lambda: undo_changeset(store, cs_id, body.ops))
        if report.restored:
            guard(lambda: unfile_missing(store, cs_id))
        changed()
        return UndoReport(restored=report.restored, skipped=report.skipped, kept=[KeptAct(**k) for k in report.kept])

    @r.post("/changesets/{cs_id}/send-back")
    def sendback(cs_id: str, body: SendBack) -> Requeued:
        need("changeset", cs_id)
        new = guard(lambda: send_back(store, cs_id, body.note, undo_first=body.undo_first, ops=body.ops))
        changed()
        worker.poke()
        return Requeued(request=new)

    @r.post("/changesets/{cs_id}/groups/{group}/keep")
    def keep_group(cs_id: str, group: int) -> AnswerGroupDone:
        """Keep a group of an answer the task kind grouped: its held ops are applied as the person's own go."""
        need("changeset", cs_id)
        done = guard(lambda: answer_groups.keep(store, cfg, cs_id, group, ws=ws))
        changed()
        return AnswerGroupDone(**vars(done))

    @r.post("/changesets/{cs_id}/groups/{group}/drop")
    def drop_group(cs_id: str, group: int) -> AnswerGroupDone:
        """Drop a group of an answer: its applied ops are undone and its held ops kept as they were, each recorded
        as the correction it is."""
        need("changeset", cs_id)
        done = guard(lambda: answer_groups.drop(store, cs_id, group))
        changed()
        return AnswerGroupDone(**vars(done))

    @r.post("/changesets/{cs_id}/release-all")
    def release_all(cs_id: str) -> AnswerGroupDone:
        """Release every held op of an answer together (Undo of the answer takes them all back at once), except ones
        that wait on a choice only the person makes there, which are listed as left."""
        need("changeset", cs_id)
        done = guard(lambda: answer_groups.release_all(store, cfg, cs_id, ws=ws))
        changed()
        return AnswerGroupDone(**vars(done))

    @r.post("/changesets/{cs_id}/ops/{index}/release")
    def release_op(cs_id: str, index: int, body: PersonChoice) -> Ok:
        need("changeset", cs_id)
        held = store.read().get("changeset", cs_id).data["ops"]
        if 0 <= index < len(held) and held[index]["op"].get("op") == "project.add" and held[index]["status"] == "held":
            guard(lambda: add_held_project(store, cfg, cs_id, index, ws=ws))
        else:
            guard(lambda: release(store, cfg, cs_id, index, person=body.person, ws=ws, organization=body.organization))
        changed()
        return Ok(ok=cs_id)

    @r.post("/changesets/{cs_id}/ops/{index}/rule-answer")
    def answer_contradiction(cs_id: str, index: int, body: RuleAnswer) -> RuleAnswered:
        """Say which rule wins when a rule the person stated contradicts one in force: the new one (the old is retired,
        in a change of its own returned as `retired`, so Undo can take both back), the existing one (the new one is
        not kept) or both, with the new rule's target narrowed when `applies_to` is given."""
        need("changeset", cs_id)
        retired = guard(
            lambda: rule_contradiction.answer(store, cfg, cs_id, index, body.choice, applies_to=body.applies_to, ws=ws)
        )
        changed()
        return RuleAnswered(ok=cs_id, retired=retired)

    @r.post("/changesets/{cs_id}/ops/{index}/ending")
    def answer_ending(cs_id: str, index: int, body: EndingAnswer) -> DropDone:
        """Answer "Done by <owner>, or no longer needed?" for an ending whose words only said it was closed: done
        credits the owners, no longer needed credits nobody. Either applies at once, with Undo. No longer needed for
        an action that reached people also drafts a note to each, as an outward act that waits for the person's yes;
        Undo takes the notes and the answer back together."""
        need("changeset", cs_id)
        ops = store.read().get("changeset", cs_id).data["ops"]
        record = ops[index]["op"].get("id") if 0 <= index < len(ops) else None
        guard(lambda: endings.answer(store, cfg, cs_id, index, body.ending))
        drafted = note_the_drops(store, cfg, cs_id, [record] if body.ending == "called_off" and record else [])
        changed()
        return DropDone(changeset=cs_id, drafts=drafted.changesets, acts=drafted.acts)

    @r.get("/changesets/{cs_id}/ops/{index}/project-ending")
    def project_ending(cs_id: str, index: int) -> ProjectEndingView:
        """A project ending that waits for the person: the open items it would drop, and what add-ons leave open."""
        from engine.records import kind_label

        need("changeset", cs_id)
        view = store.read()
        found = next(
            (
                e
                for e in endings.held_endings(view, cs_id, view.get("changeset", cs_id).data["ops"])
                if e.index == index
            ),
            None,
        )
        if found is None:
            raise HTTPException(status_code=404, detail=said("routes.ending_not_waiting"))
        project = view.get("project", found.project)
        return ProjectEndingView(
            project=found.project,
            project_name=project.data["name"] if project is not None else found.project,
            index=found.index,
            items=[ProjectEndingItem(index=i.index, kind=i.kind, id=i.id, text=i.text) for i in found.items],
            told_names=list(
                dict.fromkeys(
                    name
                    for i in found.items
                    if i.kind == "action" and (record := view.get("action", i.id)) is not None
                    for name in endings.told_names(view, cfg, People(store, cfg), record)
                )
            ),
            left_open=[
                LeftOpenItem(
                    kind=each.kind,
                    kind_label=kind_label(store.plugins.records.get(each.kind), each.kind),
                    id=each.id,
                    title=each.title,
                )
                for each in endings.left_behind(
                    store, found.project, [i.id for i in found.items if i.kind == "other" and i.id]
                )
            ],
        )

    @r.post("/changesets/{cs_id}/ops/{index}/project-ending")
    def choose_project_ending(cs_id: str, index: int, body: ProjectEndingChoice) -> ProjectEndingDone:
        """End the project and drop what is open on it except the items the person keeps (one Undo of the change takes
        the ending back; kept items were never dropped), or keep the project and every item as they are. Ending it
        also drafts one note to each person told about a dropped to-do, listing each of them, as an outward act that
        waits for the person's yes; Undo takes the notes and the ending back together."""
        from engine.drop_notes import DraftedNotes

        need("changeset", cs_id)
        drafted = DraftedNotes()
        if body.end:
            dropped = guard(lambda: endings.finish_ending(store, cfg, cs_id, index, body.keep, ws=ws))
            drafted = note_the_drops(store, cfg, cs_id, dropped)
        else:
            guard(lambda: endings.decline_ending(store, cs_id, index))
        changed()
        people = People(store, cfg)
        return ProjectEndingDone(
            changeset=cs_id,
            drafts=drafted.changesets,
            acts=drafted.acts,
            names=[people.name(person) for person in drafted.people],
        )

    @r.post("/changesets/{cs_id}/ops/{index}/decline")
    def decline_op(cs_id: str, index: int, body: NoteIn | None = None) -> Noted:
        """Keep things as they are for a held item: it isn't applied and leaves the list, and the choice is a
        correction the assistant learns from."""
        from engine.applier import decline_held

        need("changeset", cs_id)
        # A note is checked before anything changes, so a refused note leaves the held item as it was.
        action_id = None
        if body and body.note.strip():
            ops = store.read().get("changeset", cs_id).data["ops"]
            op = ops[index]["op"] if 0 <= index < len(ops) else {}
            action_id = op.get("id")
            if not op.get("op", "").startswith("action.") or not isinstance(action_id, str):
                raise HTTPException(status_code=422, detail=said("routes.note_needs_choice"))
        guard(lambda: decline_held(store, cs_id, index))
        request = hand_note(("action", action_id), body.note, "reopened") if action_id else None
        changed()
        return Noted(ok=cs_id, request=request)

    @r.post("/changesets/{cs_id}/ops/{index}/undecline")
    def undecline_op(cs_id: str, index: int) -> Ok:
        """Take back keeping a held item as it was: it waits for the person again."""
        from engine.applier import undecline_held

        need("changeset", cs_id)
        guard(lambda: undecline_held(store, cs_id, index))
        changed()
        return Ok(ok=cs_id)

    @r.post("/changesets/{cs_id}/ops/{index}/unrelease")
    def unrelease_op(cs_id: str, index: int) -> UndoReport:
        """Take back a yes to a held item: what it did is undone and the question waits for the person again."""
        from engine.applier import unrelease_held

        need("changeset", cs_id)
        report = guard(lambda: unrelease_held(store, cs_id, index))
        if report.restored:
            guard(lambda: unfile_missing(store, cs_id))
        changed()
        return UndoReport(restored=report.restored, skipped=report.skipped, kept=[KeptAct(**k) for k in report.kept])

    @r.post("/questions/{qid}/pick-owner")
    def owner(qid: str, body: OwnerPick) -> Noted:
        need("question", qid)
        if not body.person:
            raise HTTPException(status_code=422, detail=said("routes.choose_person"))
        guard(lambda: pick_owner(store, qid, body.person))
        action = store.read().get("question", qid).data["resolves"]["action"]
        request = hand_note(("action", action), body.note, "owner_picked")
        changed()
        return Noted(ok=qid, request=request)

    @r.post("/questions/{qid}/answer")
    def answer(qid: str, body: Answer) -> Noted:
        """Answer a question to the PM. A question asking who (who a name is, who owns an action) takes a person and
        lets the item it holds go ahead; any other question takes a written answer."""
        need("question", qid)
        q = store.read().get("question", qid)
        resolves = q.data.get("resolves") or {}
        if body.business and resolves.get("kind") == "held-op":
            guard(lambda: release(store, cfg, resolves["changeset"], resolves["op"], business=True, ws=ws))
            changed()
            return Noted(ok=qid)
        if resolves.get("kind") in ("owner", "held-op", "away") and not body.person:
            raise HTTPException(status_code=422, detail=said("routes.choose_person"))
        if body.person:
            need("person", body.person)
        elif guard(lambda: answer_hold.hold(store, cfg, qid, body.text)) is not None:
            # "Follow up in 2 days" puts the question off to that day: it stays open, held, and nothing is handed in.
            changed()
            return Noted(ok=qid)
        if resolves.get("kind") == "owner":
            guard(lambda: pick_owner(store, qid, body.person))
        elif resolves.get("kind") == "held-op":
            guard(lambda: release(store, cfg, resolves["changeset"], resolves["op"], person=body.person, ws=ws))
        elif resolves.get("kind") == "away":
            from engine import absence

            guard(lambda: absence.answer(store, cfg, qid, body.person))
        else:
            if not (body.text or "").strip():
                raise HTTPException(status_code=422, detail=said("routes.write_answer"))

            def do() -> None:
                with store.transaction() as tx:
                    cur = _existing(tx, "question", qid)
                    # Changing an answer nobody has read yet takes the earlier one back, so one answer is read.
                    older = answer_states(tx).get(qid) if cur.data["status"] == "answered" else None
                    if older is not None:
                        before = _existing(tx, "request", older.request)
                        if before.data["state"] != "running":
                            tx.update(
                                "request",
                                before.id,
                                {
                                    "state": "done",
                                    "dismissed": True,
                                    "dismissed_from": before.data["state"],
                                    "waiting": None,
                                },
                                _PM,
                                read_version=before.version,
                            )
                    tx.update(
                        "question", qid, {"status": "answered", "answer": body.text}, _PM, read_version=cur.version
                    )

            guard(do)
        guard(lambda: new_terms.keep_answer(store, cfg, qid, body.text or ""))
        asked = q.data.get("to")
        for_someone_else = bool(asked) and asked != People(store, cfg).pm
        if not for_someone_else and resolves.get("kind") not in ("owner", "held-op", "away"):
            # What the answer teaches is learned at once.
            guard(lambda: answered_assistant(store, cfg, qid, body.text or ""))
        request = hand_note(
            ("question", qid),
            body.text,
            "answered_for" if for_someone_else else "answered",
            author=asked if for_someone_else else None,
        )
        changed()
        return Noted(ok=qid, request=request)

    @r.post("/questions/{qid}/reply")
    def reply(qid: str, body: Reply) -> Handed:
        """Hand in a person's reply to a question that went out, with a note saying which question it answers."""
        need("question", qid)
        q = store.read().get("question", qid)
        if q.data["status"] not in ("open", "sent"):
            raise HTTPException(status_code=409, detail=said("routes.already_answered"))
        values = {"name": People(store, cfg).name(q.data["to"]), "title": q.data["title"], "question": qid}
        note = render("reply", values, ws.root)
        handed = guard(lambda: hand_in(ws, store, note=note, pasted=body.text, cfg=cfg, answers=qid))
        changed()
        worker.poke()
        return Handed(request=handed.request, source=handed.source)

    @r.post("/actions/{action_id}/status")
    def action_status(action_id: str, body: ActionState) -> Noted:
        need("action", action_id)

        # A to-do the assistant closed on its own, reopened by the person, is a signal it learns from.
        pulled: list[str | None] = []

        def do() -> None:
            with store.transaction() as tx:
                cur = _existing(tx, "action", action_id)
                if body.status == "open" and cur.data["status"] == "done":
                    closed = open_items.latest_close(tx.ledger(kind="action", record_id=action_id))
                    if closed is not None and open_items.closed_by_assistant(closed):
                        pulled.append(closed["changeset"])
                if cur.data["status"] == "held":
                    raise ValueError("this action needs an owner first")
                if cur.data["status"] == "dropped":
                    raise ValueError("this action was dropped; undo the drop to bring it back")
                change: dict[str, Any] = {"status": body.status}
                if body.status == "open":
                    change |= {"done_by": [], "reported_by": None}  # reopening takes the credit back
                elif body.status == "done":
                    # The work is credited to its owners; the person who ticked it is the one who said it was done.
                    owners = [o["person"] for o in cur.data.get("owners", [])]
                    change |= {"done_by": owners, "reported_by": cfg.workspace.user.person}
                tx.update("action", action_id, change, _PM, read_version=cur.version)
                if cur.data.get("repeat"):
                    # The next occurrence is made with the ending, and a reopening (Undo) takes it back.
                    if body.status == "done":
                        repeats.make_next(tx, cur, _PM, repeats.local_today(store, cfg))
                    elif body.status == "open" and cur.data["status"] == "done":
                        repeats.take_back_next(tx, cur, _PM)

        guard(do)
        if pulled:
            signal(
                store,
                "pulled_back",
                [action_id],
                "Closed by the assistant, reopened from the Done tab",
                changeset=pulled[0],
            )
        request = hand_note(("action", action_id), body.note, "mark_done" if body.status == "done" else "reopened")
        changed()
        return Noted(ok=action_id, request=request)

    @r.post("/actions/{action_id}/create-draft")
    def create_draft(action_id: str, body: CreateDraft) -> Applied:
        """The person's go to write the message the assistant offered for a to-do (Today's line for it): one drafting
        run, limited to the to-do's side and to the person offered. A change with Undo while the run has not started; an
        offer whose recipient or side changed since the person saw it is refused, and nothing is queued. A repeated go
        queues nothing more. The draft waits for its own approval; the to-do stays open."""
        from engine.applier import apply_as_person

        need("action", action_id)
        op = {"op": "action.create_draft", "id": action_id, "seen": body.seen}
        cs_id = guard(lambda: apply_as_person(store, cfg, [op], "Asked for the draft the assistant offered"))
        changed()
        worker.poke()
        return Applied(changeset=cs_id)

    @r.post("/actions/{action_id}/decline-draft")
    def decline_draft(action_id: str) -> Applied:
        """Not now to the message the assistant offered for a to-do: the offer is taken away, the to-do stays open and
        nothing is drafted. A change with Undo."""
        from engine.applier import apply_as_person

        need("action", action_id)
        op = {"op": "action.decline_draft", "id": action_id}
        cs_id = guard(lambda: apply_as_person(store, cfg, [op], "Put off the draft the assistant offered"))
        changed()
        return Applied(changeset=cs_id)

    @r.post("/actions/{action_id}/hold")
    def action_put_on_hold(action_id: str, body: HoldIn) -> HoldChanged:
        """Put an open action on hold, waiting for something. It is never due, overdue or chased while it is."""
        need("action", action_id)
        from engine.today import zone

        previous = guard(
            lambda: put_on_hold(store, action_id, body.waiting_for, on=body.on, until=body.until, here=zone(cfg))
        )
        changed()
        return HoldChanged(ok=action_id, previous=previous)

    @r.post("/actions/{action_id}/unhold")
    def action_taken_off_hold(action_id: str) -> HoldChanged:
        """Take an action off hold; it is due again by its own due date."""
        need("action", action_id)
        previous = guard(lambda: take_off_hold(store, action_id))
        changed()
        return HoldChanged(ok=action_id, previous=previous)

    @r.post("/actions/{action_id}/hold/restore")
    def action_hold_restored(action_id: str, body: HoldRestore) -> Ok:
        """Undo a put on hold or a take off hold: the hold goes back to what it was, and no signal is recorded."""
        need("action", action_id)
        guard(lambda: restore_hold(store, action_id, body.hold.model_dump() if body.hold else None))
        changed()
        return Ok(ok=action_id)

    def put_off_until(kind: str, item_id: str, body: DeferIn) -> SnoozeDone:
        from engine import deferral
        from engine.today import zone

        need(kind, item_id)
        now = worker.now()
        today = now.astimezone(zone(cfg)).date()
        try:
            made = deferral.defer(store, cfg, kind, item_id, body.until, today, now)
        except deferral.DeferError as err:
            raise HTTPException(status_code=422, detail=str(err)) from None
        changed()
        return SnoozeDone(signal=made, until=body.until)

    @r.post("/questions/{question_id}/defer")
    def question_defer(question_id: str, body: DeferIn) -> SnoozeDone:
        """Put off the chase of a sent question until a later day, with Undo (POST
        /api/suggestions/not-now/{signal}/undo). It stays the same question: its sent date and first wait are kept,
        and it is out of Waiting and Today until the day."""
        return put_off_until("question", question_id, body)

    @r.post("/actions/{action_id}/defer")
    def action_defer(action_id: str, body: DeferIn) -> SnoozeDone:
        """Put off the chase of a to-do someone was told about until a later day, with Undo (POST
        /api/suggestions/not-now/{signal}/undo). It stays the same to-do: its first wait is kept."""
        return put_off_until("action", action_id, body)

    @r.post("/questions/{question_id}/held-for")
    def question_held_for(question_id: str, body: HeldIn) -> HeldChanged:
        """Hold an unsent question for a meeting, a series or a day (it waits in Later, out of To send, until that
        day), or send it now (no hold). Undo puts back what `previous` says."""
        need("question", question_id)
        held = body.held_for.model_dump(exclude_none=True) if body.held_for else None
        from engine.today import zone

        previous = guard(lambda: hold_question(store, question_id, held, here=zone(cfg)))
        changed()
        return HeldChanged(ok=question_id, previous=previous)

    @r.post("/followups/{person}/held-for")
    def message_held_for(person: str, body: HeldMessageIn) -> HeldMessageChanged:
        """Hold a person's whole message for a meeting, a series or a day: every question in it that is ready to send
        waits in Later, in one change, and comes back numbered as before. Undo posts `previous` to the restore route."""
        need("person", person)
        from engine.today import zone

        held = body.held_for.model_dump(exclude_none=True)
        before = guard(lambda: hold_message(store, person, held, here=zone(cfg)))
        changed()
        return HeldMessageChanged(ok=person, previous=[QuestionHold(id=q, held_for=h) for q, h in before.items()])

    @r.post("/followups/{person}/held-for/restore")
    def message_hold_restored(person: str, body: HeldMessageRestore) -> Ok:
        """Undo a held message: each question goes back to what it was held for."""
        need("person", person)
        guard(
            lambda: restore_holds(
                store,
                {h.id: h.held_for.model_dump(exclude_none=True) if h.held_for else None for h in body.holds},
            )
        )
        changed()
        return Ok(ok=person)

    @r.post("/followups/{person}/actions/{action_id}/followed-up")
    def action_followed_up(person: str, action_id: str, body: NoteIn | None = None) -> FollowedUp:
        """Record that the PM chased a person about an open action: it stays open and counts as told again. A note
        typed with it goes to the assistant."""
        need("person", person)
        need("action", action_id)
        from engine.today import zone

        done = guard(lambda: follow_up(store, action_id, person, here=zone(cfg)))
        request = hand_note(("action", action_id), body.note if body else "", "followed_up", person)
        changed()
        return FollowedUp(**done, request=request)

    @r.post("/followups/{person}/actions/{action_id}/unfollow")
    def action_unfollowed(person: str, action_id: str, body: Unfollow) -> Ok:
        need("person", person)
        need("action", action_id)
        guard(lambda: undo_follow_up(store, action_id, person, body.on, body.previous_told))
        changed()
        return Ok(ok=action_id)

    @r.post("/followups/{person}/actions/{action_id}/finished")
    def action_they_finished(person: str, action_id: str, body: NoteIn | None = None) -> Noted:
        """Close an action because the person it waits on finished it: credited to them, reported by the PM. A note
        typed with it goes to the assistant."""
        need("person", person)
        need("action", action_id)
        guard(lambda: they_finished(store, cfg, action_id, person))
        request = hand_note(("action", action_id), body.note if body else "", "they_finished", person)
        changed()
        return Noted(ok=action_id, request=request)

    @r.get("/requests/{request_id}/accounts")
    def request_accounts(request_id: str) -> list[AccountChoice]:
        """The accounts that may take this request's material, for sending it somewhere else after a refusal."""
        from engine.ai.router import accounts
        from engine.dispatcher import _data_level, content_levels

        need("request", request_id)
        req = store.read().get("request", request_id)
        tiers = {ref: name for name, t in cfg.ai.tiers.items() for ref in [t.use, *t.fallback] if ref}
        return [
            AccountChoice(use=ref, label=f"{ref.partition('/')[0]} ({tiers.get(ref, '')})".replace(" ()", ""))
            for ref in accounts(cfg, _data_level(store, req.data), content_levels(store, req.data))
        ]

    @r.post("/requests/{request_id}/retry")
    def retry_request(request_id: str, body: RetryRequest | None = None) -> Ok:
        need("request", request_id)
        guard(lambda: retry(store, request_id, body.use if body else None))
        changed()
        worker.poke()
        return Ok(ok=request_id)

    @r.post("/requests/{request_id}/dismiss")
    def dismiss_request(request_id: str, body: ReadVersion) -> RequestChanged:
        need("request", request_id)
        guard(lambda: dismiss(store, request_id, body.read_version))
        changed()
        return RequestChanged(ok=request_id, version=store.read().get("request", request_id).version)

    @r.post("/requests/{request_id}/undismiss")
    def undismiss_request(request_id: str, body: ReadVersion) -> RequestChanged:
        need("request", request_id)
        guard(lambda: undismiss(store, request_id, body.read_version))
        changed()
        worker.poke()
        return RequestChanged(ok=request_id, version=store.read().get("request", request_id).version)

    @r.post("/requests/{request_id}/pick-side")
    def pick_side(request_id: str, body: PickSide) -> Applied:
        """The person's pick of the side that outward work asked in a note on no side is for (Today's line for it): the
        work is then drafted on that side, with no need to ask again. With no side it leaves the work and nothing is
        drafted. A change with Undo while the drafting has not started; a side that is not one of theirs is refused."""
        from engine.applier import apply_as_person

        need("request", request_id)
        op = {"op": "request.pick_side", "id": request_id, "side": body.side}
        cs_id = guard(lambda: apply_as_person(store, cfg, [op], "Picked the side for work that was asked"))
        changed()
        worker.poke()
        return Applied(changeset=cs_id)

    @r.get("/sources/{src_id}")
    def source(src_id: str) -> SourceView:
        """An input to read: its text, its sender's limit and its side, from the record and its saved text alone
        (no AI work). One whose content was forgotten or removed answers 410 with the reason ("forgotten" or
        "removed") and nothing of its content."""
        need("source", src_id)
        view = store.read()
        src = view.get("source", src_id)
        d = src.data
        # An input whose content was erased with a forgotten person has no title and no saved text (`forget_reach`).
        if not d.get("title") and not d.get("content_hash"):
            raise HTTPException(status_code=410, detail=said("routes.forgotten"))
        text = source_text(ws, store, src.id)
        # A saved text that is no longer in the sources folder was removed by a purge or a retention sweep.
        if d.get("content_hash") and not (ws.sources_dir / f"{d['content_hash']}.txt").exists():
            raise HTTPException(status_code=410, detail=said("routes.removed"))
        from engine import provenance
        from engine import sides as sides_module

        found = provenance.sides_of_source(view, cfg, src.id)
        side = next(iter(found)) if found and len(found) == 1 else None
        return SourceView(
            id=src.id,
            title=d["title"],
            kind=d["kind"],
            trust=d["trust"],
            received_at=str(d["received_at"]),
            url=d.get("url"),
            text=text,
            limit=_limit_view(d.get("audience")),
            side=side,
            side_name=sides_module.side_names(view, cfg).get(side) if side else None,
        )

    def _limit_view(found: dict[str, Any] | None) -> SourceLimit | None:
        if not found:
            return None
        who = People(store, cfg)
        return SourceLimit(
            people=[SourceLimitPerson(id=p if p in who.records else None, name=who.name(p)) for p in found["people"]],
            marking=found.get("marking"),
            why=found.get("why"),
            group=found.get("group"),
            widened_by=who.name(found["widened_by"]) if found.get("widened_by") else None,
        )

    @r.post("/sources/{src_id}/widen")
    def source_widen(src_id: str, body: SourceWiden) -> Applied:
        """The person widens who may see a limited message, or removes the limit, with Undo."""
        from engine.applier import apply_as_person

        need("source", src_id)
        op = {"op": "source.widen", "id": src_id, "people": body.people, "open": body.open}
        cs_id = guard(lambda: apply_as_person(store, cfg, [op], "Widened who may see a message"))
        changed()
        return Applied(changeset=cs_id)

    @r.get("/followups")
    def followups() -> list[FollowupSection]:
        from engine.today import zone

        people = People(store, cfg)
        today = worker.now().astimezone(zone(cfg)).date()
        found = sections_by_side(store, cfg, today)
        view = store.read()
        action_origin = origins(view, "action", [a["id"] for s in found for a in (*s.actions, *s.later_actions)])
        question_origin = origins(view, "question", [q["id"] for s in found for q in (*s.questions, *s.later)])
        for s in found:
            for q in (*s.questions, *s.later):
                heard = q.get("still_waiting")
                if heard and heard.get("source") and not heard.get("quote"):
                    heard["quote"] = " ".join(source_text(ws, store, heard["source"]).split())[:300] or None
        return [_section(s, people, action_origin, question_origin, store, cfg, today) for s in found]

    @r.post("/followups/{person}/allow-sides")
    def allow_followup_sides(person: str, body: FollowupAllowSides) -> Applied:
        """The person's tick on the information the open questions in a message use from sides other than their own: for
        each question that has such sides, exactly the sides it shows (and a side that could not be told), recorded as
        theirs in one change with Undo; with `allow` false the ticks are taken back. The message is offered to copy once
        every one is allowed, and a change to a question voids its tick."""
        from engine.applier import apply_as_person
        from engine.today import zone

        need("person", person)
        found = section_of(
            store,
            cfg,
            worker.now().astimezone(zone(cfg)).date(),
            person,
            by_side=body.scope is not None,
            side=body.scope.side if body.scope else None,
        )
        chased = set(found.nudge.question_ids) if found is not None and found.nudge is not None else set()
        asking = [q for q in (found.questions if found else []) if q["status"] == "open" or q["id"] in chased]
        view = store.read()
        ops = []
        for q in asking:
            data = view.get("question", q["id"]).data
            if not (data.get("added_sides") or data.get("sides_unknown")):
                continue
            ops.append(
                {
                    "op": "question.allow_sides",
                    "id": q["id"],
                    "sides": list(data.get("added_sides") or []) if body.allow else [],
                    "unknown": bool(data.get("sides_unknown")) and body.allow,
                }
            )
        if not ops:
            raise HTTPException(status_code=409, detail=said("routes.no_other_side_information"))
        cs_id = guard(lambda: apply_as_person(store, cfg, ops, "Allowed information from other sides in a message"))
        changed()
        return Applied(changeset=cs_id)

    def guard_copy(fn: Any) -> Any:
        """`guard`, with the header that says a voided copy is fixed by copying again."""

        def run() -> Any:
            try:
                return fn()
            except CopyVoided as err:
                raise HTTPException(409, str(err), headers={"X-Cockpit-Needs": COPY_AGAIN}) from None

        return guard(run)

    @r.post("/followups/{person}/mark-sent")
    def sent(person: str, body: SentText) -> SentCounts:
        need("person", person)
        held = (
            Held(
                questions={q.id: q.version for q in body.held.questions},
                actions={a.id: a.version for a in body.held.actions},
                message=body.held.message,
                as_copied=body.held.as_copied,
            )
            if body.held is not None
            else None
        )
        copy = CopyClaim(
            copied_text=body.held.copied_text if body.held else None,
            basis=body.held.copy_basis if body.held else None,
            reconciled=body.reconciled,
        )
        counts = guard_copy(
            lambda: mark_sent(
                store,
                cfg,
                person,
                sent_text=body.text,
                held=held,
                copy=copy,
                by_side=body.scope is not None,
                side=body.scope.side if body.scope else None,
            )
        )
        changed()
        return SentCounts(**counts)

    @r.post("/followups/{person}/followed-up")
    def nudge_sent(person: str, body: NudgeSent) -> NudgeRecorded:
        """Record that the follow-up message went to a person: each question and action it listed counts as chased
        today, and the wait for an answer starts again. Needs the matching Copy, or the person's word on what they
        actually sent (`reconciled`)."""
        need("person", person)
        held = (
            Held(
                questions={q.id: q.version for q in body.held.questions},
                actions={a.id: a.version for a in body.held.actions},
            )
            if body.held is not None
            else None
        )
        copy = CopyClaim(
            copied_text=body.held.copied_text if body.held else None,
            basis=body.held.copy_basis if body.held else None,
            reconciled=body.reconciled,
        )
        done = guard_copy(
            lambda: mark_followed_up(
                store,
                cfg,
                person,
                body.question_ids,
                body.action_ids,
                sent_text=body.text,
                held=held,
                copy=copy,
                by_side=body.scope is not None,
                side=body.scope.side if body.scope else None,
            )
        )
        changed()
        return NudgeRecorded(**done)

    @r.post("/followups/{person}/unfollow")
    def nudge_unsent(person: str, body: NudgeUnsent) -> Ok:
        """Undo a follow-up marked as sent."""
        need("person", person)
        guard(
            lambda: unmark_followed_up(
                store,
                person,
                body.question_ids,
                body.action_ids,
                on=body.on,
                previous_told=body.previous_told,
                signal_at=body.signal_at,
            )
        )
        changed()
        return Ok(ok=person)

    @r.post("/followups/{person}/unmark-sent")
    def unsent(person: str, body: Unmark) -> Ok:
        need("person", person)
        guard(lambda: unmark_sent(store, person, body.question_ids, body.action_ids))
        changed()
        return Ok(ok=person)

    @r.get("/people")
    def people() -> list[PersonView]:
        with store.read_scope():
            return _people()

    def _people() -> list[PersonView]:
        from engine import sides
        from engine.local_day import zone_of
        from engine.record_page import counts, open_counts

        pm = cfg.workspace.user.person
        view = store.read()
        orgs = {o.id: o.data["name"] for o in view.list("organization")}
        seen = counts(view, zone_of(cfg))["people"]
        # The number beside a person is the number their page counts, so the table and the page never say two.
        people_now = list(view.list("person"))
        open_with = open_counts(view, pm, [p.id for p in people_now])
        for person in people_now:
            seen[person.id] = {
                "last_contact": None,
                **seen.get(person.id, {}),
                "open_items": open_with[person.id],
            }
        held = {p.id: sides.person_sides(view, cfg, p.data) for p in people_now}
        today = worker.now().astimezone(zone_of(cfg)).date()
        waits = waiting_on(store, cfg, today)
        return [
            PersonView(
                id=p.id,
                name=p.data["full_name"],
                first_name=p.data.get("first_name"),
                role=p.data.get("role"),
                org=p.data.get("org"),
                org_name=orgs.get(p.data.get("org") or ""),
                aliases=p.data.get("aliases", []),
                status=p.data.get("status", "active"),
                is_pm=p.id == pm,
                track_only=bool(p.data.get("track_only")),
                how_to_reach=reach_lists(p.data.get("how_to_reach")),
                relation=p.data.get("relation"),
                side=sides.side_word_of(view, cfg, held[p.id]) or p.data.get("side"),
                sides=held[p.id],
                forgotten_on=str(p.data["forgotten_on"]) if p.data.get("forgotten_on") else None,
                waiting_on_them=waits.get(p.id, (0, None))[0],
                waiting_days=waits.get(p.id, (0, None))[1],
                **seen.get(p.id, {}),
            )
            for p in people_now
        ]

    def _org_name_problem(name: str, side: str | None, except_id: str | None = None) -> str | None:
        """The question the person's own add, rename or move of an organization asks when another one on the same side
        has the name: never a refusal (design 5.1)."""
        return org_names.same_name_problem(store.read(), cfg, name, side, except_id)

    def _reach(given: dict[str, list[str]], except_id: str | None = None) -> dict[str, list[str]]:
        """The contact details a person is given, kept as the workspace spells each kind, without blanks and without
        a value twice. A kind the workspace doesn't offer, or an address someone else already holds, is refused in
        plain words."""
        from engine.applier import contact_kind

        kept: dict[str, list[str]] = {}
        for raw_kind, raw_values in given.items():
            values = values_of(raw_values)
            if not values:
                continue
            kind = contact_kind(cfg, raw_kind)
            if kind is None:
                offered = ", ".join(cfg.workspace.contact_kinds)
                raise HTTPException(
                    status_code=409, detail=said("routes.contact_kind_unknown", kind=raw_kind, offered=offered)
                )
            kept[kind] = values_of([*kept.get(kind, []), *values])
        for other in store.read().list("person"):
            if other.id == except_id:
                continue
            held = {v.casefold() for v in all_values(other.data.get("how_to_reach"))}
            clash = next((v for vs in kept.values() for v in vs if v.casefold() in held), None)
            if clash is not None:
                raise HTTPException(
                    status_code=409, detail=said("routes.contact_clash", value=clash, name=other.data["full_name"])
                )
        return kept

    def create_person(body: PersonIn, address: str | None = None) -> str:
        """Add a person on the side the body names, the way the People screen adds one. An address is kept as their
        email, when the workspace has that kind of contact detail and no one on file has the address already."""
        if body.org:
            need("organization", body.org)
        given = _reach(body.how_to_reach) if body.how_to_reach else {}

        from engine import sides

        written, why = sides.person_write(
            store.read(), cfg, {"sides": body.sides} if body.sides else {"side": body.side} if body.side else {}
        )
        if why:
            raise HTTPException(status_code=409, detail=why)
        from engine.applier import contact_kind

        kind = contact_kind(cfg, "email")
        reach = (kind, " ".join(address.split())) if address and kind and "@" in address else None

        def do() -> str:
            with store.transaction() as tx:
                data = {**body.model_dump(exclude={"sides", "how_to_reach"}), "name_verified": True, **written}
                if given:
                    data["how_to_reach"] = given
                if (
                    reach
                    and "how_to_reach" not in data
                    and not any(
                        reach[1].lower() == str(v).strip().lower()
                        for p in tx.list("person")
                        for v in all_values(p.data.get("how_to_reach"))
                    )
                ):
                    data["how_to_reach"] = {reach[0]: [reach[1]]}
                return tx.create("person", data, _setup("person.add")).id

        return guard(do)

    @r.post("/people")
    def add_person(body: PersonIn) -> Created:
        new = create_person(body)
        changed()
        return Created(id=new)

    @r.post("/setup/people-add")
    def add_setup_person(body: SetupPersonIn) -> Created:
        """Add a person from the people step with the address their mail showed, kept as the way to reach them."""
        from engine import person_look

        # Someone the assistant offered, added as the offer names them: one change that adds them and answers the offer.
        offer = next(
            (
                o
                for o in person_look.waiting_offers_in(store.read())
                if body.address and o.data["address"].lower() == body.address.strip().lower()
            ),
            None,
        )
        plain = body.model_dump(
            exclude={"address", "full_name", "side", "sides"}, exclude_none=True, exclude_defaults=True
        )
        if offer is not None and not plain and " ".join(body.full_name.split()).lower() == offer.data["name"].lower():
            if body.side and body.sides:
                raise HTTPException(status_code=409, detail=said("routes.name_sides_or_side"))
            try:
                person_look.keep(store, cfg, offer.id, sides=body.sides, side=body.side)
            except (StoreError, ValueError) as err:
                raise HTTPException(status_code=409, detail=str(err)) from None
            changed()
            return Created(id=store.read().get("person_offer", offer.id).data["person"])
        new = create_person(PersonIn(**body.model_dump(exclude={"address"})), body.address)
        if body.address:
            person_look.settle(store, cfg, body.address, "kept", new)  # an offer for them is answered
        changed()
        return Created(id=new)

    @r.get("/setup/people-suggestions")
    def people_suggestions() -> PeopleSuggestionsView:
        """The people the assistant offers to add, read by its look at who the person deals with (`engine.person_look`):
        each with the reason, not on file yet. With none, where the look stands, so the step can say what happens next.
        Reads only; the rules of an address's shape decide nothing."""
        from engine import person_look

        now = current()
        offers = person_look.waiting_offers(store)[: now.ui.walkthrough.suggested_people]
        people = [
            PersonSuggestion(
                name=o.data["name"],
                address=o.data["address"],
                count=o.data["from_them"] + o.data["to_them"],
                why=o.data["why"],
            )
            for o in offers
        ]
        state = person_look.look_state(ws, store, now, datetime.now(UTC)) if not people else "looked"
        held = person_look.held_for_go(store) if state == "waiting" else None
        until = person_look.waiting_until(ws, store, now, datetime.now(UTC)) if state == "not_yet" else None
        return PeopleSuggestionsView(
            people=people,
            state=state,
            until=until.isoformat() if until else None,
            request=held.id if held else None,
            read_version=held.version if held else None,
            estimate_usd=held.data.get("estimate_usd") if held else None,
        )

    @r.post("/setup/people-suggestions/leave-out")
    def leave_out_suggested(body: PeopleLeaveOutIn) -> Ok:
        """Leave offered people out: each offer is marked left out and is never made again."""
        from engine import person_look

        left = [a for a in body.addresses if person_look.settle(store, cfg, a, "dismissed")]
        if left:
            changed()
        return Ok(ok=str(len(left)))

    def _paste_written(body: PeoplePasteIn) -> dict[str, Any]:
        from engine import sides

        written, _why = sides.person_write(
            store.read(), cfg, {"sides": body.sides} if body.sides else {"side": body.side} if body.side else {}
        )
        return written

    def _paste_target(body: PeoplePasteIn) -> set[str]:
        """The sides a pasted list goes on: what the preview and the save both read the lines against."""
        return set(_paste_written(body).get("sides") or [])

    @r.post("/setup/people-paste/preview")
    def paste_people_preview(body: PeoplePasteIn) -> PeoplePastePreview:
        """What a pasted list would add, so the person sees it before anything is added: each line that reads as a
        person (with how they relate and their address when the line gave them), whether they are on file already, and
        the lines that don't read as a person. Changes nothing."""
        from engine import people_suggestions

        found = people_suggestions.parse_list(body.text, people_suggestions.company_words_of(cfg))
        classes = people_suggestions.classify(store.read(), cfg, found.people, _paste_target(body))
        return PeoplePastePreview(
            people=[
                PeoplePasteEntry(
                    name=c.line.name,
                    relation=c.line.relation,
                    address=c.line.address,
                    kind=c.kind,
                    matches=[
                        PeoplePasteMatch(id=m.id, name=m.name, address=m.address, sides=m.sides) for m in c.matches
                    ],
                )
                for c in classes
            ],
            left_out=found.left_out,
        )

    @r.post("/setup/people-paste")
    def paste_people(body: PeoplePasteIn) -> PeoplePasteDone:
        """Add a pasted list of people, one per line (a name, or Name <address>, then how they relate when it says),
        each on the side given. What a line says about how they relate is kept as their relation on the personal side,
        or their part on a side of work. Each line is read as the preview read it (`people_suggestions.classify`): an
        address on file is skipped, a name alone someone on the side has waits for the person's answer, the rest are
        added; a line that doesn't read as a person is left out and said."""
        from engine import people_suggestions

        found = people_suggestions.parse_list(body.text, people_suggestions.company_words_of(cfg))
        written = _paste_written(body)
        personal = written.get("side") in (None, "personal")
        classes = people_suggestions.classify(store.read(), cfg, found.people, _paste_target(body))
        added: list[str] = []
        skipped: list[str] = []
        asked: list[str] = []
        for at, c in enumerate(classes):
            line = c.line
            how = {"relation": line.relation} if personal else {"role": line.relation}
            if c.kind == "on_file":
                skipped.append(line.name)
                continue
            if c.kind == "ask":
                answer = body.answers.get(str(at))
                if answer is None:
                    asked.append(line.name)
                    continue
                if answer == "same":
                    skipped.append(line.name)
                    continue
            try:
                create_person(
                    PersonIn(full_name=line.name, aliases=[], side=body.side, sides=body.sides, **how), line.address
                )
            except HTTPException as err:
                # An address someone already holds is refused (it says who they are): that line is skipped too.
                if err.status_code != 409:
                    raise
                skipped.append(line.name)
            else:
                added.append(line.name)
        if added:
            changed()
        return PeoplePasteDone(added=added, skipped=skipped, asked=asked, left_out=found.left_out)

    @r.post("/people/{pid}")
    def edit_person(pid: str, body: PersonPatch) -> Ok:
        """Change a person. Records refer to people by id, so a new name shows everywhere at once."""
        need("person", pid)
        changes = body.model_dump(exclude_unset=True)
        if changes.get("org"):
            need("organization", changes["org"])
        if "how_to_reach" in changes:
            changes["how_to_reach"] = _reach(changes["how_to_reach"] or {}, except_id=pid)
        if {"full_name", "first_name", "aliases"} & changes.keys():
            changes["name_verified"] = True  # the person wrote the spelling
        guard(lambda: _edit_on_screen(store, cfg, "person", pid, changes))
        changed()
        return Ok(ok=pid)

    @r.post("/people/{pid}/facts-side")
    def person_facts_side(pid: str, body: PersonFactsSide) -> Applied:
        """The person's answer to which side the role, organization, team, stance and reason they matter of someone on
        two or more sides are for (Today's line for it): one of that person's sides, or `all`. A change with Undo."""
        from engine.applier import apply_as_person

        need("person", pid)
        op = {"op": "person.facts_side", "id": pid, "side": body.side}
        cs_id = guard(lambda: apply_as_person(store, cfg, [op], "Said which side a person's details are for"))
        changed()
        return Applied(changeset=cs_id)

    @r.post("/people/{pid}/remove")
    def remove_person(pid: str) -> Ok:
        need("person", pid)
        if pid == cfg.workspace.user.person:
            raise HTTPException(status_code=409, detail=said("routes.cant_remove_you"))
        guard(lambda: _remove(store, "person", pid))
        changed()
        return Ok(ok=pid)

    @r.post("/records/person/{pid}/forget")
    def person_forget(pid: str, body: PersonForget) -> PersonForgotten:
        """Forget a person: their name becomes a marker, their details and earlier values are wiped from the database,
        the ledger and the export, the export's history is rebuilt, and nothing can bring them back. Their record stays,
        so what refers to them by id still holds. Refused when the record changed since it was read, when they were
        forgotten already, when they are the person this workspace is for, and when the export's history is copied
        elsewhere."""
        from engine.people_forget import forget_person

        need("person", pid)
        record = store.read().get("person", pid)
        if record.data.get("forgotten_on"):
            return PersonForgotten(refused="forgotten")
        if pid == cfg.workspace.user.person:
            return PersonForgotten(refused="you")
        if record.version != body.read_version:
            return PersonForgotten(refused="changed")
        from engine.redactions import rebuild_problem

        if (why := rebuild_problem(ws)) is not None:
            return PersonForgotten(refused="history", reason=why)
        cs_id = guard(
            lambda: forget_person(ws, store, cfg, pid, read_version=body.read_version, summary="Forgot a person")
        )
        changed()
        return PersonForgotten(changeset=cs_id)

    @r.get("/people/{pid}/removal")
    def person_removal(pid: str) -> PersonRemoval:
        """Whether this person was removed (their record is kept, so Restore brings them back) or isn't a record at
        all, and when they were removed."""
        from engine.record_page import display_name

        held = store.read().get("person", pid, include_deleted=True)
        if held is None or not held.deleted:
            return PersonRemoval(state="none")
        entries = store.read().ledger(kind="person", record_id=pid, op="person.remove")
        return PersonRemoval(
            state="removed",
            name=display_name(held.data) or None,
            removed_at=entries[-1]["at"] if entries else None,
        )

    @r.post("/people/{pid}/restore")
    def restore_person(pid: str) -> Ok:
        guard(lambda: _restore(store, "person", pid))
        changed()
        return Ok(ok=pid)

    @r.get("/teams")
    def teams() -> list[TeamView]:
        """The teams, by name, each with the people in it: those the team lists and those whose own record names it."""
        view = store.read()
        names = {p.id: p.data["full_name"].casefold() for p in view.list("person")}
        found = []
        for t in view.list("team"):
            ids = list(t.data.get("members") or [])
            ids += [p.id for p in view.list("person") if t.id in _teams_of(view, cfg, p.data) and p.id not in ids]
            ids = [i for i in ids if i in names]
            found.append(TeamView(id=t.id, name=t.data["name"], people=sorted(ids, key=lambda i: names[i])))
        return sorted(found, key=lambda t: t.name.casefold())

    def team_change(team_id: str, body: TeamMemberIn, put_on: bool) -> Applied:
        """Put a person on a team or take them off it, as one change with one Undo."""
        from engine.applier import apply_as_person

        view = store.read()
        team, person = view.get("team", team_id), view.get("person", body.person)
        if team is None or person is None:
            raise HTTPException(status_code=404, detail=said("routes.not_found"))
        members = [m for m in (team.data.get("members") or []) if m != person.id]
        ops: list[dict[str, Any]] = []
        if put_on:
            members.append(person.id)
        if members != list(team.data.get("members") or []):
            ops.append(
                {
                    "op": "record.edit",
                    "record": {"kind": "team", "id": team.id},
                    "fields": {"members": members},
                    "read_version": team.version,
                }
            )
        from engine import person_facts

        if not put_on and person.data.get("team") == team.id and not person_facts.memberships(person.data):
            ops.append(
                {
                    "op": "record.edit",
                    "record": {"kind": "person", "id": person.id},
                    "fields": {"team": None},
                    "read_version": person.version,
                }
            )
        if not put_on:
            # Taken off a team, they are off it on every side whose membership names it.
            ops.extend(
                {"op": "person.membership", "id": person.id, "side": m["side"], "fields": {"team": None}}
                for m in person_facts.memberships(person.data)
                if m.get("team") == team.id
            )
        if not ops:
            raise HTTPException(status_code=409, detail=said("routes.already_so"))
        cs_id = guard(lambda: apply_as_person(store, cfg, ops, "Changed who is on a team"))
        changed()
        return Applied(changeset=cs_id)

    @r.post("/teams/{team_id}/members/add")
    def team_add(team_id: str, body: TeamMemberIn) -> Applied:
        """Put a person on a team."""
        return team_change(team_id, body, True)

    @r.post("/teams/{team_id}/members/remove")
    def team_remove(team_id: str, body: TeamMemberIn) -> Applied:
        """Take a person off a team, whether the team lists them or their own record names it."""
        return team_change(team_id, body, False)

    def _side_or_404(view: Any, side: str) -> None:
        from engine import sides as side_rules

        if side not in side_rules.side_ids(view, cfg):
            raise HTTPException(status_code=404, detail=said("routes.not_found"))

    @r.get("/sides/{side}/holidays")
    def side_holidays(side: str) -> SideHolidays:
        """The holidays of the workspace's calendar as one side keeps them: each taken off or worked, and whether that
        is the person's own choice for the side or follows the calendar. Personal keeps the calendar as it is."""
        from engine import days_off
        from engine import sides as side_rules

        view = store.read()
        _side_or_404(view, side)
        record = view.get("project", side)
        personal = side == side_rules.personal_project(view, cfg)
        found = days_off.side_holidays(cfg, None if personal else record.data)
        return SideHolidays(
            side=side,
            personal=personal,
            calendar=days_off.workspace_calendar(cfg),
            holidays=[SideHolidayView(name=h.name, label=h.label, observed=h.observed, chosen=h.chosen) for h in found],
            read_version=record.version,
        )

    @r.post("/sides/{side}/holidays/{name}")
    def side_holiday_set(side: str, name: str, body: SideHolidayIn) -> Applied:
        """Choose whether a work side takes one holiday off, or let it follow the workspace's calendar again. One
        change to the side's record, one Undo; Personal keeps the calendar."""
        from engine import days_off
        from engine import sides as side_rules
        from engine.applier import apply_as_person

        view = store.read()
        _side_or_404(view, side)
        if side == side_rules.personal_project(view, cfg):
            raise HTTPException(status_code=409, detail=said("routes.personal_keeps_holidays"))
        if name not in {h.names[0] for h in days_off.side_calendar(cfg, None) if h.names}:
            raise HTTPException(status_code=404, detail=said("routes.holiday_not_there"))
        record = view.get("project", side)
        chosen = dict(record.data.get("holidays") or {})
        if body.observed is None:
            chosen.pop(name, None)
        else:
            chosen[name] = body.observed
        if chosen == (record.data.get("holidays") or {}):
            raise HTTPException(status_code=409, detail=said("routes.already_so"))
        op = {
            "op": "record.edit",
            "record": {"kind": "project", "id": side},
            "fields": {"holidays": chosen},
            "read_version": body.read_version,
        }
        cs_id = guard(lambda: apply_as_person(store, cfg, [op], "Changed a side's holidays"))
        changed()
        return Applied(changeset=cs_id)

    @r.get("/sides/{side}/people")
    def side_people(side: str) -> SidePeople:
        """The people on one side, each as that side sees them (design 6.34): their name, and that side's roles,
        stance, organization, team and why they matter, never another side's. Also the saved people not on it yet."""
        from engine import people_memory, person_facts
        from engine.today import zone

        def _iso(day: Any) -> str | None:
            return day.isoformat() if day is not None else None

        view = store.read()
        _side_or_404(view, side)
        orgs = {o.id: o.data.get("name") for o in view.list("organization")}
        teams = {t.id: t.data.get("name") for t in view.list("team")}
        today = worker.now().astimezone(zone(cfg)).date()
        on: list[SidePerson] = []
        addable: list[SidePersonOption] = []
        for p in view.list("person"):
            d = p.data
            if d.get("forgotten_on") or p.id == cfg.workspace.user.person:
                continue
            member = person_facts.membership_of(d, side)
            if member is None and side not in (d.get("sides") or []):
                addable.append(SidePersonOption(id=p.id, name=d["full_name"]))
                continue
            seen = person_facts.on_side(d, side)
            on.append(
                SidePerson(
                    id=p.id,
                    name=d["full_name"],
                    roles=[RoleIO(**r) for r in (member or {}).get("roles") or []],
                    stance=seen.get("stance"),
                    org=seen.get("org"),
                    org_name=orgs.get(seen.get("org") or ""),
                    team=seen.get("team"),
                    team_name=teams.get(seen.get("team") or ""),
                    why_they_matter=seen.get("why_they_matter"),
                    track_only=bool(seen.get("track_only")),
                    since=str((member or {}).get("since")) if (member or {}).get("since") else None,
                    dates=[
                        ImportantDateView(**d, next_on=_iso(people_memory.next_on(d["month"], d["day"], today)))
                        for d in seen.get("dates") or []
                    ],
                )
            )
        on.sort(key=lambda x: x.name.casefold())
        addable.sort(key=lambda x: x.name.casefold())
        from engine import sides as side_rules

        personal = side == side_rules.personal_project(view, cfg)
        return SidePeople(side=side, personal=personal, people=on, addable=addable)

    @r.get("/people/{pid}/memberships")
    def person_memberships(pid: str) -> PersonMemberships:
        """Every side a person is on, Personal first, each with that side's membership, for the person's own page: the
        person sees all of their own relationships, one section per side. Only the Personal section carries dates."""
        from engine import sides as side_rules

        view = store.read()
        found = view.get("person", pid)
        if found is None:
            raise HTTPException(status_code=404, detail=said("routes.not_found"))
        out = []
        held = side_rules.person_sides(view, cfg, found.data)
        for side, name in side_rules.side_names(view, cfg).items():
            if side not in held:
                continue
            listed = side_people(side)
            member = next((x for x in listed.people if x.id == pid), None)
            if member is not None:
                out.append(PersonMembershipView(side=side, side_name=name, person=member))
        return PersonMemberships(person=pid, sides=out)

    @r.post("/sides/{side}/people")
    def side_people_add(side: str, body: MembershipJoinIn) -> Applied:
        """Add someone already saved to a side, with what they are there. One change, one Undo."""
        from engine.applier import apply_as_person

        _side_or_404(store.read(), side)
        fields = body.fields.model_dump(mode="json", exclude_none=True)
        op = {"op": "person.join", "id": body.person, "side": side, "fields": fields}
        cs_id = guard(lambda: apply_as_person(store, cfg, [op], "Added someone to a side"))
        changed()
        return Applied(changeset=cs_id)

    @r.post("/sides/{side}/people/{pid}")
    def side_people_edit(side: str, pid: str, body: MembershipFields) -> Applied:
        """Change what someone is on a side: only the fields sent change, and no other side's. One change, one Undo."""
        from engine.applier import apply_as_person

        _side_or_404(store.read(), side)
        fields = body.model_dump(mode="json", exclude_unset=True)
        if not fields:
            raise HTTPException(status_code=409, detail=said("routes.already_so"))
        op = {"op": "person.membership", "id": pid, "side": side, "fields": fields}
        cs_id = guard(lambda: apply_as_person(store, cfg, [op], "Changed what someone is on a side"))
        changed()
        return Applied(changeset=cs_id)

    @r.post("/sides/{side}/people/{pid}/remove")
    def side_people_remove(side: str, pid: str) -> Applied:
        """Take someone off a side. Their record stays, and what the side holds that names them keeps naming them."""
        from engine.applier import apply_as_person

        _side_or_404(store.read(), side)
        op = {"op": "person.leave", "id": pid, "side": side}
        cs_id = guard(lambda: apply_as_person(store, cfg, [op], "Took someone off a side"))
        changed()
        return Applied(changeset=cs_id)

    @r.get("/organizations")
    def organizations() -> list[OrganizationView]:
        """The organizations people work for, by name."""
        from engine import sides

        view = store.read()
        own = {s.organization: s for s in sides.side_list(view, cfg) if s.organization}
        by_side = {s.project: s.organization for s in own.values()}
        count: dict[str, int] = {}
        for p in view.list("person"):
            # A person works for an organization they name; a business is also its people: those on its side.
            held = sides.person_sides(view, cfg, p.data)
            counted = {o for s in [*held, None] if (o := person_facts.value(p.data, "org", s))}
            counted |= {by_side[side] for side in held if side in by_side}
            for org_id in counted:
                count[org_id] = count.get(org_id, 0) + 1
        found = [
            OrganizationView(
                id=o.id,
                name=o.data["name"],
                aliases=o.data.get("aliases", []),
                notes=o.data.get("notes"),
                people=count.get(o.id, 0),
                side=own[o.id].project if o.id in own else None,
                side_kind=own[o.id].kind if o.id in own else None,
            )
            for o in view.list("organization")
        ]
        return sorted(found, key=lambda o: o.name.casefold())

    @r.post("/organizations")
    def add_organization(body: OrganizationIn) -> Created:
        from engine import sides as sides_module

        if body.side is not None and not sides_module.is_side(store.read(), cfg, body.side):
            raise HTTPException(status_code=409, detail=said("routes.not_a_side"))
        if not body.distinct and (why := _org_name_problem(body.name, body.side)) is not None:
            raise HTTPException(status_code=409, detail=why, headers={"X-Cockpit-Needs": "same-name"})

        def do() -> str:
            with store.transaction() as tx:
                data = body.model_dump(exclude={"distinct"}, exclude_none=True)
                return tx.create("organization", data, _setup("organization.add")).id

        new = guard(do)
        changed()
        return Created(id=new)

    @r.post("/organizations/{oid}")
    def edit_organization(oid: str, body: OrganizationPatch) -> Ok:
        """Rename or change an organization. People refer to it by id, so a new name shows everywhere at once."""
        need("organization", oid)
        changes = body.model_dump(exclude_unset=True)
        distinct = changes.pop("distinct", False)
        mine = org_names.sides_of(store.read(), cfg, store.read().get("organization", oid))
        was = " ".join(store.read().get("organization", oid).data["name"].split()).casefold()
        renamed = changes.get("name") and " ".join(changes["name"].split()).casefold() != was
        if renamed and not distinct:
            side = next(iter(mine)) if len(mine) == 1 else None
            if (why := _org_name_problem(changes["name"], side, except_id=oid)) is not None:
                raise HTTPException(status_code=409, detail=why, headers={"X-Cockpit-Needs": "same-name"})
        guard(lambda: _edit_on_screen(store, cfg, "organization", oid, changes))
        changed()
        return Ok(ok=oid)

    @r.post("/organizations/{oid}/remove")
    def remove_organization(oid: str) -> Ok:
        need("organization", oid)
        guard(lambda: _remove(store, "organization", oid))
        changed()
        return Ok(ok=oid)

    @r.post("/organizations/{oid}/restore")
    def restore_organization(oid: str) -> Ok:
        guard(lambda: _restore(store, "organization", oid))
        changed()
        return Ok(ok=oid)

    @r.get("/projects")
    def projects() -> list[ProjectView]:
        from engine import sides
        from engine.lists import describe, status_rank
        from engine.local_day import zone_of
        from engine.projects import language_for, spent_by_project
        from engine.record_page import counts
        from engine.scope import role_of

        names = People(store, cfg)
        view = store.read()
        seen = counts(view, zone_of(cfg))["projects"]
        done = cfg.workspace.project.completed_status.strip().casefold()
        listed = view.list("project")  # once: a project added while this runs must not be in one list and not another
        meant = {p.id: describe(view, "project-status", p.data.get("status")) for p in listed}
        groups = set(sides.side_ids(view, cfg))
        spent = spent_by_project(store)
        from engine import project_health
        from engine.open_items import open_actions as _open_actions

        today = datetime.now(zone_of(cfg)).date()
        late: dict[str, int] = {}
        for row in _open_actions(store, cfg, today, light=True):
            if row.state == "overdue" and row.project:
                late[row.project] = late.get(row.project, 0) + 1
        health = {
            p.id: project_health.read(
                meaning=meant[p.id].meaning,
                overdue=late.get(p.id, 0),
                last_change=seen.get(p.id, {}).get("last_change"),
                target=str(p.data["target"]) if p.data.get("target") else None,
                today=today,
                quiet_after_weeks=cfg.workspace.project.quiet_weeks,
            )
            for p in listed
        }
        return [
            ProjectView(
                side=p.id in groups,
                parent=p.data.get("parent"),
                language=language_for(view, cfg.workspace.language, p),
                language_own=bool(p.data.get("language")),
                role=role_of(view, p.id, names.pm),
                content_levels=p.data.get("content_levels") or [],
                budget_usd=p.data.get("budget_usd"),
                spent_usd=round(spent.get(p.id, 0.0), 4),
                id=p.id,
                name=p.data["name"],
                aliases=p.data.get("aliases") or [],
                group=p.data.get("group"),
                status=p.data.get("status"),
                phase=p.data.get("phase"),
                priority=p.data.get("priority"),
                target=str(p.data["target"]) if p.data.get("target") else None,
                owner=p.data.get("owner"),
                owner_name=names.name(p.data["owner"]) if p.data.get("owner") else None,
                summary=p.data.get("summary"),
                completed=meant[p.id].meaning == "done"
                or (bool(done) and (p.data.get("status") or "").strip().casefold() == done),
                status_tone=meant[p.id].tone,
                status_meaning=meant[p.id].meaning,
                status_rank=status_rank(view, "project-status", p.data.get("status")),
                no_end=sides.has_no_end(view, cfg, p.id),
                overdue_actions=health[p.id].overdue,
                quiet_weeks=health[p.id].quiet_weeks
                if (health[p.id].quiet_weeks or 0) >= cfg.workspace.project.quiet_weeks
                else None,
                target_passed=health[p.id].target_passed,
                status_disagrees=health[p.id].disagrees,
                **seen.get(p.id, {}),
            )
            for p in listed
        ]

    def _project_fields(changes: dict, prj: str | None = None) -> None:
        """Refuse a parent that would put a project inside itself, and content levels the AI settings don't have."""
        from engine.applier import parent_problem

        if changes.get("parent"):
            why = parent_problem(store.read(), prj, changes["parent"])
            if why:
                raise HTTPException(status_code=409, detail=why)
        from engine import sides

        why = sides.side_field_problem(store.read(), cfg, prj, changes) or sides.no_target_problem(
            store.read(), cfg, prj, changes
        )
        if why:
            raise HTTPException(status_code=409, detail=why)
        unknown = sorted(set(changes.get("content_levels") or []) - set(cfg.ai.content_levels))
        if unknown:
            detail = said("routes.not_a_content_level", levels=", ".join(unknown))
            raise HTTPException(status_code=409, detail=detail)

    @r.post("/projects")
    def add_project(body: ProjectIn) -> Created:
        from engine.project_names import project_name_problem

        if (why := project_name_problem(store.read(), cfg, body.name, body.parent)) is not None:
            raise HTTPException(
                status_code=409, detail=said("routes.problem_sentence", first=why[0].upper(), rest=why[1:])
            )
        if body.owner:
            need("person", body.owner)
        _project_fields(body.model_dump())

        def do() -> str:
            with store.transaction() as tx:
                return tx.create("project", body.model_dump(exclude_none=True), _setup("project.add")).id

        new = guard(do)
        changed()
        return Created(id=new)

    @r.post("/projects/{prj}")
    def edit_project(prj: str, body: ProjectPatch) -> Ok:
        need("project", prj)
        changes = body.model_dump(exclude_unset=True)
        from engine.project_names import changed_problem

        if (why := changed_problem(store.read(), cfg, prj, changes)) is not None:
            raise HTTPException(
                status_code=409, detail=said("routes.problem_sentence", first=why[0].upper(), rest=why[1:])
            )
        if changes.get("owner"):
            need("person", changes["owner"])
        _project_fields(changes, prj)
        guard(lambda: _edit_on_screen(store, cfg, "project", prj, changes))
        changed()
        return Ok(ok=prj)

    @r.post("/projects/{prj}/role")
    def set_project_role(prj: str, body: ProjectRoleIn) -> Applied:
        """The person's own part in a project, with Undo."""
        from engine import sides
        from engine.applier import apply_as_person

        need("project", prj)
        if sides.is_side(store.read(), cfg, prj):
            raise HTTPException(status_code=409, detail=sides.SIDE_IS_SETTINGS)
        person = cfg.workspace.user.person
        if person is None:
            raise HTTPException(status_code=409, detail=said("routes.say_who_you_are"))
        op = {"op": "project.role", "project": prj, "person": person, "role": body.role}
        cs_id = guard(lambda: apply_as_person(store, cfg, [op], "Set a role on screen"))
        changed()
        return Applied(changeset=cs_id)

    @r.post("/projects/{prj}/remove")
    def remove_project(prj: str) -> Ok:
        from engine import sides

        need("project", prj)
        if sides.is_side(store.read(), cfg, prj):
            raise HTTPException(status_code=409, detail=sides.SIDE_IS_SETTINGS)
        guard(lambda: _remove(store, "project", prj))
        changed()
        return Ok(ok=prj)

    @r.post("/projects/{prj}/restore")
    def restore_project(prj: str) -> Ok:
        guard(lambda: _restore(store, "project", prj))
        changed()
        return Ok(ok=prj)

    @r.post("/backup")
    def backup_now() -> Status:
        run_backup(ws, cfg)
        backup_module.run_local(ws, cfg.storage.backups)
        changed()
        return status()

    @r.post("/backup/place/{answer}")
    def backup_place_answer(answer: str) -> Ok:
        """The person says whether this workspace, opened at a new place, was moved (its id and copies carry on) or
        copied (it takes its own id). Nothing is copied from the new place until this is said."""
        try:
            backup_module.answer_place(ws, answer)
        except StoreError as err:
            raise HTTPException(status_code=409, detail=str(err)) from None
        changed()
        return Ok(ok=answer)

    @r.post("/backup/place-undo")
    def backup_place_undo() -> Ok:
        """Take the answer about a new place back, until the next copy is made."""
        try:
            backup_module.undo_place_answer(ws)
        except StoreError as err:
            raise HTTPException(status_code=409, detail=str(err)) from None
        changed()
        return Ok(ok="undone")

    def pending_restore() -> PendingRestoreView | None:
        found = restore_in_app.pending(ws)
        if found is None:
            return None
        return PendingRestoreView(made_at=found.made_at, kind=found.kind, records=found.records, note=found.note)

    @r.get("/backups")
    def backups() -> BackupsView:
        """Where backups go and how they stand: the places with how each last went, the newest dated copies found in
        them, whether backups run on their own (the setting is on and there is a place to put them), and a restore
        waiting for the next start."""
        found = backup_module.overview(ws, cfg)
        b = found.state
        return BackupsView(
            state=backup_status(b),
            message=b.message,
            targets=[BackupTargetView(**vars(t)) for t in found.targets],
            copies=[BackupCopyView(**vars(c)) for c in found.copies],
            schedule=found.schedule,
            switch=found.switch,
            local_path=found.local_path,
            local_last_success=found.local_last_success,
            local_last_error=found.local_last_error,
            pending=pending_restore(),
            restore_blocked=restore_in_app.blocked(cfg),
        )

    def restore_staged(stage: Any) -> RestoreStaged:
        """Stage a restore (`stage` makes it) and ask for the restart that swaps it in: nothing in the workspace
        changes until then. A copy that can't be restored (a wrong key, a damaged copy) is refused with the reason
        and nothing is left."""
        if why := restore_in_app.blocked(cfg):
            raise HTTPException(status_code=409, detail=why)
        try:
            found = stage()
        except restore_in_app.KeyNeeded as err:
            raise HTTPException(status_code=409, detail=str(err), headers={"X-Cockpit-Needs": "key"}) from None
        except restore_in_app.RestoreError as err:
            raise HTTPException(status_code=409, detail=str(err)) from None
        worker.restore_staged()
        return RestoreStaged(
            pending=PendingRestoreView(made_at=found.made_at, kind=found.kind, records=found.records, note=found.note),
            can_restart=worker.can_restart,
        )

    @r.post("/backups/restore")
    def backup_restore(body: RestoreCopyIn) -> RestoreStaged:
        """Make the workspace ready to go back to how it was in one of the copies the Backups page lists. Nothing is
        replaced now: the swap is made at the next start, which the person chooses, and what the workspace holds then
        is set aside (never deleted) so it can be put back. An encrypted copy needs its key."""
        wanted = Path(body.path).expanduser().resolve()
        copy = next(
            (c for c in backup_module.overview(ws, cfg, limit=10**6).copies if Path(c.path).resolve() == wanted), None
        )
        if copy is None:
            raise HTTPException(status_code=404, detail=said("routes.copy_not_in_backup_place"))
        return restore_staged(lambda: restore_in_app.stage(ws, wanted, body.key, made_at=copy.made_at))

    @r.post("/backups/restore/cancel")
    def backup_restore_cancel() -> Ok:
        """Cancel the restore waiting for the next start; the workspace was never changed."""
        restore_in_app.cancel(ws)
        worker.restore_cancelled()
        return Ok(ok="restore")

    @r.post("/restore/put-back")
    def restore_put_back() -> RestoreStaged:
        """Make the workspace ready to go back to how it was before the last restore, from the files that restore set
        aside. It is staged and swapped in the same way, at the next start."""
        return restore_staged(lambda: restore_in_app.stage_put_back(ws))

    @r.post("/restore/dismiss")
    def restore_dismiss() -> Ok:
        """Take the line about the last restore off Today."""
        restore_in_app.dismiss(ws)
        changed()
        return Ok(ok="restore")

    @r.get("/events")
    async def stream() -> StreamingResponse:
        async def gen() -> Any:
            # Each change says which kinds of records were written since the last one, so the screen refreshes only
            # what they affect; a change with none (a setting, a source's status) refreshes everything.
            seen = events.version
            position = store.read().ledger_position()
            yield f"event: hello\ndata: {seen}\n\n"
            while not events.closed:
                seen_now = await asyncio.to_thread(events.wait, seen, 15.0)
                if events.closed:
                    break
                if seen_now != seen:
                    touched = events.touched_since(seen)
                    seen = seen_now
                    before = position
                    position, kinds = store.read().changed_kinds(position)
                    news: dict[str, Any] = {"version": seen, "kinds": kinds, "position": position}
                    if touched is not None:
                        # Only these screens read again beside the ones the kinds name (a change that wrote no record).
                        news["families"] = sorted(touched)
                    # A change to a request of the week ahead's own kind reaches the card, which no other request does;
                    # a put-off reaches Follow-ups and the people views, which no other signal does.
                    more = [
                        *week_ahead.touched_families(store, before, kinds),
                        *deferral.touched_families(store, before, kinds),
                    ]
                    if more:
                        news["families"] = sorted({*news.get("families", []), *more})
                    yield f"event: changed\ndata: {json.dumps(news)}\n\n"
                else:
                    yield ": keep-alive\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    return r


def _arrived_view(store: Store, cfg: Config, arrived: Any) -> ArrivedView:
    """A message of Today's Came in with the sides its source serves."""
    from engine import sides

    return ArrivedView(**vars(arrived), sides=sides.watch_source_sides(store.read(), cfg, arrived.source))


def _added_text(before: Any, after: Any) -> str:
    """What an edit added to a text: the part after the old text when the edit kept it, else the whole new text."""
    old = str(before or "").strip()
    new = str(after or "").strip()
    return new[len(old) :].strip() if old and new.startswith(old) else new


def _setup(op: str) -> WriteContext:
    return WriteContext(actor="pm", trust="trusted", op=op)


def _edit_on_screen(store: Store, cfg: Config, kind: str, record_id: str, changes: dict[str, Any]) -> None:
    """The person's edit of a core record on screen, as a `record.edit` op through the applier, so the checks and
    every running plugin's validators on that op see it like any other edit."""
    from engine.applier import apply_as_person
    from engine.people_forget import forgotten_problem

    if not changes:
        return
    current = _existing(store.read(), kind, record_id)
    if (why := forgotten_problem(store.read(), kind, record_id)) is not None:
        raise StoreError(why)  # refused before anything is written, so the attempted values are kept nowhere
    op = {
        "op": "record.edit",
        "record": {"kind": kind, "id": record_id},
        "fields": changes,
        "read_version": current.version,
    }
    apply_as_person(store, cfg, [op], "Changed on screen")


def _counted(using: list[tuple[str, str]], store: Store) -> str:
    """The records that still refer to one, counted by kind in words ("3 projects and 1 note")."""
    from collections import Counter

    from engine.records import kind_label

    parts = []
    for kind, n in sorted(Counter(k for k, _ in using).items()):
        label = kind_label(store.plugins.records.get(kind), kind)
        if n != 1:
            label = label[:-1] + "ies" if label.endswith("y") and label[-2:-1] not in "aeiou" else label + "s"
        parts.append(f"{n} {label}")
    return " and ".join(parts) if len(parts) < 3 else ", ".join(parts[:-1]) + " and " + parts[-1]


def _remove(store: Store, kind: str, record_id: str) -> None:
    """Remove a record nothing refers to; otherwise say what still does."""
    with store.transaction() as tx:
        cur = _existing(tx, kind, record_id)
        using = referrers(tx, kind, record_id)
        if using:
            hint = " Mark them as left instead." if kind == "person" else " Move or remove them first."
            raise ValueError(f"It can't be removed while {_counted(using, store)} still use it.{hint}")
        tx.delete(kind, record_id, _setup(f"{kind}.remove"), read_version=cur.version)


def _restore(store: Store, kind: str, record_id: str) -> None:
    with store.transaction() as tx:
        cur = tx.get(kind, record_id, include_deleted=True)
        if cur is None:
            raise KeyError(f"{kind} {record_id} doesn't exist")
        tx.undelete(kind, record_id, _setup(f"{kind}.restore"), read_version=cur.version)


def _existing(tx: Any, kind: str, record_id: str) -> Any:
    rec = tx.get(kind, record_id)
    if rec is None:
        raise StoreError(f"{kind} {record_id} doesn't exist")
    return rec


def _account_name(cfg: Config, account: str | None) -> str | None:
    """An AI account by the name the person gave it (its label, else its id); None when there is none."""
    if not account:
        return None
    found = cfg.ai.providers.get(account)
    return (found.label if found is not None and found.label else account) or None


def _cause_view(request: dict[str, Any], view: Any = None, cfg: Config | None = None) -> StopCauseView | None:
    """A stopped request's cause for the screen: for a data level, the account the tier would use first and why the
    material counts as that level (the same reason the form before it gives)."""
    cause = request.get("cause")
    if not cause or request.get("state") not in ("needs_you", "failed"):
        return None
    # The causes the screen has one action for; the others (paused, retry, no AI account) are told by the line itself.
    if cause.get("kind") not in ("data_level", "no_person"):
        return None
    accounts = cause.get("accounts") or []
    because = side_name = None
    if cause["kind"] == "data_level" and cause.get("level") and view is not None and cfg is not None:
        because, side_name = provenance.why_level(
            view,
            cfg,
            cause["level"],
            chosen=request.get("sensitivity"),
            sides=(request.get("provenance") or {}).get("sides") or (),
            about_record=bool(request.get("about")),
        )
    return StopCauseView(
        kind=cause["kind"],
        level=cause.get("level"),
        account=accounts[0].partition("/")[0] if accounts else None,
        because=because,  # type: ignore[arg-type]
        side_name=side_name,
    )


def _title_view(title: Any, people: People) -> ItemTitle | None:
    if title is None:
        return None
    return ItemTitle(
        kind=title.kind,
        person=title.person,
        person_name=people.name(title.person) if title.person else None,
        sender=title.sender,
        topic=title.topic,
        task=title.task,
        subject=title.subject or None,
    )


def _ask(store: Store, people: People, qid: str | None, cfg: Config | None = None) -> Ask | None:
    q = store.read().get("question", qid) if qid else None
    if q is None:
        return None
    resolves = q.data.get("resolves") or {}
    about = resolves.get("kind") if resolves.get("kind") in ("held-op", "owner") else "other"
    suggestion = None
    if about == "owner" and cfg is not None:
        found = suggest_owner(store.read(), cfg, resolves.get("action", ""))
        suggestion = OwnerSuggestionView(**found.shown(people)) if found is not None else None
    return Ask(
        id=q.id,
        status=q.data["status"],
        about=about,
        name=resolves.get("name"),
        options=[Option(id=pid, name=people.name(pid)) for pid in q.data.get("options", [])],
        suggestion=suggestion,
    )


def _named(people: People, who: str | None) -> str | None:
    """A person an op gives by name or id, as their name; what names no one known person stays as written."""
    if not who:
        return who
    found = people.resolve(who)
    return people.name(found.person) if found.status == "ok" and found.person else who


def _shown_value(store: Store, value: Any) -> Any:
    """A value an op sets, with an id replaced by the name of the record it is (ids are never shown)."""
    from engine.learn import kind_of_id
    from engine.record_page import display_name

    kind = kind_of_id(store.plugins.records, value) if isinstance(value, str) else None
    target = store.read().get(kind, value, include_deleted=True) if kind else None
    return display_name(target.data) or value if target is not None else value


def _side_name(store: Store, cfg: Config | None, project_id: str | None) -> str | None:
    """The side's name when an item is filed directly on a side (design 6.32), else none."""
    from engine import sides

    return sides.side_name_of(store.read(), cfg, project_id) if cfg is not None else None


def _fold_own_edits(items: list[ChangeItem], edited: dict[str, tuple[str, str]], here: Any) -> list[ChangeItem]:
    """The person's own edits of one item on one day as one row (the newest edit, which keeps every one of them in
    `edits`); every other change stays a row of its own, in its place. `items` are newest first."""
    heads: dict[tuple[date, str, str], ChangeItem] = {}
    rows: list[ChangeItem] = []
    for item in items:
        target = edited.get(item.id)
        if target is None:
            rows.append(item)
            continue
        key = (own_edits.day_of(item.created_at, here), *target)
        head = heads.get(key)
        if head is None:
            heads[key] = head = item
            rows.append(item)
        else:
            if not head.edits:
                head.edits = [head.model_copy()]
            head.edits.append(item)
            if target == own_edits.ADDED_PEOPLE:
                head.fold = "people_added"
            else:
                head.edited = (head.changeset.ops[0].title if head.changeset and head.changeset.ops else None) or None
    return rows


#: The kinds of record a change's item can be about, read together for every row of the list.
_ITEM_RECORD_KINDS = frozenset(
    {"action", "question", "fact", "event", "note", "person", "project", "text_version", "file"}
)


def _op_view(
    o: dict[str, Any],
    store: Store,
    people: People,
    projects: dict[str, str],
    cfg: Config | None = None,
    to_send: set[str] | None = None,
    written: dict[int, list[dict[str, Any]]] | None = None,
    request: str | None = None,
    slim: bool = False,
) -> OpView:
    """One item of a change for the screens. With `slim`, only what a list row says about it (what it is, its state, its
    title and the question it waits on); the rest is read when the change is opened (`GET /api/changes/{id}`)."""
    op = o["op"]
    record = None
    for ref in o.get("records", []):
        rec = store.read().get(ref["kind"], ref["id"], include_deleted=True)
        if rec is not None and ref["kind"] in ("action", "question", "fact", "event", "note", "person", "project"):
            record = (ref["kind"], rec)
            break
    if record is None and op["op"] in ENDING_NAMES:
        # An ending that waits for the person has made nothing yet, so it is about the action it would end.
        rec = store.read().get("action", op.get("id", ""))
        record = ("action", rec) if rec is not None else None
    title = o.get("label") or op.get("text") or op.get("title") or op.get("answer") or op.get("full_name") or ""
    if op["op"] == "answer":
        title = op["text"]  # the whole answer is what the person reads, not its one-line label
    if op["op"] == "note" and record is not None and record[0] == "note" and not o.get("label"):
        # A note reads as it stands now (a note stored before the title rule was re-titled on its record, never in the
        # change that made it).
        title = record[1].data.get("text") or title
    if record:
        d = record[1].data
        title = d.get("text") or d.get("title") or d.get("full_name") or d.get("name") or title
    if slim:
        return OpView(
            index=o["index"],
            op=op["op"],
            status=o["status"],
            reason=None,
            group=o["group"],
            answer_group=o.get("answer_group"),
            title=title,
            meta=OpMeta(),
            record={"kind": record[0], "id": record[1].id} if record else None,
            ask=_ask(store, people, o.get("question"), cfg),
        )
    meta: dict[str, Any] = {}
    if record:
        kind, rec = record
        d = rec.data
        if kind == "action":
            meta["owners"] = [people.owner(x, d) for x in d.get("owners", [])]
            meta["due"] = d.get("due")
            meta["project"] = projects.get(d.get("project"))
            meta["side_name"] = _side_name(store, cfg, d.get("project"))
            meta["action_status"] = d.get("status")
            meta["to_send"] = rec.id in (to_send or ())
        if kind == "question":
            meta["to"] = people.name(d.get("to"))
        if kind == "note":
            meta["project"] = projects.get(d.get("project"))
            meta["side_name"] = _side_name(store, cfg, d.get("project"))
        if kind == "fact" and d.get("basis") == "said" and d.get("said_by"):
            meta["said_by"] = people.name(d["said_by"])
            meta["as_of"] = str(d["as_of"]) if d.get("as_of") else None
    elif op["op"] == "fact" and op.get("basis") == "said" and op.get("said_by"):
        meta["said_by"] = _named(people, op["said_by"])
        meta["as_of"] = str(op["as_of"]) if op.get("as_of") else None
    elif op["op"] == "action.add":
        meta["owners"] = [_named(people, who) for who in op.get("owners", [])]
        meta["due"] = op.get("due")
        if cfg is not None:
            meta["to_send"] = any(
                who != people.pm
                and stance_of(store.read(), cfg.steward, who, person_facts.side_of(store.read(), op))
                not in UNTOLD_STANCES
                for who in op.get("owners", [])
            )
    elif op["op"] == "question.add":
        meta["to"] = _named(people, op.get("to"))
    elif op["op"] == "note":
        meta["project"] = projects.get(op.get("project"))
        meta["side_name"] = _side_name(store, cfg, op.get("project"))
    if op["op"] == "record.set":
        meta["field"] = op["field"]
        meta["value"] = _shown_value(store, op["value"])
    if op["op"] == "project.add":
        meta["name"] = op["name"]
        if op.get("link") and cfg is not None:
            from engine.projects import source_for_link

            if source_for_link(cfg, op["link"]) is None:
                meta["note"] = cfg.language.messages.link_not_read
    if op["op"] == "project.role":
        meta["role"] = op["role"]
    if op["op"] == "person.stance":
        meta["stance"] = op["stance"]
    if written is not None and o["status"] in ("applied", "undone"):
        _previous_value(store, written.get(o["index"], []), meta)
    evidence = op.get("evidence")
    asked = None
    if o["status"] == "held" and not o.get("question"):
        asked = held_ask.describe(
            store.read(),
            people,
            op,
            reporter=o.get("reporter"),
            choice=any(p.get("check") == endings.CHOICE_CHECK for p in o.get("problems") or []),
            cfg=cfg,
            contradiction=rule_contradiction.is_held_for(o),
            organization=o.get("asks"),
            reason=o.get("reason"),
            request=request,
        )
    return OpView(
        index=o["index"],
        op=op["op"],
        status=o["status"],
        reason=held_ask.reason_of(o) if asked else o.get("reason"),
        held=asked,
        group=o["group"],
        answer_group=o.get("answer_group"),
        title=title,
        meta=meta,
        evidence={"quote": evidence["quote"]} if evidence else None,
        record={"kind": record[0], "id": record[1].id} if record else None,
        ask=_ask(store, people, o.get("question"), cfg),
        read_back=o.get("read_back"),
    )


def _written_by_op(entries: list[dict[str, Any]]) -> dict[int, list[dict[str, Any]]]:
    """A change's ledger entries (read once, the reader Undo uses) grouped by the index of the op that wrote them."""
    found: dict[int, list[dict[str, Any]]] = {}
    for e in entries:
        index = e["op"].rpartition("#")[2]
        if index.isdigit():
            found.setdefault(int(index), []).append(e)
    return found


def _previous_value(store: Store, entries: list[dict[str, Any]], meta: dict[str, Any]) -> None:
    """Puts what the op's field held before it into `meta`, from the ledger entries the applier wrote for the op: the
    first entry that changed a field and had something there."""
    for e in entries:
        if not e.get("field"):
            continue
        before = e.get("before")
        if before in (None, "", [], {}) or before == e.get("after"):
            continue
        meta["before"] = _shown_value(store, before)
        meta["after"] = _shown_value(store, e.get("after"))
        if e["field"] != meta.get("field"):
            meta["before_field"] = e["field"]
        return


def _nudge_view(
    n: Any,
    withheld: str | None = None,
    mention: str | None = None,
    uses_sides: list[Any] | None = None,
    uses_unknown: bool = False,
    basis: str | None = None,
) -> NudgeView:
    return NudgeView(
        copy_basis=basis,
        uses_sides=uses_sides or [],
        uses_unknown_side=uses_unknown or None,
        text="" if withheld else n.text,
        withheld=withheld,
        mention=mention,
        round=n.round,
        question_ids=n.question_ids,
        action_ids=n.action_ids,
        left_out=[LeftOutView(**vars(x)) for x in n.left_out],
    )


def _told_names(store: Any, cfg: Any, people: People, action_id: str) -> list[str]:
    found = store.read().get("action", action_id)
    return endings.told_names(store.read(), cfg, people, found) if found is not None else []


def _section(
    s: Any,
    people: People,
    action_origin: dict[str, Any],
    question_origin: dict[str, Any],
    store: Any,
    cfg: Any,
    today: date,
) -> FollowupSection:
    from engine import send_accounts, sides
    from engine.followups import message_where
    from engine.outward import outgoing_mention, outgoing_problem

    where = message_where(cfg, s.name)
    held = None if s.is_pm else (outgoing_problem(store.read(), cfg, {where: s.message}) or s.sides_problem)
    person = store.read().get("person", s.person)
    mailboxes = send_accounts.sending_accounts(store, cfg)
    came_through = send_accounts.conversation_account(store, cfg, person.data) if person is not None else None
    nudge_held = (
        None
        if s.is_pm or s.nudge is None
        else (outgoing_problem(store.read(), cfg, {where: s.nudge.text}) or s.nudge_sides_problem)
    )
    mention = None if s.is_pm or held else outgoing_mention(store.read(), cfg, {where: s.message})
    nudge_mention = (
        None if s.is_pm or s.nudge is None or nudge_held else outgoing_mention(store.read(), cfg, {where: s.nudge.text})
    )

    def question_views(rows: list[dict[str, Any]]) -> list[FollowupQuestion]:
        return [_followup_question(q, people, question_origin, store.read(), s, cfg) for q in rows]

    questions = question_views(s.questions)
    later = question_views(s.later)

    def action_views(rows: list[dict[str, Any]]) -> list[FollowupAction]:
        return [
            FollowupAction(
                id=a["id"],
                version=a["version"],
                owners=[
                    OwnerNameView(
                        person=o["person"],
                        name=render_owner(
                            people.owner_format, people.name(o["person"]), people.team_names.get(o.get("team") or "")
                        ),
                        team=o.get("team"),
                    )
                    for o in a["owners"]
                ],
                text=a["text"],
                due=a["due"],
                due_check=a["due_check"],
                project_name=a["project_name"],
                side_name=a.get("side_name"),
                parent_name=a.get("parent_name"),
                notes=a.get("notes"),
                links=a["links"],
                told=a["told"],
                to_send=a["to_send"],
                told_days=a["told_days"],
                told_names=_told_names(store, cfg, people, a["id"]),
                ready_since=a.get("ready_since"),
                held_until=a.get("held_until"),
                followed_up=a["followed_up"],
                chases=a["chases"],
                on_hold=a["on_hold"],
                blocker=BlockerView(**a["blocker"]) if a.get("blocker") else None,
                chase_due=a["chase_due"],
                due_soon=a["due_soon"],
                origin=action_origin.get(a["id"]),
                side=a.get("side"),
                views=a.get("views", []),
                said_on=a.get("said_on"),
                **_row_fields(a, s, store.read(), cfg),
            )
            for a in rows
        ]

    actions = action_views(s.actions)
    later_actions = action_views(s.later_actions)
    reach = sorted(
        {v.strip() for v in all_values(person.data.get("how_to_reach") if person else None) if v and v.strip()}
    )
    return FollowupSection(
        person=s.person,
        name=s.name,
        is_pm=s.is_pm,
        side=s.side,
        side_name=s.side_name,
        org_name=s.org_name,
        reach=reach,
        person_sides=[
            n
            for i in sides.person_sides(store.read(), cfg, person.data if person else {})
            if (n := sides.side_names(store.read(), cfg).get(i))
        ]
        if not s.is_pm
        else [],
        attachments=[],
        questions=questions,
        later=later,
        actions=actions,
        later_actions=later_actions,
        defer_days=[
            SnoozeDayView(days=n, on=(today + timedelta(days=n)).isoformat())
            for n in sorted({n for n in cfg.steward.people.snooze_days if n > 0})
        ],
        message="" if held else s.message,
        withheld=held,
        uses_sides=[
            ActSideView(id=i, name=n)
            for i, n in zip(s.uses_sides, act_sides.names_of(store.read(), cfg, s.uses_sides), strict=True)
        ],
        uses_unknown_side=s.uses_unknown or None,
        mention=mention,
        limited_out=[LimitedOutView(**x) for x in s.limited],
        to_send=s.to_send,
        ready_since=s.ready_since,
        out_until=s.out_until,
        out_since=s.out_since,
        nudge=_nudge_view(
            s.nudge,
            nudge_held,
            nudge_mention,
            [
                ActSideView(id=i, name=n)
                for i, n in zip(
                    s.nudge_uses_sides, act_sides.names_of(store.read(), cfg, s.nudge_uses_sides), strict=True
                )
            ],
            s.nudge_uses_unknown,
            copy_basis(store.read(), s, chase=True),
        )
        if s.nudge is not None
        else None,
        copy_basis=copy_basis(store.read(), s),
        send_from=mailboxes,
        send_from_default=came_through or (mailboxes[0] if mailboxes else None),
    )


def _row_fields(row: dict[str, Any], s: Any, view: Any, cfg: Any) -> dict[str, Any]:
    """What every Follow-ups row says besides its words (design 7.5): whose it is and where they sit, since when it has
    waited, the last recorded word, what to do next, and what it holds up. Read from the engine's row, never worked out
    on screen."""
    from engine import sides

    side_name = sides.side_names(view, cfg).get(row.get("side") or "")
    held = [view.get("action", i) for i in row.get("holds_up_ids") or []]
    return {
        "person": s.person,
        "person_name": s.name,
        "person_where": side_name or s.org_name or s.side_name,
        "waiting_since": row.get("waiting_since"),
        "waiting_since_days": row.get("waiting_since_days"),
        "last_contact": row.get("last_contact"),
        "last_contact_days": row.get("last_contact_days"),
        "next_step": row.get("next_step"),
        "next_touch": row.get("next_touch"),
        "next_touch_why": row.get("next_touch_why"),
        "still_waiting": StillWaitingView(**row["still_waiting"]) if row.get("still_waiting") else None,
        "deferral_signal": row.get("deferral_signal"),
        "holds_up": [HoldsUpView(id=h.id, text=h.data["text"]) for h in held if h is not None],
        "sent_message": Origin(kind="source", source=row["sent_source"]) if row.get("sent_source") else None,
    }


def _teams_of(view: Any, cfg: Config, data: dict[str, Any]) -> set[str]:
    """The teams a person is on, one per side they are on (each read on that side), for a page of teams that is on no
    side."""
    from engine import sides

    found = {person_facts.value(data, "team", s) for s in sides.person_sides(view, cfg, data)}
    found.add(person_facts.value(data, "team", None))
    return {t for t in found if t}


def _followup_question(
    q: dict[str, Any], people: People, question_origin: dict[str, Any], view: Any, s: Any, cfg: Any = None
) -> FollowupQuestion:
    from engine.origin import from_outside

    resolves = q.get("resolves") or {}
    asked = view.get("question", q["id"])
    return FollowupQuestion(
        from_outside=asked is not None and from_outside(view, asked),
        id=q["id"],
        version=q.get("version"),
        title=q["title"],
        text=q["text"],
        links=q["links"],
        kind=q["kind"],
        status=q["status"],
        project_name=q["project_name"],
        side_name=q.get("side_name"),
        sent=q["sent"],
        followed_up=q["followed_up"],
        chases=q["chases"],
        waiting_days=q["waiting_days"],
        chase_due=q["chase_due"],
        held_until=q.get("held_until"),
        held_for_name=q.get("held_for_name"),
        ready_since=q.get("ready_since") if q["status"] == "open" else None,
        about=resolves.get("kind"),
        options=(
            [Option(id=key, name=key) for key in resolves.get("files", [])]
            if resolves.get("kind") == "version"
            else [Option(id=pid, name=people.name(pid)) for pid in q["options"]]
        ),
        origin=question_origin.get(q["id"]),
        side=q.get("side"),
        views=q.get("views", []),
        pointed=PointedView(**q["pointed"]) if q.get("pointed") else None,
        **_row_fields(q, s, view, cfg),
    )
