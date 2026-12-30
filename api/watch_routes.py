"""API routes for watched sources (design 6.4): what the assistant keeps reading, how the last read went, and
reading one now."""

from __future__ import annotations

import os
from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query

from api.own_clock import on_their_clock
from api.schemas import (
    AccountHealthRun,
    AccountHealthSource,
    Applied,
    AutoClosedView,
    BringInIn,
    CloseKindCountView,
    CloseMeasureView,
    Created,
    FiledMove,
    FullReadIn,
    FullReadOptionView,
    FullReadView,
    HandledCountsToday,
    HandledDone,
    HandledFiledRow,
    HandledFiledView,
    HandledMessage,
    HandledReconsidered,
    HandledView,
    HandledWorkDetail,
    HandledWorkNew,
    HandledWorkView,
    IntakeSeen,
    IntakeStarted,
    IntakeUnseen,
    IntakeUnseenIn,
    LookBackIn,
    LookBackView,
    Ok,
    OlderCopyView,
    OlderReadStopped,
    OlderReadView,
    ReadingCheckRefusalView,
    ReadingCheckView,
    ReadVersion,
    RecordRef,
    RemovalAnswer,
    SetAsideDone,
    SetAsideFolder,
    SetAsideIn,
    SetAsideMark,
    SetAsideView,
    SettingChangeView,
    SilentCloseSeen,
    SilentClosesView,
    SilentCloseView,
    SourceReadingView,
    SourceSecretView,
    TreatAsIn,
    VersionAnswerIn,
    VersionApartIn,
    VersionChosen,
    VersionFile,
    VersionLinkIn,
    VersionsView,
    VersionUndoIn,
    WatchAuthorOption,
    WatchRunView,
    WatchSourceView,
)
from api.scoped import read_scoped, waits_outside
from engine import (
    acquisition,
    closes,
    handled,
    kept_secrets,
    mailbox_parts,
    reading_check,
    reversal,
    set_aside,
    setup,
    sides,
    sign_in_sources,
    source_intake,
    version_choices,
    watch,
)
from engine import settings as settings_screens
from engine.config import Config, ConfigError, load_config
from engine.connectors import declared_reads, reads
from engine.names import People
from engine.route_words import refusal_words, said
from engine.storage import Store, StoreError
from engine.today import zone
from engine.worker import Events, Worker
from engine.workspace import Workspace

LISTED = 50
# Tells the screen that a refused message changed meanwhile, so it is read again and the person chooses again.
LOOK_AGAIN = {"X-Cockpit-Needs": "look-again"}


