"""An answer or a correction to a question must change something (design 6.8, 6.32).

When the person answers a question, or asks for a change to one, the words go to the assistant as a note about that
question. A run that ends with nothing applied (no op applied or held, no setting suggested) is a silent stop: the
person said something and nothing followed. So the first such run goes back to the assistant once, told so, and a second
one stops with a Today line that quotes the person's words and asks them to look. Nothing is returned more than once,
and the return never runs on a stronger tier. A run on an answer that points at something that wasn't read is no
silent stop: the question is open again and the references are named where the person sees it (`answer_pointed`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from engine import redo
from engine.origin import from_outside, written_from_outside
from engine.storage import Store, WriteContext

#: The routes whose note is the person's answer or correction to a question.
ROUTES = ("answered", "answered_for", "change_requested")
#: Questions whose answer is itself the change (who an item belongs to, a held op's release): no note adds one.
SELF_ACTING = ("owner", "held-op", "away", "document_author")
#: What the assistant is told when its run on the person's words changed nothing.
RETURN_LINE = (
    "The person's answer to {title} changed nothing: make the change it asks for (a record, a setting or a "
    "learning), or ask the person if it is unclear."
)

_ENGINE = WriteContext(actor="engine", trust="trusted", op="answer.effect")


def question_of(store: Store, request: dict[str, Any]) -> Any | None:
    """The question a request handles the person's answer or correction to, or None for any other request."""
    return judged_question(store.read(), request)


def judged_question(reader: Any, request: dict[str, Any]) -> Any | None:
    """`question_of`, read from any reader of the records."""
    if request.get("task") != "notes" or request.get("origin") != "pm" or not request.get("source"):
        return None
    about = request.get("about") or {}
    if about.get("kind") != "question":
        return None
    source = reader.get("source", request["source"])
    if source is None or source.data.get("kind") not in {f"note:{route}" for route in ROUTES}:
        return None
    question = reader.get("question", about["id"])
    if question is None or (question.data.get("resolves") or {}).get("kind") in SELF_ACTING:
        return None
    return question


def judging_answer(reader: Any, request_id: str, question_id: str) -> bool:
    """Whether the run on `request_id` is the one judging the person's answer to `question_id`: the answer is stored
    when the person gives it, and this run decides whether it settles the question. A run that finds it doesn't (a
    "yes please" to an either-or question) rewords the question, which leaves it open with no answer."""
    request = reader.get("request", request_id)
    found = judged_question(reader, request.data) if request is not None else None
    if found is None or found.id != question_id:
        return False
    source = reader.get("source", request.data["source"])
    return source.data.get("kind") in ("note:answered", "note:answered_for")


def changed(store: Store, request_id: str, changeset_id: str) -> bool:
    """Whether the run changed anything: an op applied or held for the person (a record, a setting or a learning kept),
    or a setting suggested. A changeset with no such op, only words saying what should happen, changed nothing."""
    return changed_in(store.read(), request_id, changeset_id)


def changed_in(reader: Any, request_id: str, changeset_id: str) -> bool:
    """`changed`, read from any reader of the records (the transaction that keeps the change, among them)."""
    cs = reader.get("changeset", changeset_id)
    if cs is not None and any(o.get("status") in ("applied", "held") for o in cs.data["ops"]):
        return True
    return any(p.data.get("request") == request_id for p in reader.list("setting_proposal"))


def _settles(reader: Any, changeset_id: str, question_id: str) -> bool:
    """Whether the run closed the question with `question.done` (applied, or held for the person), or reworded it."""
    cs = reader.get("changeset", changeset_id)
    return cs is not None and any(
        o.get("status") in ("applied", "held")
        and o["op"].get("op") in ("question.done", "question.update")
        and o["op"].get("id") == question_id
        for o in cs.data["ops"]
    )


