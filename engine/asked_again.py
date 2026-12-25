"""Asking the assistant again after a try that stopped (design 6.12, 6.32). A request that stopped, with no go to give,
is no longer in the assistant's hands: the thing it was for may be asked for again, and the new request takes the place
of the stopped one, so one thing never has two requests waiting."""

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
