"""API routes for asking the assistant (design 6.25): a question becomes an ask, answered from the user guide, the
settings, what the install can do and the records; a suggested setting is applied by the person, a drafted report is
theirs to send."""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from api.schemas import (
    AnswerCorrectionIn,
    AnswerVerdictIn,
    AnswerView,
    AskIn,
    AskView,
    AttachedView,
    AttachmentView,
    CiteView,
    ContinuedView,
    ConversationIn,
    ConversationSourcesView,
    ConversationSourceView,
    ConversationView,
    Created,
    DisclosureView,
    Ok,
    PointedView,
    ProposalApply,
    ReadVersion,
    RecordRef,
    ReportView,
    SaidRecordView,
    ScopedOriginalView,
    ScopedStayingOutView,
    ScopedStepView,
    ScopedWorkIn,
    ScopedWorkMade,
    SettingChangeView,
    SettingProposalView,
    SettingsSaved,
)
from api.scoped import read_scoped, waits_outside
from engine import (
    answer_feedback,
    asked_again,
    conversation,
    conversation_attach,
    conversation_scope,
    conversation_sources,
    dispatcher,
    pointed_parts,
    said_records,
    sides,
    submit_disclosure,
)
from engine import settings as config_screens
from engine.config import Config
from engine.intake import IntakeError
from engine.legacy_names import private_dir
from engine.names import People
from engine.route_words import refusal_words, said
from engine.storage import Store, StoreError, WriteContext
from engine.worker import Events, Worker
from engine.workspace import Workspace

_PM = WriteContext("pm", "trusted", "ui")
LISTED = 50


