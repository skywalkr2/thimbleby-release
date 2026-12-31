"""What adding a person settles (design 6.7): the open "Who is this?" questions about that person's full name.

A to-do may name somebody before anyone added them: earlier in the same answer, or in a message read days before. Once
they are on file under that name the app knows who it is, so the question closes and each step that waited on it goes on
as it would have, had they been on file when it was read: a to-do names them, a question goes to them, and a step that
waits for a yes for another reason keeps waiting for that. Which questions those are is `name_asks.settled_by_adding`.

What each step was is kept on the step that added the person, so its Undo puts every one of them back and asks again."""

from __future__ import annotations

import contextlib
import copy
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any

from engine import name_asks
from engine.names import People
from engine.storage import StoreError, WriteContext

_SETTLE = WriteContext(actor="engine", trust="trusted", op="changeset.settled")


def _added(view: Any, changeset_id: str, outcome: dict[str, Any]) -> str | None:
    """The person a step of a change added to the people on file, or None."""
    if outcome["status"] != "applied":
        return None
    for made in outcome.get("records") or []:
        if made.get("kind") != "person":
            continue
        first = next((e for e in view.changes_of(changeset_id) if e["record_id"] == made["id"]), None)
        if first is not None and first["kind"] == "person" and first["version"] == 1:
            return made["id"]
    return None


def in_now(store: Any, changeset_id: str) -> set[int]:
    """The steps of a change that are in, by their place."""
    cs = store.read().get("changeset", changeset_id)
    return {o["index"] for o in cs.data["ops"] if o["status"] == "applied"} if cs is not None else set()


def settle(
    store: Any, cfg: Any, changeset_id: str, steps: Iterable[int] | None = None, *, now: datetime | None = None
) -> None:
    """Settle what each person a change just added answers. `steps` are the steps that just came in (every one when
    not given), so a question the person opened again since is not answered for them by some other step."""
    from engine.applier import _asks_who, applied_payload
    from engine.workspace import Workspace

    view = store.read()
    cs = view.get("changeset", changeset_id)
    if cs is None or cfg is None:
        return
    now = now or datetime.now(UTC)
    wanted = set(steps) if steps is not None else None
    went: list[str] = []
    folder = Workspace(store.path.parent).sources_dir

    def read(source: Any) -> str:
        path = folder / f"{source.data.get('content_hash')}.txt"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    came_in = [o for o in cs.data["ops"] if wanted is None or o["index"] in wanted]
    added = [(o, p) for o in came_in if (p := _added(view, changeset_id, o)) is not None]
    for place, (outcome, person) in enumerate(added):
        coming = [p for _, p in added[place + 1 :]]
        asks = name_asks.settled_by_adding(view, cfg, People(store, cfg), person, changeset_id, read)
        if not asks:
            continue
        with store.transaction() as tx:
            done: list[dict[str, Any]] = []
            for ask in asks:
                with contextlib.suppress(StoreError), tx.part():
                    mine = []
                    for waits in tx.get("changeset", ask.changeset).data["ops"]:
                        if _asks_who(waits, ask.question):
                            mine.append(_settle_step(store, cfg, tx, ask, waits, person, now, went, coming))
                    done += mine
            keep(tx, changeset_id, outcome["index"], done)
    for change in dict.fromkeys(went):
        store.plugins.publish("changeset.applied", applied_payload(store, change), follows=change)


def _settle_step(
    store: Any,
    cfg: Any,
    tx: Any,
    ask: Any,
    waits: dict[str, Any],
    person: str,
    now: datetime,
    went: list[str],
    coming: list[str],
) -> dict[str, Any]:
    """One step that waited to hear who a name is goes on, now that they are on file."""
    from engine.applier import _fill_who, _goes_on_knowing

    before = watch(tx, ask.changeset, waits, ask.question)
    cs = tx.get("changeset", ask.changeset)
    if waits["status"] == "applied":
        _fill_who(store, cfg, cs, waits["index"], person=person, now=now, tx=tx, actor="engine", coming=coming)
    elif _goes_on_knowing(store, cfg, tx, cs, waits["index"], person, now):
        went.append(ask.changeset)
    return before | {"to": tx.ledger_position()}


def watch(tx: Any, changeset_id: str, step: dict[str, Any], question: str) -> dict[str, Any]:
    """What a step is before it is settled, and where the ledger stands: what `take_back` needs."""
    return {
        "changeset": changeset_id,
        "index": step["index"],
        "question": question,
        "from": tx.ledger_position(),
        "was": copy.deepcopy(step),
    }


def keep(tx: Any, changeset_id: str, index: int, settled: list[dict[str, Any]]) -> None:
    """Keep what a person's adding settled on the step that added them."""
    if not settled:
        return
    cs = tx.get("changeset", changeset_id)
    ops = cs.data["ops"]
    ops[index]["settled"] = [*(ops[index].get("settled") or []), *settled]
    tx.update("changeset", changeset_id, {"ops": ops}, _SETTLE, read_version=cs.version)


def take_back(
    store: Any, tx: Any, changeset_id: str, outcomes: list[dict[str, Any]], members: list[dict[str, Any]]
) -> list[Callable[[], None]]:
    """Put back every step that the people these steps added settled, and open their questions again. `outcomes` are the
    steps of the change being undone, which the caller saves. A step undone since, or one the person has answered
    another way, is left as it is. Raises `StoreError` when something settled was changed since. Returns what is left
    to do once the transaction has ended."""
    from engine import reversal

    left: list[Callable[[], None]] = []
    steps = [(s, o) for o in members for s in o.pop("settled", None) or []]
    stands = {}
    for step, added in steps:
        asked = tx.get("question", step["question"])
        people = {r["id"] for r in added.get("records") or [] if r.get("kind") == "person"}
        stands[step["question"]] = (
            asked is not None and asked.data["status"] == "answered" and asked.data.get("answer") in people
        )
    held_again: dict[str, list[int]] = {}
    for step, _ in reversed(steps):
        change = tx.get("changeset", step["changeset"])
        ops = outcomes if step["changeset"] == changeset_id else change.data["ops"] if change is not None else []
        if not stands[step["question"]] or step["index"] >= len(ops) or ops[step["index"]]["status"] == "undone":
            continue
        rows = [
            e
            for e in tx.entries_between(step["from"], step["to"])
            if e["kind"] != "changeset" and (e["kind"], e["record_id"]) != ("question", step["question"])
        ]
        w = WriteContext(actor="pm", trust="trusted", op="undo", changeset=step["changeset"])
        left += [reversal.take_signal_back_in(store, tx, s, w) for s in reversal.put_back_in(tx, rows, w)]
        current = ops[step["index"]]
        if current["status"] == "applied" and step["was"]["status"] == "held":
            held_again.setdefault(step["changeset"], []).append(step["index"])
        current.clear()
        current.update(step["was"])
        if ops is not outcomes:
            status = "held" if any(o["status"] == "held" for o in ops) else change.data["status"]
            tx.update("changeset", change.id, {"ops": ops, "status": status}, w, read_version=change.version)
        asked = tx.get("question", step["question"])
        if asked.data["status"] == "answered":
            tx.update("question", asked.id, {"status": "open", "answer": None}, w, read_version=asked.version)
    for change_id, ops_held in held_again.items():
        payload = {"id": change_id, "ops": ops_held}
        left.append(lambda c=change_id, p=payload: store.plugins.publish("changeset.undone", p, follows=c))
    return left