def _reopen(tx: Any, request: Any, question_id: str, changeset_id: str) -> None:
    """Take the stored answer back when the run that judged it neither closed the question nor reworded it: the
    question is open again (or sent again) with no answer. The words stay in the history and in the person's note."""
    question = tx.get("question", question_id)
    if question is None or question.data["status"] != "answered" or not judging_answer(tx, request.id, question_id):
        return
    if _settles(tx, changeset_id, question_id):
        return
    tx.update(
        "question",
        question_id,
        {
            "status": "sent" if question.data.get("sent_at") else "open",
            "answer": None,
            # Which judged answer left it open on references that weren't read, so they are shown beside it.
            "kept_open_by": request.id if (request.data.get("pointed") or {}).get("unread") else None,
        },
        _ENGINE,
        read_version=question.version,
    )


def reopen_with(tx: Any, request_id: str, changeset_id: str) -> None:
    """Called inside the transaction that keeps a run's change, so no stop can come between the change and this. When
    the run on the person's answer changed something else without settling the question, or the answer points at
    something that wasn't read, the question is open again with no answer; in the second case the change is also
    marked reviewed, since there was nothing to settle. A run that changed nothing at all is left to `after_run`."""
    request = tx.get("request", request_id)
    question = judged_question(tx, request.data) if request is not None else None
    if question is None:
        return
    if changed_in(tx, request_id, changeset_id):
        _reopen(tx, request, question.id, changeset_id)
    elif (request.data.get("pointed") or {}).get("unread") and judging_answer(tx, request_id, question.id):
        cs = tx.get("changeset", changeset_id)
        tx.update("changeset", changeset_id, {"reviewed": True, "reviewed_by": "app"}, _ENGINE, read_version=cs.version)
        _reopen(tx, request, question.id, changeset_id)


def after_run(store: Store, request: Any, changeset_id: str, now: datetime) -> bool:
    """Called once a run on a request was applied. For a request that handles an answer or correction to a question
    and whose run changed nothing: the first time, the request is redone by a new one that tells the assistant so; the
    second time, it stops for the person (Today says so). Returns whether it did either."""
    question = question_of(store, request.data)
    if question is None:
        return False
    if changed(store, request.id, changeset_id):
        return False  # reopened, when it settled nothing, with the change itself (`reopen_with`)
    if (request.data.get("pointed") or {}).get("unread") and judging_answer(store.read(), request.id, question.id):
        # The answer points at something that wasn't read, so there was nothing to settle: the question was opened again
        # with the change itself (`reopen_with`), and the references are named beside it. Nothing is redone and nothing
        # is called a silent stop.
        return False
    with store.transaction() as tx:
        cs = tx.get("changeset", changeset_id)
        tx.update("changeset", changeset_id, {"reviewed": True, "reviewed_by": "app"}, _ENGINE, read_version=cs.version)
        cur = tx.get("request", request.id)
        if request.data.get("returned_from"):
            _reopen(tx, request, question.id, changeset_id)
            tx.update(
                "request",
                request.id,
                {
                    "state": "needs_you",
                    "no_effect": True,
                    "waiting": "Nothing changed after your answer. Look at what it asked for.",
                },
                _ENGINE,
                read_version=cur.version,
            )
            return True
        # The line stands among the person's own words, so a title from outside is never quoted in it: the question is
        # in the packet with its words marked, and its id says which one.
        title = " ".join(str(question.data["title"]).split())
        strange = from_outside(tx, question) or written_from_outside(tx, question, "title")
        line = RETURN_LINE.format(title=f"question {question.id}" if strange else f"“{title}”")
        # What the person typed beside pasted text is the request's note, so it goes with the line. The person asked for
        # nothing new, so the account they picked for it stays.
        picked = {"use": request.data["use"]} if request.data.get("use") else {}
        redone = redo.again_in(tx, cur, line, _ENGINE, now, returned_from=request.id, **picked)
        tx.update(
            "request",
            request.id,
            {"state": "done", "waiting": None, "superseded_by": redone},
            _ENGINE,
            read_version=cur.version,
        )
    return True