def build_ask_router(ws: Workspace, cfg: Config, store: Store, events: Events, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))

    @r.post("/ask")
    def ask(body: AskIn) -> Created:
        question = body.question.strip()
        if not question:
            raise HTTPException(status_code=400, detail=said("routes.ask_a_question"))
        data: dict[str, Any] = {
            "task": "ask",
            "note": question,
            "origin": "pm",
            "state": "queued",
            "waiting": "With the assistant, starting now",
            "created_at": worker.now().isoformat(),
            **({"side": body.side} if body.side else {}),
        }
        if body.opened_from is not None:
            opened = (body.opened_from.kind, body.opened_from.id)
            if opened[0] not in conversation.KINDS or store.read().get(*opened) is None:
                raise HTTPException(status_code=400, detail=said("routes.there_is_no_such_record_to_ask"))
            data["opened_from"] = {"kind": opened[0], "id": opened[1]}
        if body.thread:
            head = store.read().get("request", body.thread)
            if head is None or head.data.get("task") != "ask" or conversation.thread_of(head) != head.id:
                raise HTTPException(status_code=404, detail=said("routes.there_is_no_conversation_to_reply_in"))
            # A thread stays on the side of its first ask, whatever the reply says.
            data.pop("side", None)
            if head.data.get("side"):
                data["side"] = head.data["side"]
            data["thread"] = head.id
        if body.again:
            earlier = store.read().get("request", body.again)
            if earlier is None or earlier.data["task"] != "ask":
                raise HTTPException(status_code=404, detail=said("routes.there_is_no_question_to_ask_again"))
            # Asked again as it was, it is new work: only a picked file makes it a redo of the earlier one, where an
            # answer that says the same as before is stopped.
            data["previous" if body.picked else "asked_before"] = body.again
            data["picked"] = [{"words": p.words, "file": p.file} for p in body.picked]
        elif not body.thread and body.opened_from is None:
            if (earlier_id := asked_again.typed_again(store.read(), question, body.side)) is not None:
                data["asked_before"] = earlier_id
        found = pointed_parts.resolve(ws, store, cfg, data, question, data.get("picked"))
        if found.any:
            data["pointed"] = found.as_record()
        with store.transaction() as tx:
            request = tx.create("request", data, _PM)
            # The try it takes the place of was read and answered with this one: Today no longer says to read it.
            replaced = body.again or data.get("asked_before")
            before = tx.get("request", replaced) if replaced else None
            if before is not None and before.data["state"] in ("review", "done") and not before.data.get("dismissed"):
                tx.update("request", before.id, {"dismissed": True}, _PM, read_version=before.version)
        worker.poke()
        events.wrote()
        return Created(id=request.id)

    @r.post("/asks/{request_id}/read")
    def read_answer(request_id: str) -> Created:
        """The person opened the answer: its Today line is done."""
        found = store.read().get("request", request_id)
        if found is None or found.data["task"] != "ask":
            raise HTTPException(status_code=404, detail=said("routes.there_is_no_answer_to_read"))
        if not found.data.get("dismissed"):
            try:
                with store.transaction() as tx:
                    cur = tx.get("request", request_id)
                    tx.update("request", request_id, {"dismissed": True}, _PM, read_version=cur.version)
            except StoreError as err:
                raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.wrote()
        return Created(id=request_id)

    @r.post("/asks/{request_id}/correction")
    def correct_answer(request_id: str, body: AnswerCorrectionIn) -> Created:
        """The person says what an answer got wrong: one correction signal naming the answer, the change and the run
        that made it, so the assistant learns from it."""
        from engine.dispatcher import signal

        view = store.read()
        asked = view.get("request", request_id)
        answers = view.find("answer", {"request": request_id}) if asked is not None else []
        if asked is None or asked.data["task"] != "ask" or not answers:
            raise HTTPException(status_code=404, detail=said("routes.there_is_no_answer_to_correct"))
        made = signal(
            store,
            "change_requested",
            [answers[-1].id],
            note=" ".join(body.note.split()),
            changeset=asked.data.get("changeset"),
        )
        events.wrote()
        return Created(id=made)

    @r.post("/asks/{request_id}/verdict")
    def give_verdict(request_id: str, body: AnswerVerdictIn) -> Created:
        """The person says the answer helped or didn't, in one click: one signal naming the answer, standing in place of
        an earlier opposite verdict. The id returned is the signal's, which `/asks/verdict/{id}/undo` takes back."""
        try:
            made = answer_feedback.give(store, request_id, body.helpful, worker.now())
        except StoreError as err:
            raise HTTPException(status_code=404, detail=said("routes.there_is_no_answer_to_say_that")) from err
        events.wrote()
        return Created(id=made)

    @r.post("/asks/verdict/{signal_id}/undo")
    def undo_verdict(signal_id: str) -> Ok:
        """Undo Helpful or Not helpful: the verdict stops counting."""
        if not answer_feedback.take_back(store, signal_id):
            raise HTTPException(status_code=404, detail=said("routes.there_is_no_verdict_to_take_back"))
        events.wrote()
        return Ok(ok=signal_id)

    #: The ops an ask shows apart from its changes: the answer, a suggested setting and a drafted report.
    own_ops = ("answer", "setting.propose", "report.draft")

    def _pointed_view(q: Any) -> PointedView | None:
        found = pointed_parts.describe(store, cfg, q.data)
        return PointedView(**found) if found else None

    def _attachments(view: Any, q: Any) -> list[AttachmentView]:
        """What came with a message and whether it went: the inputs made from its files, a picture still being read,
        and what couldn't be used (a file kept and named, or a picture that stopped), as the message still went."""
        found = [
            AttachmentView(name=str(s.data.get("title") or sid), state="used", source=sid)
            for sid in q.data.get("attached") or []
            if (s := view.get("source", sid)) is not None
        ]
        for reading in view.find("request", {"for_message": q.id}):
            if reading.data["state"] == "done":
                continue
            file = view.get("file", (reading.data.get("about") or {}).get("id") or "")
            name = str(file.data["name"]) if file is not None else reading.id
            if reading.data["state"] in ("queued", "running") or reading.data.get("approval") == "required":
                found.append(AttachmentView(name=name, state="reading"))
            else:
                found.append(AttachmentView(name=name, state="not_used", reason=reading.data.get("waiting")))
        found += [
            AttachmentView(name=u["name"], state="not_used", reason=u["reason"])
            for u in q.data.get("not_attached") or []
        ]
        return found

    def _cite_view(cite: dict[str, Any]) -> CiteView:
        """The words an answer rests on with where they stand: a saved input opens at them, another record by its title.
        A record that is gone since leaves no place to name."""
        at = cite.get("record") or {}
        if at.get("kind") == "source":
            return CiteView(quote=cite["quote"], source=at["id"])
        named = said_records.one(store, cfg, at["kind"], at["id"]) if at else None
        return CiteView(
            quote=cite["quote"],
            source=cite.get("source"),
            record=SaidRecordView(**asdict(named)) if named is not None else None,
            place=cite.get("place"),
        )

    def view_of(q: Any, *, follow: bool = True, earlier: Sequence[Any] = ()) -> AskView:
        from api.routes import _op_view

        view = store.read()

        def of(kind: str, request_id: str) -> list[Any]:
            return view.find(kind, {"request": request_id})

        answers = of("answer", q.id)
        answer = None
        if answers:
            found = answers[-1].data
            answer = AnswerView(
                text=found["text"],
                cites=[_cite_view(c) for c in found.get("cites", [])],
                asks=found.get("asks"),
                part_unbacked=found.get("part_unbacked") or None,
            )
        standing = answer_feedback.standing(view, answers[-1].id) if answers else None
        verdict = (
            None
            if standing is None
            else ("helpful" if standing.data["kind"] == answer_feedback.HELPFUL else "not_helpful")
        )
        place = conversation.about(q)
        ops: list[Any] = []
        changeset = view.get("changeset", q.data["changeset"]) if q.data.get("changeset") else None
        if changeset is not None:
            people = People(store, cfg)
            projects = sides.project_names(view, cfg)
            ops = [
                _op_view(o, store, people, projects, cfg, request=q.id, asked_at=changeset.data.get("created_at"))
                for o in changeset.data["ops"]
                if (o.get("op") or {}).get("op") not in own_ops
            ]
        return AskView(
            id=q.id,
            version=q.version,
            question=q.data.get("note") or "",
            state=q.data["state"],
            waiting=dispatcher.shown_waiting(q.data, cfg),
            created_at=str(q.data["created_at"]),
            changeset=q.data.get("changeset"),
            answer=answer,
            unanswered=conversation.unanswered(view, q),
            verdict=verdict,
            verdict_signal=standing.id if standing is not None else None,
            proposals=[
                SettingProposalView(id=p.id, version=p.version, **_pick(p.data, "key", "value", "why", "status"))
                for p in of("setting_proposal", q.id)
            ],
            reports=[
                ReportView(id=x.id, version=x.version, **_pick(x.data, "title", "text", "status"))
                for x in of("report", q.id)
            ],
            about=RecordRef(kind=place[0], id=place[1]) if place else None,
            opened_from=RecordRef(**q.data["opened_from"]) if q.data.get("opened_from") else None,
            thread=q.id if conversation.thread_of(q) == q.id else None,
            follow_ups=[view_of(r, follow=False) for r in conversation.thread_turns(view, q.id) if r.id != q.id]
            if follow and conversation.thread_of(q) == q.id
            else [],
            earlier_tries=[view_of(r) for r in earlier],
            side=q.data.get("side"),
            attachments=_attachments(view, q),
            pointed=_pointed_view(q),
            waiting_for_go=q.data.get("approval") == "required" and q.data["state"] == "needs_you",
            estimate_usd=q.data.get("estimate_usd"),
            reviewed=bool(changeset is not None and changeset.data.get("reviewed")),
            ops=ops,
        )

    @r.get("/asks")
    def asks() -> list[AskView]:
        view = store.read()
        # A thread the person continued is one row, its first ask, kept in the order of its latest message.
        asked = [
            q for q in view.list("request") if q.data["task"] == "ask" and conversation.thread_of(q) in (None, q.id)
        ]

        def latest(q: Any) -> str:
            made = (
                [str(r.data.get("created_at", "")) for r in conversation.thread_turns(view, q.id)]
                if q.data.get("thread")
                else []
            )
            return max([str(q.data.get("created_at", "")), *made])

        # A question asked again is one row too: its latest try, with the earlier ones in it. One that went on as a
        # record's conversation is on that record, and takes its earlier tries with it.
        questions = [tries for tries in asked_again.tries(asked) if conversation.about(tries[0]) is None]
        questions.sort(key=lambda tries: latest(tries[0]), reverse=True)
        return [view_of(now, earlier=before) for now, *before in questions[:LISTED]]

    @r.post("/asks/{request_id}/continue")
    def continue_ask(request_id: str) -> ContinuedView:
        """The person chose Continue in a conversation on an answer that asks them something. The ask becomes the first
        turn of a conversation on the record it was opened from, or a thread kept in Ask as one row. It starts no AI
        work and prices nothing; the person's reply is the first."""
        try:
            place = conversation.continue_ask(ws, store, cfg, request_id)
        except StoreError as err:
            raise HTTPException(status_code=404, detail=refusal_words(err)) from None
        events.wrote()
        if place is not None:
            return ContinuedView(about=RecordRef(kind=place[0], id=place[1]))
        return ContinuedView(thread=request_id)

    @r.get("/disclosure")
    def disclosure(
        kind: str,
        side: str | None = None,
        record_kind: str | None = None,
        record_id: str | None = None,
        project: str | None = None,
        level: str | None = None,
        words: str = "",
        task: str | None = None,
    ) -> DisclosureView:
        """What is shown before a message is sent: the side, what goes, the account that would answer, where its data
        goes, the price state and the ask-first amount. It calls no AI account and makes no request."""
        record = (record_kind, record_id) if record_kind and record_id else None
        if kind == submit_disclosure.TASK:
            if (
                not task
                or "/" not in task
                or task not in store.plugins.tasks
                or not store.plugins.active(task.split("/", 1)[0])
            ):
                raise HTTPException(status_code=404, detail=said("routes.there_is_no_such_work_to_start"))
            if record is not None and store.read().get(*record) is None:
                raise HTTPException(status_code=404, detail=said("routes.there_is_no_such_record_to_start"))
        elif kind not in submit_disclosure.KINDS:
            raise HTTPException(status_code=400, detail=said("routes.that_is_not_something_that_is_sent"))
        if kind == "conversation" and (
            record is None or record[0] not in conversation.KINDS or store.read().get(*record) is None
        ):
            raise HTTPException(status_code=404, detail=said("routes.there_is_no_such_record_to_talk"))
        from engine.ai.catalog import Catalogs

        catalogs = Catalogs(private_dir(store.path.parent) / "ai-catalog.json", cfg.ai.catalog_refresh_hours)
        if level not in (None, "open", "internal", "restricted"):
            raise HTTPException(status_code=400, detail=said("routes.that_is_not_a_level_of_privacy"))
        found = submit_disclosure.disclose(
            store, cfg, catalogs, kind, side=side, record=record, project=project, sensitivity=level, task=task
        )
        pointed = 0
        if kind in ("ask", "conversation") and words.strip():
            bound = {"task": "ask", "origin": "pm", "note": words, **({"side": found.side} if found.side else {})}
            if record is not None:
                bound["about"] = {"kind": record[0], "id": record[1]}
            pointed = len(pointed_parts.resolve(ws, store, cfg, bound, words[:4000]).read)
        return DisclosureView(
            kind=found.kind,  # type: ignore[arg-type]
            task=found.task,
            side=found.side,
            side_name=found.side_name,
            spans_every_side=found.spans_every_side,
            record=RecordRef(kind=found.record[0], id=found.record[1]) if found.record else None,
            account=found.account,
            data_path=found.data_path,  # type: ignore[arg-type]
            price_state=found.price_state,  # type: ignore[arg-type]
            confirm_above_usd=found.confirm_above_usd,
            go_needed=found.go_needed,
            level=found.level,  # type: ignore[arg-type]
            blocked_accounts=list(found.blocked),
            level_because=found.level_because,  # type: ignore[arg-type]
            level_side_name=found.level_side_name,
            history_results=found.history_results,
            parts=pointed,
        )

    @r.post("/records/{kind}/{record_id}/conversation/attach")
    @waits_outside
    async def attach(request: Request, kind: str, record_id: str, name: str) -> AttachedView:
        """Save one file or picture the person sent with a message, bound to the conversation's side, the way Hand in
        saves one. It reads a document as words (no AI) and keeps a picture to be read once the message is sent; a file
        that can't be used is kept in the person's files and named. Nothing is queued here."""
        _talkable(kind, record_id)
        cap = cfg.storage.files.max_file_mb * 1024 * 1024
        declared = request.headers.get("content-length")
        too_big = HTTPException(
            status_code=413, detail=said("routes.too_large", name=name, limit=cfg.storage.files.max_file_mb)
        )
        if declared and declared.isdigit() and int(declared) > cap:
            raise too_big
        data = await request.body()
        if len(data) > cap:
            raise too_big
        media_type = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
        try:
            found = conversation_attach.attach(
                ws,
                store,
                cfg,
                worker.router_factory(),
                kind,
                record_id,
                data,
                name=name,
                media_type=media_type,
                now=worker.now(),
            )
        except (StoreError, IntakeError) as err:
            raise HTTPException(status_code=400, detail=refusal_words(err)) from None
        events.wrote()
        return AttachedView(
            name=found.name, status=found.status, source=found.source, file=found.file, reason=found.reason
        )

    @r.get("/records/{kind}/{record_id}/conversation/sources")
    def conversation_sources_of(kind: str, record_id: str) -> ConversationSourcesView:
        """The saved inputs the conversation on a record drew on, each with where it came from and its side."""
        _talkable(kind, record_id)
        view = store.read()
        return ConversationSourcesView(
            sources=[
                ConversationSourceView(
                    source=d.source,
                    title=d.title,
                    origin=d.origin,  # type: ignore[arg-type]
                    side=d.side,
                    side_name=sides.side_name_of(view, cfg, d.side),
                    outside=d.outside,
                )
                for d in conversation_sources.drew_on(ws, store, cfg, kind, record_id)
            ]
        )

    @r.post("/records/{kind}/{record_id}/conversation")
    def say(kind: str, record_id: str, body: ConversationIn) -> Created:
        """Say something to the assistant about a to-do, question, person, project or calendar entry: it asks about the
        record or asks for something to be done to it. The work is estimated and waits for the person's go above the
        configured amount; what comes back is read at GET on this route."""
        try:
            made = conversation.say(
                store,
                kind,
                record_id,
                body.message,
                cfg=cfg,
                attached=body.attached,
                pictures=body.pictures,
                unused=[u.model_dump() for u in body.unused],
            )
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        worker.poke()
        events.wrote()
        return Created(id=made)

    @r.get("/records/{kind}/{record_id}/conversation")
    def talk(kind: str, record_id: str) -> ConversationView:
        """The conversation kept on a record: each message and what came of it, oldest first."""
        if kind not in conversation.KINDS:
            raise HTTPException(status_code=404, detail=said("routes.a_conversation_cant_be_about_that"))
        if store.read().get(kind, record_id) is None:
            raise HTTPException(
                status_code=404, detail=said("routes.no_such_record_there", kind=kind, record_id=record_id)
            )
        return ConversationView(
            kind=kind,
            id=record_id,
            turns=[view_of(q) for q in conversation.turns(store.read(), kind, record_id)],
        )

    def _talkable(kind: str, record_id: str) -> None:
        if kind not in conversation.KINDS:
            raise HTTPException(status_code=404, detail=said("routes.a_conversation_cant_be_about_that"))
        if store.read().get(kind, record_id) is None:
            raise HTTPException(
                status_code=404, detail=said("routes.no_such_record_there", kind=kind, record_id=record_id)
            )

    @r.get("/records/{kind}/{record_id}/conversation/work")
    def work_step(kind: str, record_id: str, side: str) -> ScopedStepView:
        """What is shown before the discussion becomes work on a side: the instruction (the person's own latest
        message),
        the originals that may go and the ones that stay out, and what stays private. Nothing is made."""
        _talkable(kind, record_id)
        try:
            found = conversation_scope.step(ws, store, cfg, kind, record_id, side)
        except StoreError as err:
            raise HTTPException(status_code=400, detail=refusal_words(err)) from None
        return ScopedStepView(
            side=found.side,
            side_name=found.side_name,
            instruction=found.instruction,
            goes=[
                ScopedOriginalView(source=d.source, title=d.title, origin=d.origin, outside=d.outside)
                for d in found.goes
            ],  # type: ignore[arg-type]
            stays_out=[ScopedStayingOutView(title=t) for t in found.stays_out],
            messages=found.messages,
            answers=found.answers,
        )

    @r.post("/records/{kind}/{record_id}/conversation/work")
    def make_work(kind: str, record_id: str, body: ScopedWorkIn) -> ScopedWorkMade:
        """Make work on one side from the confirmed instruction and the ticked originals only. The server checks each
        original again against what the discussion drew on and what that side may read; the discussion stays open."""
        _talkable(kind, record_id)
        try:
            made = conversation_scope.make(
                ws,
                store,
                cfg,
                kind,
                record_id,
                side=body.side,
                instruction=body.instruction,
                originals=body.originals,
                now=worker.now().isoformat(),
            )
        except StoreError as err:
            raise HTTPException(status_code=400, detail=refusal_words(err)) from None
        worker.poke()
        events.wrote()
        return ScopedWorkMade(
            request=made, side=body.side, side_name=sides.side_name_of(store.read(), cfg, body.side) or ""
        )

    def mark(kind: str, record_id: str, read_version: int, status: str) -> None:
        try:
            with store.transaction() as tx:
                if tx.get(kind, record_id) is None:
                    raise HTTPException(
                        status_code=404, detail=said("routes.there_is_no_kind_recordid", kind=kind, record_id=record_id)
                    )
                tx.update(kind, record_id, {"status": status}, _PM, read_version=read_version)
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.wrote()

    @r.post("/setting-proposals/{proposal_id}/apply")
    def apply_proposal(proposal_id: str, body: ProposalApply) -> SettingsSaved:
        proposal = store.read().get("setting_proposal", proposal_id)
        if proposal is None:
            raise HTTPException(
                status_code=404, detail=said("routes.there_is_no_suggestion_proposalid", proposal_id=proposal_id)
            )
        if proposal.data["status"] != "open" or proposal.version != body.read_version:
            raise HTTPException(status_code=409, detail=said("routes.that_suggestion_changed_since_you_saw_it"))
        try:
            saved = config_screens.save(
                ws,
                cfg,
                store,
                changes={proposal.data["key"]: proposal.data["value"]},
                reset=[],
                read_fingerprint=body.fingerprint,
                env=dict(os.environ),
            )
        except config_screens.SettingsConflict as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        except StoreError as err:
            raise HTTPException(status_code=400, detail=refusal_words(err)) from None
        mark("setting_proposal", proposal_id, proposal.version, "applied")
        return SettingsSaved(
            changes=[SettingChangeView(**c) for c in saved.changes],
            fingerprint=saved.fingerprint,
            needs_restart=bool(saved.changes) and worker.needs_restart(),
        )

    @r.post("/setting-proposals/{proposal_id}/dismiss")
    def dismiss_proposal(proposal_id: str, body: ReadVersion) -> Created:
        mark("setting_proposal", proposal_id, body.read_version, "dismissed")
        return Created(id=proposal_id)

    @r.post("/reports/{report_id}/sent")
    def report_sent(report_id: str, body: ReadVersion) -> Created:
        mark("report", report_id, body.read_version, "sent")
        return Created(id=report_id)

    @r.post("/reports/{report_id}/dismiss")
    def report_dismiss(report_id: str, body: ReadVersion) -> Created:
        mark("report", report_id, body.read_version, "dismissed")
        return Created(id=report_id)

    return r


def _pick(data: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {k: data.get(k) for k in keys}
