"""One way to reverse an act the person took on a screen (design 6.22, 7.20).

An act that records a correction writes everything it does and the correction's `signal` in one transaction, and the
signal keeps where the ledger stood before the act (`from_entry`). So the act's own ledger entries are the ones between
that place and the signal's, and nothing has to be guessed to take it back:

- every record the act changed gets back the values it had, read from those entries (who did it, who reported it, the
  words it waited with), or the Undo is refused when one of those fields was changed since;
- a request the act made or queued is let go or put back, and only while the assistant hasn't started on it;
- the act's signals, those exact ones, say they were taken back, what they taught is no longer used and learning that
  hasn't run is cancelled (`learn.net_signal_in`).

An act records its signal last, with `signal_in(..., from_entry=...)`, and its Undo calls `take_back_in`. An act that
runs through a changeset has the changeset's own Undo instead (`engine.applier.undo`)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from engine import learn
from engine.knowledge import KINDS
from engine.storage import StoreError, WriteContext

#: What a signal's note says once the person took back the act that recorded it.
TAKEN_BACK = "taken back"
#: Why knowledge an undone correction taught is no longer used.
UNDONE_REASON = "Its correction was undone"
STARTED = "The assistant has started on it, so it can't be taken back."
NOTHING = "There is nothing to take back any more."
CHANGED = "It was changed since, so it stays as it is now."

#: The states of a request the assistant hasn't started on, or that stopped before anything came of it.
_NOT_STARTED = ("queued", "needs_you", "failed")


def live(signal: Any) -> bool:
    """Whether a signal still counts: one whose act was taken back doesn't."""
    return signal.data.get("note") != TAKEN_BACK


def _place(view: Any, signal: Any) -> int:
    """Where in the ledger a signal was recorded: the last entry of its making."""
    return max(e["seq"] for e in view.ledger(kind="signal", record_id=signal.id) if e["version"] == 1)


def signal_of(view: Any, kinds: tuple[str, ...], kind: str, record_id: str) -> Any | None:
    """The live signal, of one of these kinds, of the latest act that wrote this record; None when no act that recorded
    one did."""
    places = [e["seq"] for e in view.ledger(kind=kind, record_id=record_id)]
    found = [s for k in kinds for s in view.find("signal", {"kind": k}) if live(s)]
    acts = [(_place(view, s), s) for s in found if s.data.get("from_entry") is not None]
    of_it = [(at, s) for at, s in acts if any(s.data["from_entry"] < place < at for place in places)]
    return max(of_it, key=lambda pair: pair[0])[1] if of_it else None


def drop_taught_in(tx: Any, entries: set[str], w: WriteContext) -> None:
    """Stop using what an undone correction taught, as "That's wrong" does: each entry still in use is set aside."""
    for entry in sorted(entries):
        found = next((f for kind in KINDS if (f := tx.get(kind, entry)) is not None), None)
        if found is not None and found.data.get("status") == "active":
            fields = {"status": "discarded", "discard_reason": UNDONE_REASON}
            tx.update(found.kind, found.id, fields, w, read_version=found.version)


def take_signal_back_in(store: Any, tx: Any, signal_id: str, w: WriteContext) -> Callable[[], None]:
    """Take one correction back: it no longer counts, and what it taught or would have taught is not used. Returns what
    is left to do once the transaction has ended."""
    signal = tx.get("signal", signal_id)
    if signal is None or not live(signal):
        return lambda: None
    tx.update("signal", signal.id, {"note": TAKEN_BACK}, w, read_version=signal.version)
    drop_taught_in(tx, set(signal.data.get("learned") or []), replace(w, op="undo.learned"))
    return learn.net_signal_in(store, tx, signal.id)[1]


def take_signal_back(store: Any, signal_id: str, w: WriteContext) -> None:
    """`take_signal_back_in` in a transaction of its own, for an act whose other changes its Undo puts back itself."""
    with store.transaction() as tx:
        after = take_signal_back_in(store, tx, signal_id, w)
    after()


def take_back_in(store: Any, tx: Any, signal: Any, w: WriteContext, started: str = STARTED) -> Callable[[], None]:
    """Reverse the act this signal records, inside a transaction the caller holds. Raises `StoreError` (with `started`
    as its words when the assistant has started on what the act queued) and leaves everything as it is when it can't
    be reversed whole. Returns what is left to do once the transaction has ended."""
    after = put_back_in(tx, tx.entries_between(signal.data["from_entry"], _place(tx, signal)), w, started)
    left = [take_signal_back_in(store, tx, s, w) for s in (*after, signal.id)]

    def rest() -> None:
        for step in left:
            step()

    return rest


def put_back_in(tx: Any, entries: list[dict[str, Any]], w: WriteContext, started: str = STARTED) -> list[str]:
    """Put back every record these entries wrote. A request they made is let go rather than deleted, so its history and
    links stay; knowledge they made is set aside; the input a request read is kept. Returns the signals they made, for
    the caller to take back."""
    from engine.applier import _conflict, _revert
    from engine.dispatcher import being_sent

    made = {_of(e) for e in entries if e["version"] == 1}
    kept = {r for r in made if r[0] in ("source", *KINDS)}
    mine = [e for e in entries if e["kind"] != "signal" and _of(e) not in kept and not _is_learning(tx, e)]
    asked = [e for e in mine if e["kind"] == "request"]
    others = [e for e in mine if e["kind"] != "request"]
    for record_id in sorted({e["record_id"] for e in asked}):
        request = tx.get("request", record_id)
        left_as = [e["after"] for e in asked if e["record_id"] == record_id and e["field"] == "state"][-1:]
        if request is None or request.data.get("changeset") or request.data["state"] not in (*_NOT_STARTED, *left_as):
            raise StoreError(started)
        if being_sent(tx, record_id):
            raise StoreError(started)
    if _conflict(tx, others):
        raise StoreError(CHANGED)
    for record_id in sorted({e["record_id"] for e in asked if _of(e) in made}):
        request = tx.get("request", record_id)
        gone = {"state": "done", "dismissed": True, "dismissed_from": request.data["state"], "waiting": None}
        tx.update("request", record_id, gone, w, read_version=request.version)
    _revert(tx, [*others, *(e for e in asked if _of(e) not in made)], w)
    drop_taught_in(tx, {record_id for kind, record_id in kept if kind in KINDS}, replace(w, op="undo.learned"))
    return sorted(record_id for kind, record_id in made if kind == "signal")


def _of(entry: dict[str, Any]) -> tuple[str, str]:
    return entry["kind"], entry["record_id"]


def _is_learning(tx: Any, entry: dict[str, Any]) -> bool:
    """Whether an entry wrote a request to learn from a correction: taking the correction back ends that one itself."""
    if entry["kind"] != "request":
        return False
    request = tx.get("request", entry["record_id"])
    return request is not None and learn.is_learning(request.data.get("task"))
