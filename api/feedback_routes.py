"""API routes for Send feedback (design 7, Help): the last failures the person may add, masked; what a problem report,
an idea or the alpha's numbers would carry; and the send."""

from __future__ import annotations

import os
from collections.abc import Callable

from fastapi import APIRouter, HTTPException

from api.schemas import (
    AlphaNumbers,
    AnswersSentBack,
    CheckCount,
    FeedbackProblem,
    FeedbackProblems,
    Ok,
    ReportFacts,
    ReportSend,
    ReportSent,
    ScreenErrorIn,
    SlowIncident,
)
from api.scoped import read_scoped, waits_outside
from engine import (
    alpha_measures,
    app_log,
    content_log,
    failing_steps,
    problems,
    report_send,
    run_record,
    screen_errors,
    slow_screens,
)
from engine.config import Config, ConfigError, load_config
from engine.reminder_content import own_address
from engine.route_words import said
from engine.sides import word
from engine.storage import Store
from engine.today import zone
from engine.worker import Worker
from engine.workspace import Workspace


def build_feedback_router(ws: Workspace, cfg: Config, store: Store, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))
    errors_seen = screen_errors.ScreenErrors()

    @r.post("/screen-errors")
    def note_screen_error(body: ScreenErrorIn) -> Ok:
        """Write an error in the screens to the app's log: its kind and its place in the code, a few lines at most."""
        errors_seen.note(body.way, body.kind, body.code, [(p.file, p.line, p.column) for p in body.places])
        return Ok(ok="noted")

    def _scrubbed_details(shown: str, room: int = 0) -> str:
        """The details the person was shown, passed through the same scrub and limit again before they leave."""
        with store.read_scope():
            hide = problems.masker_for(ws, store, cfg)
        return report_send.details_text(
            shown, masker=hide, folders={str(ws.root): "<workspace>"}, limit=report_send.LIMITS["details"] - room
        )

    def _without_private() -> Callable[[str], tuple[str, int]]:
        """What takes out of a report part each line that may hold the person's material: kept answers, round
        reasons, failed runs' error text and the content log, read once for the report."""
        with store.read_scope():
            material = problems.private_material(store, current(), worker.now())
            hide = problems.masker_for(ws, store, cfg)
        material += content_log.said_in(_content_log_text())
        removed = word(current(), "report.removed_line")
        return lambda text: report_send.without_private(text, material, removed, hide)

    def _content_log_text() -> str:
        """The private content log's newest file, which can hold the assistant's words; empty when there is none."""
        try:
            return app_log.content_path(ws).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def current() -> Config:
        """The settings as the files hold them now, so a change to how far back or how many applies at once."""
        try:
            return load_config(ws.config_dir, env=dict(os.environ))
        except ConfigError:
            return cfg

    @r.get("/feedback/problems")
    def feedback_problems() -> FeedbackProblems:
        """The failures of the last `ui.feedback_problem_days` days, newest first and at most `ui.feedback_problem_max`:
        failed AI calls, account checks and source reads, and errors in the app. Each has when, what was being done,
        the account's service, adapter and program version, the request's settings, the status and the error kind;
        never the service's own words. A failure that happened again is one line with how many times and when first and
        last. Secrets, addresses, paths and the names of the workspace's own people, projects and files are masked;
        nothing the person wrote or read is in it. With them, for each kind of work, how often answers were sent back
        in the same days and by which checks. The app sends nothing: the person sends it."""
        live = current()
        here = zone(live)
        found = problems.recent(ws, store, live, worker.now())
        return FeedbackProblems(
            days=live.ui.feedback_problem_days,
            answers=[
                AnswersSentBack(
                    what=a.what,
                    read=a.read,
                    sent_back_once=a.once,
                    sent_back_more=a.more,
                    stronger=a.stronger,
                    checks=[CheckCount(name=name, count=count) for name, count in a.checks],
                )
                for a in problems.sent_back(store, live, worker.now())
            ],
            problems=[
                FeedbackProblem(
                    at=p.at.astimezone(here),
                    doing=p.doing,
                    what=p.what,
                    service=p.service,
                    adapter=p.adapter,
                    program_version=p.program_version,
                    params=p.params,
                    status=p.status,
                    error_kind=p.error_kind,
                    text=p.text,
                    count=p.count,
                    first=p.first.astimezone(here) if p.first is not None and p.count > 1 else None,
                )
                for p in found
            ],
        )

    @r.get("/alpha-measures")
    def alpha_numbers() -> AlphaNumbers:
        """The alpha's five numbers for this person, from the records on this computer: days used in the first week,
        cost per day, corrections per day, drafts sent as written and edited, and minutes from install to a first
        result. Nothing is sent: sharing them is the person's own Send in the form that shows them."""
        here = zone(current())
        with store.read_scope():
            found = alpha_measures.alpha_measures(store.read(), worker.now(), here)
        return AlphaNumbers(
            since=found.since,
            until=found.until,
            days_so_far=found.days_so_far,
            complete=found.complete,
            days_used=found.days_used,
            cost_per_day=found.cost_per_day,
            corrections_per_day=found.corrections_per_day,
            sent_as_written=found.sent_as_written,
            sent_edited=found.sent_edited,
            first_result_minutes=found.first_result_minutes,
        )

    @r.get("/report/facts")
    def report_facts(kind: report_send.Kind = "problem") -> ReportFacts:
        """What goes to the makers besides the person's words and the problem lines: the app's version, the operating
        system, the person's own address when their record holds one, to offer as the reply address, and, for a
        problem only, the technical details a report would carry, the assistant's last answer and the slow screens it
        may offer. For the other kinds nothing of those is read. Whether a report address is set says whether the
        form is offered. Nothing is sent."""
        with store.read_scope():
            mine = own_address(store.read(), cfg.workspace.user.person)
        plain = ReportFacts(
            enabled=report_send.address(cfg.ui.report_to) is not None,
            version=run_record.build_text(),
            system=report_send.system_text(),
            words_max=report_send.LIMITS["words"],
            reply_to=mine,
        )
        if kind != "problem":
            return plain
        with store.read_scope():
            kept = problems.last_stopped_answer(store, current(), worker.now())
            details = report_send.details_for(ws, store, cfg, answer_offered=kept is not None)
        details, removed_lines = _without_private()(details)
        with store.read_scope():
            slow = [
                SlowIncident(
                    fingerprint=o.fingerprint,
                    screen=o.screen,
                    name=o.name,
                    seconds=o.seconds,
                    title=o.title,
                    text=o.text,
                )
                for o in slow_screens.offers(ws, cfg, store)
            ]
        answer = report_send.answer_block(kept[1], kept[0].date().isoformat()) if kept is not None else ""
        return plain.model_copy(
            update={"details": details, "answer": answer, "removed_lines": removed_lines, "slow_screens": slow}
        )

    @r.post("/report/send")
    @waits_outside
    def report_send_now(body: ReportSend) -> ReportSent:
        """Send what the person approved, once, to the configured address, named as the kind it is: their words, the
        reply address, the version and system, and, for a problem only, the problem lines as shown. It never raises for
        a service that did not take it; the answer says why, and the screen offers Try again and a copy."""
        to = report_send.address(cfg.ui.report_to)
        if to is None:
            raise HTTPException(status_code=404, detail=said("routes.report_a_problem_isnt_set_up_here"))
        if body.kind != "problem":
            # An idea or the numbers carry only the words, whatever else was posted, and are no report of a fault, so
            # what Today offers to report stays.
            done = report_send.send(
                to,
                kind=body.kind,
                words=body.words.strip(),
                reply_to=body.reply_to.strip(),
                version=run_record.build_text(),
                problems="",
            )
            return ReportSent(ok=done.ok, why=done.why)
        answer = ""
        if body.include_answer:
            # Only the preview this server made goes: a block it didn't make, or one older than the newest, is refused.
            kept = problems.last_stopped_answer(store, current(), worker.now())
            shown = report_send.answer_block(kept[1], kept[0].date().isoformat()) if kept is not None else ""
            if not shown or body.answer_block != shown:
                raise HTTPException(status_code=409, detail=said("routes.the_answer_shown_is_no_longer_the"))
            answer = shown
        # Nothing of the assistant's or a service's words leaves in the problem lines or the details, whatever the
        # screen sent: a line that may hold it goes as "removed", and the rest is sent, so a report is never lost.
        cut = _without_private()
        problems_out, from_problems = cut(body.problems)
        details_out, from_details = cut(body.details if body.include_details else "")
        room = report_send.ANSWER_MAX + report_send.ANSWER_HEADING_ROOM if body.answer_block else 0
        # A slow-screen incident the person left in is worded here, once, from the incidents still unsent; a name the
        # app doesn't know, or one already sent, adds nothing.
        with store.read_scope():
            chosen = {o.fingerprint: o for o in slow_screens.offers(ws, cfg, store)}
        taken = [chosen[f] for f in dict.fromkeys(body.slow) if f in chosen]
        problems_out = "\n\n".join(part for part in (problems_out, *(o.text for o in taken)) if part)
        done = report_send.send(
            to,
            words=body.words.strip(),
            reply_to=body.reply_to.strip(),
            version=run_record.build_text(),
            problems=problems_out,
            details=report_send.with_answer(
                _scrubbed_details(details_out, room=room) if body.include_details else "", answer
            ),
        )
        if done.ok and taken:
            slow_screens.mark_reported(ws, [o.fingerprint for o in taken])
        if done.ok:
            # A report went: Today stops offering one for the last run's end and for what keeps failing now.
            run_record.set_aside_ended(ws)
            failing_steps.set_aside(ws)
        return ReportSent(ok=done.ok, why=done.why, removed_lines=from_problems + from_details)

    @r.post("/report/ended/seen")
    def ended_seen() -> Ok:
        """The person set aside Today's line about the last run ending without quitting: it is no longer offered."""
        run_record.set_aside_ended(ws)
        return Ok(ok="seen")

    @r.post("/report/failing/seen")
    def failing_seen() -> Ok:
        """The person set aside Today's line about background work that keeps failing: it is offered again only once
        that work has gone well and fails again."""
        failing_steps.set_aside(ws)
        return Ok(ok="seen")

    return r
