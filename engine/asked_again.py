"""Asking the assistant again after a try that stopped (design 6.12, 6.32). A request that stopped, with no go to give,
is no longer in the assistant's hands: the thing it was for may be asked for again, and the new request takes the place
of the stopped one, so one thing never has two requests waiting. A question asked again in the same words stands once,
under its latest try, with the earlier ones kept inside it."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from engine.storage import WriteContext

_REPLACED = WriteContext(actor="engine", trust="trusted", op="request.replaced")


def stopped(request: dict[str, Any]) -> bool:
    """Whether a request came to a stop with nothing but another try to go on with: it failed, or it needs the person
    for something other than their go on its cost."""
    state = request["state"]
    return state == "failed" or (state == "needs_you" and request.get("approval") != "required")


def in_hand(request: dict[str, Any]) -> bool:
    """Whether the assistant still has a request, or it waits for the person's go."""
    return request["state"] in ("queued", "running") or (request["state"] == "needs_you" and not stopped(request))


def note_of(requests: Iterable[Any]) -> str | None:
    """What the person said in the latest of the tries that stopped, for the new one when they say nothing more."""
    said = [r for r in requests if stopped(r.data) and r.data.get("note")]
    return max(said, key=lambda r: str(r.data["created_at"])).data["note"] if said else None


def replace(tx: Any, requests: Iterable[Any], made: str) -> None:
    """Close the tries that stopped, each naming the request asked for in its place, in the same write that makes it."""
    for request in requests:
        if request.id == made or not stopped(request.data):
            continue
        done = {"state": "done", "waiting": None, "cause": None, "stopped_answer": None, "superseded_by": made}
        tx.update("request", request.id, done, _REPLACED, read_version=request.version)
        tx.redact_ledger("request", request.id, ["stopped_answer"])


def _words(request: Any) -> str:
    return " ".join(str(request.data.get("note") or "").split())


def typed_again(view: Any, words: str, side: str | None) -> str | None:
    """The latest question the person asked in the same words on the same side that got no answer: typing it afresh is
    another try at it, as pressing Ask again is. One that was answered stays a question of its own, since the same words
    may be asked again another day; so does one the assistant still has, and one that is part of a conversation."""
    from engine import conversation

    plain = " ".join(words.split()).casefold()
    asked = [q for q in view.list("request") if q.data.get("task") == "ask"]
    # One that was tried again since stands or falls with that try: when it got its answer, so did the question.
    tried_since = {q.data.get("asked_before") or q.data.get("previous") for q in asked}
    same = [
        q
        for q in asked
        if q.id not in tried_since
        and q.data.get("origin") == "pm"
        and q.data.get("side") == side
        and not q.data.get("opened_from")
        and conversation.thread_of(q) is None
        and _words(q).casefold() == plain
        and (
            stopped(q.data)
            or (
                q.data["state"] in ("review", "done")
                and conversation.unanswered(view, q) not in (None, "changed", "taken_back")
            )
        )
    ]
    return max(same, key=lambda q: str(q.data["created_at"])).id if same else None


def tries(asked: Iterable[Any]) -> list[list[Any]]:
    """The questions, each with every try at it: one that asks an earlier one again (`previous`, `asked_before`) in the
    same words is a try at the same question, however often it was pressed. Newest try first in each. A question that
    became a conversation keeps a place of its own, since its later messages are there."""
    found = {q.id: q for q in asked}

    def first(q: Any) -> str:
        seen = {q.id}
        while (earlier := found.get(q.data.get("asked_before") or q.data.get("previous") or "")) is not None:
            if earlier.id in seen or earlier.data.get("thread") or _words(earlier).casefold() != _words(q).casefold():
                break
            seen.add(earlier.id)
            q = earlier
        return q.id

    groups: dict[str, list[Any]] = {}
    for q in found.values():
        groups.setdefault(first(q), []).append(q)
    return [sorted(g, key=lambda q: str(q.data.get("created_at", "")), reverse=True) for g in groups.values()]
