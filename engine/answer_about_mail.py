"""An answer about a message the assistant couldn't place reads that message again (design 6.8, 6.35).

"Is this email really from you?" is asked instead of handling the message, so the person's answer is what was missing,
not a note of its own. The message's request is queued again as it was, about the question and with the answer as the
person's note (`redo.again_in`): the message stays outside content, and only what the person typed is theirs. That one
run takes the place of the one that would have read the answer alone, and the answer settles the question.

Which answers do so is narrowed by what is recorded, never by the words: the question was asked of the person while the
message was read, and the assistant said it asks who the message is from, or it is all that came of the message. What
the answer means for the message is the assistant's to judge."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from engine import redo, reversal
from engine.answer_effect import reads_again
from engine.storage import StoreError, WriteContext

_PM = WriteContext(actor="pm", trust="trusted", op="question.answer")
_UNDO = WriteContext(actor="pm", trust="trusted", op="undo")
#: What a reading leaves that records nothing: its remarks.
_RECORDS_NOTHING = ("note",)
#: Why what a reading left waiting is let go when the answer it was read with is taken back.
ANSWER_UNDONE = "You took back the answer this came from."


def _asked_by(view: Any, question: Any) -> dict[str, Any] | None:
    """The change that asked the question, or None."""
    first = next(iter(view.ledger(kind="question", record_id=question.id)), None)
    change = view.get("changeset", first["changeset"]) if first and first["changeset"] else None
    return change.data if change is not None else None


def _mail_of(view: Any, question: Any, pm: str | None) -> Any | None:
    """The request that read the message a question is about, when an answer to it reads that message again."""
    asked = question.data
    if asked["to"] != pm or asked.get("resolves") or not asked.get("source"):
        return None
    source, change = view.get("source", asked["source"]), _asked_by(view, question)
    request = view.get("request", change["request"]) if change is not None else None
    if source is None or source.data["trust"] == "trusted" or request is None:
        return None
    if request.data["task"] != "notes" or request.data.get("source") != source.id or request.data.get("dismissed"):
        return None
    came = [o for o in change["ops"] if o["status"] in ("applied", "held")]
    made = next((o for o in came if {"kind": "question", "id": question.id} in (o.get("records") or [])), None)
    if made is None:
        return None
    if made["op"].get("asks_about") == "sender":
        return request
    alone = all(o is made or o["op"]["op"] in _RECORDS_NOTHING for o in came)
    # A question about something on file changes that record; a message's own question is about the message.
    of_mail = bool(source.data.get("watched")) and not (made["op"].get("would_change") or {}).get("record")
    return request if alone and of_mail else None


def _latest(view: Any, question: Any) -> Any | None:
    """The latest reading an answer to this question started, unless it was taken back."""
    found = [r for r in view.find("request", {"source": question.data.get("source")}) if not r.data.get("dismissed")]
    about = [r for r in found if (r.data.get("about") or {}).get("id") == question.id and reads_again(view, r.data)]
    return max(about, key=lambda r: str(r.data["created_at"])) if about else None


def answer(
    store: Any, cfg: Any, question_id: str, text: str, *, brought: bool = False, now: datetime | None = None
) -> str | None:
    """Store the person's answer and queue the message it is about to be read again with it, in one step. Returns the
    request; the one already there when the same answer is given twice. None, with nothing written, for a question
    whose answer is read as any other, and for a change of an answer that was read already."""
    from engine.dispatcher import signal_in
    from engine.names import People

    now, words = now or datetime.now(UTC), text.strip()
    pm = People(store, cfg).pm
    with store.transaction() as tx:
        start = tx.ledger_position()
        question = tx.get("question", question_id)
        mail = _mail_of(tx, question, pm) if question is not None else None
        if mail is None or not words:
            return None
        if question.data["status"] == "answered":
            before = _latest(tx, question)
            if before is None:
                return None
            if before.data.get("note") == words:
                return before.id
            if before.data.get("changeset") or before.data["state"] == "running":
                return None
            gone = {"state": "done", "dismissed": True, "dismissed_from": before.data["state"], "waiting": None}
            tx.update("request", before.id, gone, _PM, read_version=before.version)
        kept = {"status": "answered", "answer": text}
        tx.update("question", question.id, kept, _PM, read_version=question.version)
        about = {"about": {"kind": "question", "id": question.id}, **({"note_brought": True} if brought else {})}
        made = redo.again_in(tx, mail, words, _PM, now, **about)
        said = " ".join(words.split())
        change = mail.data.get("changeset")
        signal_in(
            tx, cfg, "answered_assistant", [question.id], said, now, changeset=change, from_entry=start, pasted=brought
        )
    return made


def reads(view: Any, question_id: str) -> bool:
    """Whether the person's answer to a question had its message read again, and stands."""
    question = view.get("question", question_id)
    return question is not None and question.data["status"] == "answered" and _latest(view, question) is not None


def _answered_since(view: Any, question_id: str, reading: Any) -> list[Any]:
    """The requests that read what the person answered after this reading of the message, newest first."""
    about = {"kind": "question", "id": question_id}
    found = [
        r
        for r in view.find("request", {"origin": "pm", "task": "notes"})
        if r.data.get("about") == about and not r.data.get("dismissed") and r.id != reading.id
    ]
    return sorted(found, key=lambda r: str(r.data["created_at"]), reverse=True)


def take_back(store: Any, question_id: str) -> None:
    """Undo an answer that had its message read again: the question is asked again, and what came of that reading is
    undone, or the reading doesn't run. An answer the person changed after it was read goes with it: its own reading is
    undone too, or doesn't run. All of it or, when something of it changed since or the assistant is reading just now,
    none."""
    from engine.dispatcher import being_sent, close_held_in, undo_changeset_in

    with store.transaction() as tx:
        question = tx.get("question", question_id)
        request = _latest(tx, question)
        signal = reversal.signal_of(tx, ("answered_assistant",), "question", question_id)
        if request is None or signal is None:
            raise StoreError(reversal.NOTHING)
        change = request.data.get("changeset")
        if not change:
            after = [reversal.take_back_in(store, tx, signal, _UNDO)]
        else:
            after = []
            for reading in (*_answered_since(tx, question_id, request), request):
                if made := reading.data.get("changeset"):
                    report, rest = undo_changeset_in(store, tx, made)
                    if report.skipped or report.left:
                        raise StoreError(reversal.CHANGED)
                    close_held_in(tx, tx.get("changeset", made), ANSWER_UNDONE)
                    after.append(rest)
                elif reading.data["state"] == "running" or being_sent(tx, reading.id):
                    raise StoreError(reversal.STARTED)
                cur = tx.get("request", reading.id)
                gone = {"state": "done", "dismissed": True, "dismissed_from": cur.data["state"], "waiting": None}
                tx.update("request", cur.id, gone, _UNDO, read_version=cur.version)
            asked = tx.get("question", question_id)
            again = {"status": "sent" if asked.data.get("sent_at") else "open", "answer": None}
            tx.update("question", asked.id, again, _UNDO, read_version=asked.version)
            for said in tx.find("signal", {"kind": "answered_assistant"}):
                if reversal.live(said) and question_id in said.data["refs"]:
                    after.append(reversal.take_signal_back_in(store, tx, said.id, _UNDO))
    for step in after:
        step()