def build_watch_router(ws: Workspace, cfg: Config, store: Store, events: Events, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))

    def current() -> Config:
        """The settings as the files hold them now, so a change to the public mail domains applies at once."""
        try:
            return load_config(ws.config_dir, env=dict(os.environ))
        except ConfigError:
            return cfg

    def author_names() -> dict[str, str]:
        view = store.read()
        return {
            **{p.id: p.data["full_name"] for p in view.list("person")},
            **{t.id: t.data["name"] for t in view.list("team")},
        }

    def secret_states(connector: object, settings: dict[str, object]) -> list[SourceSecretView]:
        """Where each secret setting the source has set is read from: kept by the app, or a place the person named."""
        out = []
        for field in settings_screens.secret_fields(connector.settings) if connector else []:
            at: object = settings
            for part in field.split("."):
                at = at.get(part) if isinstance(at, dict) else None
            if not isinstance(at, str) or not at:
                continue
            where, name = setup.secret_where(ws, at)
            out.append(SourceSecretView(field=field, where=where, name=name))
        return out

    def skipped_of(read: Any, intake: Any) -> dict[str, int]:
        """What the latest read skipped plus what the first read's older-mail and header reads skipped, by kind."""
        parts = [
            (read.data.get("skipped") if read else None) or {},
            (intake.data.get("older_skipped") if intake else None) or {},
        ]
        total: dict[str, int] = {}
        for part in parts:
            for kind, n in part.items():
                total[kind] = total.get(kind, 0) + n
        return total

    class Shared:
        """What every source's view of one request has in common, read once for the request: the settings, the
        connectors, the names a source can be credited to, the calendar colors and each account's sign-in."""

        def __init__(self) -> None:
            self.config = current()
            self.known = watch.connectors(store)
            self.colors = watch.calendar_colors(self.config, declared_reads(self.known))
            self.names = author_names()
            self.accounts: dict[Any, str | None] = {}
            # Each source with the parts of it, so no source's view looks through the whole list for its own.
            self.removed: dict[str, list[Any]] = {s.id: [s] for s in self.config.watch.sources}
            for s in self.config.watch.sources:
                if s.mailbox in self.removed:
                    self.removed[s.mailbox].append(s)

    def source_reading(now_cfg: Any, source: Any) -> SourceReadingView:
        found = acquisition.source_progress(store, now_cfg, source, worker.now())
        until, last_read_at = on_their_clock([found.until, found.last_read_at], zone(now_cfg))
        return SourceReadingView(
            phase=found.phase,
            why=found.why,
            until=until,
            item=found.item,
            taken=found.taken,
            about=found.about,
            last_read_at=last_read_at,
            check=found.read_state,
            window=found.window,
            window_finished_at=found.window_finished_at,
        )

    def sign_in_name(source: Any) -> str | None:
        found = sign_in_sources.sign_in_of(ws, store, source)
        return found.name if found is not None else None

    def view(source: object, shared: Shared | None = None) -> WatchSourceView:
        shared = shared or Shared()
        known = shared.known
        connector = known.get(source.connector)
        last = watch.last_run(store, source.id)
        read = watch.last_read(store, source.id)
        failures = watch.failures_in_a_row(store, source.id)
        problem = watch.problem_text(store, source.id)
        back_to = source_intake.back_to_of(store.read(), source.id)
        now_cfg = shared.config
        colors = shared.colors
        level, level_from, level_sides = watch.data_level_source(now_cfg, source)
        side_level = watch.side_data_level(now_cfg, source)
        held = store.read()
        names = [
            str(found.data.get("name") or "")
            for side in level_sides
            if (found := held.get("project", side)) is not None
        ]
        account = sign_in_sources.account_state(
            ws,
            store,
            source,
            refused=bool(last and last.data.get("error_kind") == "auth" and last.data.get("outcome") == "failed"),
            memo=shared.accounts,
        )
        going, named = mailbox_parts.sign_ins_going(
            [s.model_dump(mode="json") for s in shared.removed.get(source.id, [])]
        )
        return WatchSourceView(
            id=source.id,
            label=source.label or source.id,
            connector=source.connector,
            connector_label=connector.label if connector else "",
            reads=reads(source.connector, declared_reads(known)),
            enabled=source.enabled,
            every_minutes=watch.interval_minutes(store, now_cfg, source),
            every_minutes_set=bool(source.every_minutes),
            stance=source.stance,
            holds=source.holds,
            unmatched_names=watch.unmatched_names(store, source.id) if source.holds == "absence" else [],
            role=source.role,
            author=source.author,
            author_name=shared.names.get(source.author or ""),
            account=source.account,
            account_state=account,
            sign_in=sign_in_name(source),
            mailbox=source.mailbox,
            removal_deletes_sign_in=kept_secrets.would_go(ws, now_cfg, owner=going, value=named) > 0,
            sides=list(source.sides),
            color=source.color,
            shown_color=colors.get(source.id),
            capture=source.capture,
            capture_address=source.capture_address,
            items=store.read().count("snapshot", {"source": source.id, "gone": False}),
            data_level=level,
            data_level_from=level_from,
            data_level_sides=[n for n in names if n],
            data_level_own=source.data_level,
            data_level_side_level=side_level[0] if side_level else None,
            last=WatchRunView(
                **{
                    k: last.data.get(k)
                    for k in (
                        "outcome",
                        "error_kind",
                        "error",
                        "error_own",
                        "error_advice",
                        "new",
                        "changed",
                        "removed",
                        "unsorted",
                    )
                },
                skipped=dict(last.data.get("skipped") or {}),
                older_copy=True if last.data.get("older_copy") else None,
                started_at=str(last.data["started_at"]),
                retry_at=str(last.data["retry_at"]) if last.data.get("retry_at") else None,
            )
            if last
            else None,
            skipped=skipped_of(read, source_intake.intake_run(store.read(), source.id)),
            read_at=str(read.data["started_at"]) if read else None,
            old_data_days=old.days if (old := watch.old_data(store, cfg, source, worker.now())) else None,
            stale=watch.stale_since(store, cfg, source, worker.now()) is not None,
            quiet_since=watch.quiet_since(store, now_cfg, source, worker.now()),
            serving_older_copy=OlderCopyView(made_at=found.made_at, newer_seen_at=found.newer_seen_at)
            if (found := watch.older_copy(store.read(), source))
            else None,
            failures=failures,
            problem=problem,
            looked_back_to=back_to,
            from_now_on=source_intake.from_now_of(held, source.id),
            older_waits=(
                True
                if source_intake.intake_run(held, source.id) is not None
                and source_intake.reach_unanswered(now_cfg, store, source)
                else None
            ),
            look_back_choices=list(now_cfg.watch.look_back_choices)
            if back_to and source_intake.can_look_back(source, store)
            else [],
            full_read_open=source_intake.full_read_open(
                ws, store, now_cfg, source, signed_in=account not in ("signed_out", "expired")
            )
            or None,
            full_read_later=source_intake.full_read_later(now_cfg, store, source) or None,
            full_read_choices=list(now_cfg.watch.full_read_choices),
            full_read_chosen=source_intake.answers_ahead(ws).get(source.id),
            older_read=OlderReadView(**older)
            if (older := source_intake.older_read_waiting(store.read(), source.id))
            else None,
            reading=source_reading(now_cfg, source),
            secrets=secret_states(connector, source.settings),
        )

    @r.get("/watch/authors")
    def authors() -> list[WatchAuthorOption]:
        """Who a source can be credited to: the person themselves first, then colleagues, then teams."""
        me = cfg.workspace.user.person
        view = store.read()
        people = sorted(
            (
                p
                for p in view.list("person")
                if p.data.get("status", "active") == "active" and not p.data.get("unlisted")
            ),
            key=lambda p: p.data["full_name"].lower(),
        )
        teams = sorted(view.list("team"), key=lambda t: t.data["name"].lower())
        return [
            *[WatchAuthorOption(id=p.id, name=p.data["full_name"], kind="you") for p in people if p.id == me],
            *[WatchAuthorOption(id=p.id, name=p.data["full_name"], kind="person") for p in people if p.id != me],
            *[WatchAuthorOption(id=t.id, name=t.data["name"], kind="team") for t in teams],
        ]

    @r.get("/watch")
    def sources() -> list[WatchSourceView]:
        shared = Shared()
        return [view(source, shared) for source in cfg.watch.sources]

    @r.get("/watch/account-health")
    def account_health() -> list[AccountHealthSource]:
        """What Today needs to tell which accounts are not being read, for every source, from a few grouped reads: the
        same identity, switch, account and sign-in state, sides, latest try and last read as the source list gives,
        without building each source's whole view."""
        known = watch.connectors(store)
        declared = declared_reads(known)
        held = store.read()
        latest = watch.latest_runs(held)
        worked = watch.worked_latest(held)
        accounts: dict[Any, str | None] = {}
        out = []
        for source in cfg.watch.sources:
            last = latest.get(source.id)
            read = worked.get(source.id)
            refused = bool(last and last.data.get("error_kind") == "auth" and last.data.get("outcome") == "failed")
            out.append(
                AccountHealthSource(
                    id=source.id,
                    label=source.label or source.id,
                    connector=source.connector,
                    connector_label=connector.label if (connector := known.get(source.connector)) else "",
                    reads=reads(source.connector, declared),
                    enabled=source.enabled,
                    account=source.account,
                    account_state=sign_in_sources.account_state(ws, store, source, refused=refused, memo=accounts),
                    sign_in=sign_in_name(source),
                    sides=list(source.sides),
                    last=AccountHealthRun(
                        outcome=last.data["outcome"],
                        error_kind=last.data.get("error_kind"),
                        started_at=str(last.data["started_at"]),
                        retry_at=str(last.data["retry_at"]) if last.data.get("retry_at") else None,
                    )
                    if last
                    else None,
                    read_at=str(read.data["started_at"]) if read else None,
                )
            )
        return out

    @r.post("/watch/{source_id}/read")
    def read_now(source_id: str) -> WatchSourceView:
        source = next((s for s in cfg.watch.sources if s.id == source_id), None)
        if source is None:
            raise HTTPException(
                status_code=404, detail=said("routes.there_is_no_source_sourceid_2", source_id=source_id)
            )
        try:
            result = watch.refresh(ws, store, cfg, source_id)
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        if result.outcome == "busy":
            # Another read of this source is under way: this press did nothing, and the screen is told so.
            return view(source).model_copy(update={"reading_now": True})
        events.changed()
        if result.new or result.changed or result.removed or result.taken_in:
            worker.poke()
        if watch.more_waits(watch.last_run(store, source_id)):
            worker.read_sources_now()  # the newest messages are in; the worker reads the rest at once
        return view(source)

    def need_source(source_id: str) -> None:
        if not any(s.id == source_id for s in cfg.watch.sources):
            raise HTTPException(
                status_code=404, detail=said("routes.there_is_no_source_sourceid_2", source_id=source_id)
            )

    @r.post("/watch/{source_id}/intake/go")
    def intake_go(source_id: str) -> IntakeStarted:
        """The person's go for a newly added source's intake: every request held for its account starts, and the worker
        sorts the mail that waits for sorting before any of it runs. Nothing is asked of the assistant here."""
        need_source(source_id)
        try:
            started = source_intake.start_account(ws, store, current(), source_id, by=People(store, current()).pm)
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        if started:
            worker.poke()
            events.changed()
        return IntakeStarted(started=started)

    @r.post("/watch/{source_id}/intake/seen")
    def intake_seen(source_id: str) -> IntakeSeen:
        """The person opened the list of what the intake found: its results show on Today one by one again if they
        still need a look. Undo is POST /api/watch/{source_id}/intake/unseen."""
        need_source(source_id)
        marked = source_intake.mark_seen(store, source_id)
        if marked:
            events.changed()
        return IntakeSeen(requests=marked)

    @r.post("/watch/{source_id}/intake/unseen")
    def intake_unseen(source_id: str, body: IntakeUnseenIn) -> IntakeUnseen:
        """Undo marking the intake seen: the results are one line on Today again."""
        need_source(source_id)
        restored = source_intake.mark_unseen(store, body.requests)
        if restored:
            events.changed()
        return IntakeUnseen(restored=restored)

    def look_back_view(found: source_intake.LookBack) -> LookBackView:
        return LookBackView(**vars(found))

    @r.get("/watch/{source_id}/look-back")
    @waits_outside
    def look_back_preview(source_id: str, days: int) -> LookBackView:
        """What looking `days` further back would take in and about what it would cost, and whether the source holds
        mail that far back. Writes nothing."""
        need_source(source_id)
        try:
            return look_back_view(source_intake.look_back_preview(ws, store, current(), source_id, days))
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None

    @r.post("/watch/{source_id}/look-back")
    def look_back(source_id: str, body: LookBackIn) -> LookBackView:
        """Look further back: the choice is recorded and the answer returns at once. The older mail is read in the
        background lane, in slices, taken in the same quiet way as the first read, under the same go rules, and the
        day it was looked back to moves as it is read."""
        need_source(source_id)
        try:
            found = source_intake.queue_look_further_back(ws, store, current(), source_id, body.days, worker.now())
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.changed()
        worker.read_sources_now()
        return look_back_view(found)

    @r.get("/watch/{source_id}/full-read")
    @waits_outside
    def full_read_view(source_id: str) -> FullReadView:
        """The reaches a first sign-in offers for reading mail in full, each with its count and cost. Nothing is chosen
        and nothing is written."""
        need_source(source_id)
        try:
            options = source_intake.full_read_options(ws, store, current(), source_id)
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        run = source_intake.intake_run(store.read(), source_id)
        return FullReadView(
            options=[FullReadOptionView(**vars(o)) for o in options],
            answered=run.data.get("full_read") if run else None,
            day_stop_usd=current().ai.budgets.per_day_usd,
            can_start_from_now=source_intake.can_start_from_now(store, current(), source_id),
        )

    @r.post("/watch/{source_id}/full-read")
    def full_read(source_id: str, body: FullReadIn) -> LookBackView:
        """The person's answer: a reach is queued for the background read and is also the go for the source's reading
        (its first window and the older mail), 0 is "not now". Either way the question is answered, and nothing is
        asked of the service or the assistant here."""
        need_source(source_id)
        try:
            found = source_intake.answer_full_read(
                ws,
                store,
                current(),
                source_id,
                body.days,
                worker.now(),
                by=People(store, current()).pm,
                from_now=body.from_now,
            )
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        # The reading is the worker's, in the background: the answer returns at once with the choice recorded.
        events.changed()
        if found is None:
            worker.poke()  # a reach the first read covers is still the go for its window
            return LookBackView(days=0, from_date=worker.now().date(), count=0, reaches=True)
        if found.stopped == "first_look":
            return look_back_view(found)  # kept for the first read, which is under way or queued already
        worker.read_sources_now()
        worker.poke()  # what the first window held is queued: the worker starts on it
        return look_back_view(found)

    @r.post("/watch/{source_id}/older-read/continue")
    def older_read_continue(source_id: str) -> LookBackView:
        """Carry on a read of older mail that stopped, now rather than at its time, with a new round of tries. The
        reading is the worker's, in the background; nothing is read here, and none waiting does nothing."""
        need_source(source_id)
        now = worker.now()
        queued = source_intake.resume_older_read(store, source_id, now)
        events.changed()
        found = LookBackView(days=0, from_date=now.date(), count=0, reaches=True)
        if queued:
            # `continues_at` is a datetime on the response; a string skips validation and warns on the way out.
            found.stopped, found.continues_at = "queued", now
            worker.read_sources_now()
        return found

    @r.post("/watch/{source_id}/older-read/stop")
    def older_read_stop(source_id: str) -> OlderReadStopped:
        """The person's "Stop reading older mail" for a source: what was taken in stays, the read waiting to carry on
        is cleared and the older mail's requests that have not started are withdrawn. It acts at once; Undo is POST
        /api/watch/{source_id}/older-read/stop/undo."""
        need_source(source_id)
        withdrawn = source_intake.stop_older_read(store, source_id, worker.now())
        if withdrawn is None:
            return OlderReadStopped(stopped=False, requests=0)
        events.changed()
        return OlderReadStopped(stopped=True, requests=withdrawn)

    @r.post("/watch/{source_id}/older-read/stop/undo")
    def older_read_stop_undo(source_id: str) -> OlderReadStopped:
        """Undo the stop: the read waits to carry on again where it was, and the requests it withdrew are back."""
        need_source(source_id)
        back = source_intake.undo_stop_older_read(store, source_id)
        if back is None:
            return OlderReadStopped(stopped=False, requests=0)
        events.changed()
        worker.read_sources_now()
        worker.poke()
        return OlderReadStopped(stopped=False, requests=back)

    @r.post("/watch/{source_id}/accept-copy")
    def accept_copy(source_id: str) -> Applied:
        """The person's choice to use the copy a source serves now from now on, when it is older than the newest one it
        served: a recorded op with Undo. The next read compares with that copy."""
        from engine.applier import apply_as_person

        need_source(source_id)
        op = {"op": "watch.accept_copy", "source": source_id}
        try:
            changeset = apply_as_person(store, current(), [op], "Used this copy from now on")
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.changed()
        return Applied(changeset=changeset)

    @r.post("/watch/{source_id}/removals/confirm")
    def removals_confirm(source_id: str) -> RemovalAnswer:
        """ "They were removed": the removals a folder read held back are handed in now."""
        need_source(source_id)
        source = next((s for s in current().watch.sources if s.id == source_id), None)
        held = watch.removal_hold(store.read(), source) if source is not None else None
        made = watch.confirm_removals(ws, store, current(), source_id, worker.now())
        events.changed()
        if made:
            worker.poke()
        # Removals go in together, so what was made is not how many there were.
        return RemovalAnswer(count=held.count if held is not None else 0)

    @r.post("/watch/{source_id}/removals/wait")
    def removals_wait(source_id: str) -> RemovalAnswer:
        """ "Wait for them to come back": the hold stays and Today says no more about it."""
        need_source(source_id)
        watch.wait_for_files(store, current(), source_id)
        events.changed()
        return RemovalAnswer(count=0)

    @r.post("/watch/{source_id}/check-reading")
    def check_reading(source_id: str) -> ReadingCheckView:
        """A short, paced read of the source's account (its newest headers, through the account's gate), and what the
        gate counted: requests sent, refusals, waits and the pace. Nothing is kept and nothing is recorded as a read."""
        need_source(source_id)
        source = next(s for s in cfg.watch.sources if s.id == source_id)
        try:
            found = reading_check.run(ws, store, current(), source, worker.now())
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        return ReadingCheckView(
            **{k: v for k, v in vars(found).items() if k != "refusals"},
            refusals=[ReadingCheckRefusalView(**vars(x)) for x in found.refusals],
            log_line=reading_check.log_line(found),
        )

    @r.get("/auto-closed")
    def auto_closed() -> list[AutoClosedView]:
        view = store.read()
        labels = {s.id: s.label or s.id for s in cfg.watch.sources}
        closed = [q for q in view.list("request") if q.data.get("auto_closed")]
        closed.sort(key=lambda q: str(q.data["created_at"]), reverse=True)
        out = []
        for q in closed[:LISTED]:
            source = view.get("source", q.data["source"]) if q.data.get("source") else None
            watched = (source.data.get("watched") if source else None) or {}
            out.append(
                AutoClosedView(
                    id=q.id,
                    version=q.version,
                    title=source.data["title"] if source else q.id,
                    source=labels.get(watched.get("source", ""), watched.get("source", "")),
                    change=watched.get("change", "new"),
                    rule=q.data["auto_closed"]["rule"],
                    reason=q.data["auto_closed"]["reason"],
                    created_at=str(q.data["created_at"]),
                )
            )
        return out

    def _close_side(view: Any, close: Any) -> str | None:
        found = view.get(*close.record) if close.record else None
        side = sides.side_of_item(view, current(), found) if found is not None else None
        return str(side) if side is not None else None

    @r.get("/silent-closes")
    def silent_closes() -> SilentClosesView:
        """The closes nobody has seen (a rule's, the set-aside sorting's, the assistant's own drops and closes) in the
        configured quality window, newest first, and the measure: silent closes out of all closes."""
        view = store.read()
        until = worker.now()
        days = current().dispatch.knowledge.quality_window_days
        since = until - timedelta(days=days)
        found = closes.silent(view, since)
        measure = closes.measure(view, since)
        said = handled.declared(store)
        return SilentClosesView(
            count=len(found),
            closes=[
                SilentCloseView(
                    ref=c.ref,
                    kind=c.kind,
                    how=c.how,
                    title=c.title,
                    when=c.when,
                    why=c.why,
                    rule=c.rule,
                    run=c.run,
                    request=c.request,
                    changeset=c.changeset,
                    snapshot=c.snapshot,
                    record=RecordRef(kind=c.record[0], id=c.record[1]) if c.record else None,
                    item=handled.item_of_close(view, cfg, said, c),
                    source=c.source,
                    source_title=c.source_title,
                    side=_close_side(view, c),
                )
                for c in found
            ],
            measure=CloseMeasureView(
                days=days,
                since=since.isoformat(),
                until=until.isoformat(),
                total=measure.total,
                silent=measure.silent,
                by_person=measure.by_person,
                approved=measure.approved,
                rate=measure.rate,
                kinds=[
                    CloseKindCountView(kind=kind, total=count.total, silent=count.silent)
                    for kind, count in measure.by_kind.items()
                ],
            ),
        )

    @r.post("/silent-closes/seen")
    def silent_close_seen(body: SilentCloseSeen) -> Created:
        """The person saw a close and it stands. A rule's close is marked as seen; the assistant's is approved by
        looking over its change. Mail set aside is confirmed in its folder instead."""
        try:
            closes.mark_seen(store, body.ref)
        except closes.ReviewElsewhere as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        except StoreError as err:
            raise HTTPException(status_code=404, detail=refusal_words(err)) from None
        events.changed()
        return Created(id=body.ref)

    @r.post("/watch/{source_id}/recent")
    def recent(source_id: str) -> WatchSourceView:
        """Hand the assistant what the source holds from the recent past or near future that it hasn't seen yet (the
        last day's mail, today's meetings), after a first read that only noted what was there. The answer returns at
        once; the worker hands it in behind any read of the source under way."""
        source = next((s for s in cfg.watch.sources if s.id == source_id), None)
        if source is None:
            raise HTTPException(
                status_code=404, detail=said("routes.there_is_no_source_sourceid_2", source_id=source_id)
            )
        # The hand-in waits for a read of the source under way and sorts the mail, so it is the worker's: the press
        # records the word and answers at once, and the screens are told when it ends.
        worker.do_apart(
            f"handing in the recent past of {source_id}",
            lambda: watch.hand_in_recent(ws, store, cfg, source_id, router=worker.router_factory()),
        )
        events.changed()
        return view(source)

    @r.post("/requests/{request_id}/closer-look")
    def closer_look(request_id: str, body: ReadVersion) -> Created:
        """Hand in a change a triage rule closed after all; the correction is kept so rules can be tuned."""
        found = store.read().get("request", request_id)
        if found is None or not found.data.get("auto_closed"):
            raise HTTPException(status_code=404, detail=said("routes.that_isnt_something_a_rule_closed"))
        try:
            closes.take_closer_look(store, current(), request_id, body.read_version)
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.changed()
        worker.poke()
        return Created(id=request_id)

    @r.post("/requests/{request_id}/closer-look/undo")
    def closer_look_undo(request_id: str) -> Created:
        """Undo Take a closer look on a change a rule closed, while the assistant hasn't started on it."""
        try:
            closes.take_back_closer_look(store, request_id)
        except closes.NotAClose as err:
            raise HTTPException(status_code=404, detail=refusal_words(err)) from None
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.changed()
        return Created(id=request_id)

    # ---- mail set aside as not work ---------------------------------------------------------------------------

    def folder_view() -> SetAsideFolder:
        set_aside.purge_due(ws, store, current(), worker.now())
        return SetAsideFolder(
            items=[SetAsideView(**row) for row in set_aside.folder(ws, store, current())],
            deleted=set_aside.deleted_count(store),
        )

    @r.get("/set-aside")
    def set_aside_folder() -> SetAsideFolder:
        """The Set aside folder: mail kept away from the assistant, in two sections, newest first."""
        return folder_view()

    def mail_snapshot(snapshot_id: str):
        found = store.read().get("snapshot", snapshot_id)
        if found is None or not found.data.get("message") or found.data.get("deleted"):
            raise HTTPException(status_code=404, detail=said("routes.that_isnt_a_message_the_app_is"))
        return found

    def done(snapshot_id: str, section: str, was: dict | None = None) -> SetAsideDone:
        snap = store.read().get("snapshot", snapshot_id)
        address = set_aside.address_of(snap, ws)
        return SetAsideDone(
            was={k: was[k] for k in SetAsideMark.model_fields if k in was} if was else None,
            id=snapshot_id,
            version=snap.version,
            section=section,
            address=address,
            domain=set_aside.offerable_domain(address, current()),
        )

    @r.post("/mail/{snapshot_id}/set-aside")
    def set_aside_mail(snapshot_id: str, body: SetAsideIn) -> SetAsideDone:
        """Move a mail item to the Set aside folder, as sales mail or automated notices, and close its request if one
        is waiting for the assistant. With `restore` it is the Undo of a Bring it in: the message goes back with the
        mark it had (personal is accepted there, for an older row) and the correction is taken back."""
        mail_snapshot(snapshot_id)
        try:
            if body.restore:
                set_aside.take_back_bring_in(store, snapshot_id)
            else:
                set_aside.set_aside_by_person(ws, store, current(), snapshot_id, body.section)
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.changed()
        return done(snapshot_id, body.section)

    def home_of(personal: bool, side: str | None) -> str | None:
        """The project a hand-in is filed under: the side the person named, else the Personal project when `personal`,
        else none (where its people and words place it)."""
        if side:
            found = sides.resolve_side(store.read(), current(), side)
            if found is None:
                raise HTTPException(status_code=409, detail=said("routes.that_isnt_one_of_your_sides"))
            return found
        if personal:
            home = sides.personal_project(store.read(), current())
            if home is None:
                raise HTTPException(status_code=409, detail=said("routes.there_is_no_personal_project_to_file"))
            return home
        return None

    def hand_in_aside(
        snapshot_id: str,
        read_version: int,
        *,
        personal: bool,
        side: str | None = None,
        note: str | None = None,
        teach: bool = False,
    ) -> tuple[str | None, dict]:
        """Take a set-aside mail out of the folder and hand it in (filed under the side the person named, or under the
        Personal project when `personal`), and keep the correction. Returns the request that is waiting and the mark
        it had."""
        snap = mail_snapshot(snapshot_id)
        mark = snap.data.get("set_aside")
        if not mark:
            raise HTTPException(status_code=404, detail=said("routes.that_isnt_set_aside"))
        if snap.version != read_version:
            raise HTTPException(
                status_code=409, detail=said("routes.that_message_changed_look_at_the_folder"), headers=LOOK_AGAIN
            )
        home = home_of(personal, side)
        words = " ".join((note or "").split())
        try:
            waiting = set_aside.bring_in(
                ws, store, current(), snapshot_id, personal=personal, project=home, words=words, teach=teach
            )
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.changed()
        worker.poke()
        return waiting, mark

    @r.post("/set-aside/{snapshot_id}/work")
    def set_aside_is_work(snapshot_id: str, body: TreatAsIn) -> SetAsideDone:
        """This is work: hand the message in after all, as Take a closer look does, and keep the correction. With a
        `side`, it is filed under that side. Mail the assistant's sorting set aside teaches it one lesson."""
        _, mark = hand_in_aside(snapshot_id, body.read_version, personal=False, side=body.side, teach=True)
        return done(snapshot_id, mark["section"], mark)

    @r.post("/set-aside/{snapshot_id}/personal")
    def set_aside_is_personal(snapshot_id: str, body: ReadVersion) -> SetAsideDone:
        """Treat as personal: hand the message in after all, to be read for the Personal project, and keep the
        correction."""
        _, mark = hand_in_aside(snapshot_id, body.read_version, personal=True)
        return done(snapshot_id, mark["section"], mark)

    # ---- Handled for you: mail set aside and mail read with nothing to do (design 7.20) -------------------------

    @r.get("/handled")
    def handled_list(
        tab: Literal["set_aside", "closed", "read"] = "set_aside",
        group: Literal["kind", "reason", "sender", "account"] | None = None,
        q: str = "",
        item: Literal["mail", "calendar", "file", "page", "action", "question", "other"] | None = None,
        side: str | None = None,
        groups: int | None = Query(None, ge=1, le=10_000),
        rows: int | None = Query(None, ge=1, le=100_000),
    ) -> HandledView:
        """One of the two lists of what was handled for the person, in groups: by kind, by reason or by sender (the
        configured grouping when none is asked for), newest first, narrowed by the words of `q`, by the kind of item
        and by a `side` (what came from a source serving it, or no one side), with the counts of both lists. It is a
        page: the first `groups` groups, and the first `rows` rows of each (the configured numbers when none is asked
        for). The tab `closed` of an earlier version reads as `set_aside`. Reads only: what has left the list is
        deleted by the worker's own pass."""
        config = current()
        found = handled.listing(
            ws,
            store,
            config,
            tab,
            group or config.ui.handled_group,
            q.strip(),
            worker.now(),
            item,
            side or None,
            groups,
            rows,
        )
        return HandledView.model_validate(found)

    @r.get("/handled/{snapshot_id}/message")
    def handled_message(snapshot_id: str) -> HandledMessage:
        """One mail item whole, from the copy kept on this computer, for Show the message. Reads only."""
        found = handled.message_text(ws, store, snapshot_id)
        if found is None:
            raise HTTPException(status_code=404, detail=said("routes.that_message_isnt_kept_here_any_more"))
        return HandledMessage.model_validate(found)

    @r.get("/handled/counts")
    def handled_counts(side: str | None = None) -> HandledCountsToday:
        """How many each of the two lists holds, for a line that only counts, narrowed by a `side` as the lists are."""
        return HandledCountsToday.model_validate(handled.counts(ws, store, current(), worker.now(), side or None))

    @r.get("/handled/work")
    def handled_work_list(q: str = "", side: str | None = None) -> HandledWorkView:
        """What the assistant did with each thing that came in or that the person asked for, under the day of each
        (the person's own day), newest first, narrowed by the words of `q` and by a `side`; with the
        items of a source's first read that are not read yet. Reads only."""
        from datetime import datetime

        from engine import handled_work

        config = current()
        now = worker.now()
        here = zone(config)
        found = handled_work.results(ws, store, config, now, side or None, q.strip())
        days: dict[str, list[dict[str, Any]]] = {}
        for row in found:
            day = datetime.fromisoformat(row["at"]).astimezone(here).date().isoformat()
            days.setdefault(day, []).append(row)
        counts = handled.counts(ws, store, config, now, side or None)
        return HandledWorkView(
            query=q.strip(),
            kept_days=config.watch.handled_keep_days,
            page_rows=config.ui.handled_rows_shown,
            counts=counts,
            days=[{"day": day, "count": len(items), "items": items} for day, items in days.items()],
            unread=handled_work.unread(ws, store, config, now, side or None),
        )

    @r.get("/handled/filed")
    def handled_filed(side: str | None = None) -> HandledFiledView:
        """The items that left the "which side" question, with where each one went and who put it there, newest first,
        narrowed by a `side`. "That's wrong" on one is POST /api/filing/wrong-side. Reads only."""
        from engine import filed_rows

        config = current()
        found = filed_rows.rows(store, config, worker.now(), side or None)
        return HandledFiledView(
            page_rows=config.ui.handled_rows_shown,
            items=[
                HandledFiledRow(
                    kind=row.kind,  # type: ignore[arg-type]
                    id=row.id,
                    version=row.version,
                    title=row.title,
                    how=row.how,
                    by=row.by,  # type: ignore[arg-type]
                    word=row.word,
                    again=row.again,
                    at=row.at,
                    where=row.where,
                    side=row.side,
                    others=[FiledMove(project=project, name=name) for project, name in row.others],
                )
                for row in found
            ],
        )

    @r.get("/handled/work/new")
    def handled_work_new(side: str | None = None) -> HandledWorkNew:
        """How many things the assistant did since the person last opened the list, for the home screen. Reads only."""
        from engine import handled_work

        return HandledWorkNew(new=handled_work.new_count(ws, store, current(), worker.now(), side or None))

    @r.get("/handled/work/{request_id}")
    def handled_work_detail(request_id: str) -> HandledWorkDetail:
        """One result opened: what was done, every step of it, and the input and quote View source opens. Reads
        only: no record, signal or ledger row changes."""
        from engine import handled_work

        found = handled_work.detail(ws, store, current(), request_id)
        if found is None:
            raise HTTPException(status_code=404, detail=said("routes.that_isnt_work_the_assistant_took_care"))
        return HandledWorkDetail.model_validate(found)

    @r.post("/handled/work/{request_id}/reconsider")
    def handled_work_reconsider(request_id: str) -> HandledReconsidered:
        """Ask the assistant to reconsider a result: one rerun of that work, named after it, with a signal. Asking while
        a rerun hasn't finished queues nothing more and returns that one."""
        from engine import handled_work

        found = handled_work.detail(ws, store, current(), request_id)
        if found is None:
            raise HTTPException(status_code=404, detail=said("routes.that_isnt_work_the_assistant_took_care"))
        try:
            made, already = handled_work.reconsider(store, current(), request_id, worker.now())
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        if not already:
            events.changed()
            worker.poke()
        return HandledReconsidered(request=made, title=found["title"], already=already)

    @r.post("/handled/work/{request_id}/reconsider/undo")
    def handled_work_reconsider_undo(request_id: str) -> Ok:
        """Undo Ask to reconsider while the rerun hasn't started. `request_id` is the rerun the receipt named."""
        from engine import handled_work

        try:
            handled_work.take_back_reconsider(store, request_id)
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.changed()
        return Ok(ok=request_id)

    def handled_done(snapshot_id: str, request: str | None = None, was: dict | None = None) -> HandledDone:
        snap = store.read().get("snapshot", snapshot_id)
        address = set_aside.address_of(snap, ws)
        mark = snap.data.get("set_aside") or {}
        return HandledDone(
            id=snapshot_id,
            version=snap.version,
            section=(was or mark).get("section") or current().watch.handled_rule_section,
            was=was,
            request=request,
            address=address,
            domain=set_aside.offerable_domain(address, current()),
        )

    def handled_choice(
        snapshot_id: str, read_version: int, *, personal: bool, side: str | None = None, note: str | None = None
    ) -> HandledDone:
        """Treat as work, as personal or as a side for a mail on either list: a set-aside mail is handed in after all;
        a mail the assistant read with nothing to do is read again, filed under Personal or the side when asked.
        Either records a correction."""
        snap = mail_snapshot(snapshot_id)
        if snap.data.get("set_aside"):
            waiting, mark = hand_in_aside(snapshot_id, read_version, personal=personal, side=side, note=note)
            return handled_done(snapshot_id, waiting, mark)
        if snap.version != read_version:
            raise HTTPException(
                status_code=409, detail=said("routes.that_message_changed_look_at_the_list"), headers=LOOK_AGAIN
            )
        home = home_of(personal, side)
        if problem := watch.hand_in_problem(ws, current(), snap):
            raise HTTPException(status_code=409, detail=problem)
        try:
            made = handled.treat_read(ws, store, cfg, snapshot_id, project=home)
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.changed()
        worker.poke()
        return handled_done(snapshot_id, made)

    @r.post("/handled/{snapshot_id}/work")
    def handled_work(snapshot_id: str, body: BringInIn) -> HandledDone:
        """Treat as work: a set-aside mail is handed in after all; a mail read with nothing to do is read again. With
        a `side`, it is filed under that side."""
        return handled_choice(snapshot_id, body.read_version, personal=False, side=body.side, note=body.note)

    @r.post("/handled/{snapshot_id}/treat-as")
    def handled_treat_as(snapshot_id: str, body: TreatAsIn) -> HandledDone:
        """Treat as, on mail the assistant already handled with a result: what it did with the mail is undone, the
        mail is filed as chosen (under the `side`, or where its people and words place it), and a correction is
        recorded. The plain Treat as work refuses such mail."""
        snap = mail_snapshot(snapshot_id)
        if snap.version != body.read_version:
            raise HTTPException(
                status_code=409, detail=said("routes.that_message_changed_look_at_the_list"), headers=LOOK_AGAIN
            )
        if not handled.acted_on(store, snapshot_id):
            return handled_choice(snapshot_id, body.read_version, personal=False, side=body.side)
        home = home_of(False, body.side)
        if problem := watch.hand_in_problem(ws, current(), snap):
            # Asked first: what was done with the message is taken back only when it can be read again.
            raise HTTPException(status_code=409, detail=problem)
        try:
            made = handled.treat_handled(ws, store, cfg, snapshot_id, project=home)
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.changed()
        worker.poke()
        return handled_done(snapshot_id, made)

    @r.post("/handled/{snapshot_id}/personal")
    def handled_personal(snapshot_id: str, body: ReadVersion) -> HandledDone:
        """Treat as personal: as Treat as work, filed under the Personal project."""
        return handled_choice(snapshot_id, body.read_version, personal=True)

    @r.post("/handled/{snapshot_id}/undo")
    def handled_undo(snapshot_id: str, body: ReadVersion) -> HandledDone:
        """Undo Treat as work or Treat as personal on a mail read with nothing to do, while the assistant hasn't
        started on it: the mail is listed as read with nothing to do again."""
        snap = mail_snapshot(snapshot_id)
        if snap.version != body.read_version:
            raise HTTPException(
                status_code=409, detail=said("routes.that_message_changed_look_at_the_list"), headers=LOOK_AGAIN
            )
        try:
            handled.take_back_read(store, snapshot_id)
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.changed()
        return handled_done(snapshot_id)

    # ---- files that are one document -----------------------------------------------------------------------------

    def versions_of(record_id: str) -> version_choices.Offer:
        found = version_choices.offer(store.read(), current(), record_id)
        if found.file is None:
            raise HTTPException(status_code=404, detail=said("routes.that_isnt_a_file_in_a_watched"))
        return found

    def chosen(made: version_choices.Changed | list[dict], **more: str | None) -> VersionChosen:
        events.changed()
        worker.poke()
        changes = made.changes if isinstance(made, version_choices.Changed) else made
        signal_id = made.signal if isinstance(made, version_choices.Changed) else None
        return VersionChosen(changes=[SettingChangeView(**c) for c in changes], signal=signal_id, **more)

    @r.get("/versions/{record_id}")
    def versions_view(record_id: str) -> VersionsView:
        """What the person can say about a watched file: the files it can be linked to, and whether it can be split."""
        found = version_choices.offer(store.read(), current(), record_id)
        if found.file is None:
            return VersionsView(applicable=False)
        titles = {c.key: c.title for c in found.others}
        return VersionsView(
            applicable=True,
            file=found.file.title,
            others=[VersionFile(key=c.key, title=c.title) for c in found.others],
            can_split=found.can_split,
            family=[VersionFile(key=k, title=titles.get(k, k)) for k in found.family],
        )

    @r.post("/versions/{record_id}/same")
    def versions_same(record_id: str, body: VersionLinkIn) -> VersionChosen:
        """Same document as another file of the folder: the two (and the documents their names belong to) are one."""
        versions_of(record_id)
        try:
            made = version_choices.link(
                ws, current(), store, record_id, body.other, now=worker.now(), env=dict(os.environ)
            )
        except settings_screens.SettingsConflict as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        except StoreError as err:
            raise HTTPException(status_code=400, detail=refusal_words(err)) from None
        return chosen(made)

    @r.post("/versions/{record_id}/apart")
    def versions_apart(record_id: str, body: VersionApartIn) -> VersionChosen:
        """Not the same document: the file stands on its own. With the change a rule closed as an older version, that
        change is handed in after all."""
        versions_of(record_id)
        reopened = False
        try:
            if body.request and body.read_version:
                version_choices.reopen(store, current(), record_id, body.request, body.read_version)
                reopened = True
            made = version_choices.split(
                ws, current(), store, record_id, now=worker.now(), closed=body.request, env=dict(os.environ)
            )
        except (settings_screens.SettingsError, StoreError) as err:
            if reopened:
                closes.take_back_closer_look(store, body.request)
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        return chosen(made, request=body.request)

    @r.post("/versions/answer/{question_id}")
    def versions_answer(question_id: str, body: VersionAnswerIn) -> VersionChosen:
        """The answer to "Which copy is the current one?": the copy named is kept as the current one."""
        from engine.dispatcher import signal

        try:
            made = version_choices.keep_answer(ws, current(), store, question_id, body.file, env=dict(os.environ))
        except settings_screens.SettingsConflict as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        except StoreError as err:
            raise HTTPException(status_code=400, detail=refusal_words(err)) from None
        said_so = f"Chose {body.file} as the current copy"
        corrected = signal(store, "answered_assistant", [question_id], said_so, worker.now())
        return chosen(version_choices.Changed(made, corrected), asked=question_id)

    @r.post("/versions/undo")
    def versions_undo(body: VersionUndoIn) -> VersionChosen:
        """Undo a choice about versions: the settings go back as they were, a change handed in after all is set aside
        again while the assistant hasn't started on it, and an answered question is open again."""
        try:
            if body.request:
                closes.take_back_closer_look(store, body.request)
            put = version_choices.undo(
                ws, current(), store, [c.model_dump() for c in body.changes], env=dict(os.environ)
            )
            if body.asked:
                version_choices.reopen_question(store, body.asked)
            if body.signal:
                reversal.take_signal_back(store, body.signal, version_choices.UNDO)
        except settings_screens.SettingsConflict as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        except closes.NotAClose as err:
            raise HTTPException(status_code=404, detail=refusal_words(err)) from None
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        return chosen(put)

    @r.post("/set-aside/{snapshot_id}/put-back")
    def set_aside_put_back(snapshot_id: str, body: ReadVersion) -> SetAsideDone:
        """Undo a set-aside the person made by hand: the message and its request go back as they were."""
        snap = mail_snapshot(snapshot_id)
        if snap.version != body.read_version:
            raise HTTPException(
                status_code=409, detail=said("routes.that_message_changed_look_at_it_again"), headers=LOOK_AGAIN
            )
        mark = snap.data.get("set_aside") or {}
        try:
            set_aside.put_back(store, snapshot_id)
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.changed()
        worker.poke()
        return done(snapshot_id, mark.get("section", "sales"))

    return r
