"""The passwords and codes an earlier version learned from outside, set aside once (design 6.7).

`engine/secrets_kept.py` leaves them out of what is written now. This looks over what was learned before: each fact,
and each thing learned about how to work, that came from outside and holds one is taken out in one change with Undo, and
the change says how many, never a value. An open question to someone else that holds one is kept without it. What the
person said themselves stays. One the person brings back stays too.
"""

from __future__ import annotations

from typing import Any

from engine import knowledge, secrets_kept
from engine.secrets_kept import Look, look
from engine.sides import word

VIA = "secrets"
#: The words of a question that its reader is sent.
_WORDS = ("title", "text")


def _holds_one(seen: Look, data: dict[str, Any]) -> bool:
    return any(seen.told(text) for _, text in secrets_kept.texts(data))


def _taken_out_before(view: Any, record: Any) -> bool:
    """Whether the app took it out once, so it is the person who has it back."""
    rows = [e for e in view.ledger(kind=record.kind, record_id=record.id) if e["actor"] == "engine"]
    return any(
        record.kind in ("fact", "question") or (e["field"] == "status" and e["after"] == "expired") for e in rows
    )


def learned_from_outside(view: Any, cfg: Any, seen: Look) -> list[Any]:
    """The facts and the learned entries in use that came from outside and hold a password, a code or an account
    number."""
    found = []
    for fact in view.find("fact", {"trust": "untrusted"}):
        if fact.data.get("basis") != "person" and _holds_one(seen, fact.data):
            found.append(fact)
    for kind in knowledge.KINDS:
        for entry in view.shared_valued(kind, "status", ("active", "proposed")):
            if entry.data.get("trust") == "untrusted" and _holds_one(seen, entry.data):
                found.append(entry)
    return [r for r in (*found, *_asked_of_others(view, cfg, seen)) if not _taken_out_before(view, r)]


def _asked_of_others(view: Any, cfg: Any, seen: Look) -> list[Any]:
    """The open questions to someone else whose words hold one that the person didn't write there themselves."""
    writers, me, found = None, cfg.workspace.user.person, []
    for question in view.find("question", {"status": "open"}):
        if question.data["to"] == me:
            continue
        held = [f for f in _WORDS if seen.told(str(question.data.get(f) or ""))]
        if held:
            writers = view.last_writers("question", _WORDS) if writers is None else writers
            if any(writers.get((question.id, f)) != "pm" for f in held):
                found.append(question)
    return found


def _op(store: Any, cfg: Any, record: Any, seen: Look) -> dict[str, Any]:
    ref = {"kind": record.kind, "id": record.id}
    if record.kind == "question":
        fields: dict[str, Any] = secrets_kept.masked({f: record.data.get(f) for f in _WORDS}, cfg, seen)
    elif record.kind != "fact":
        fields = {"status": "expired"}
    elif store.plugins._referrers(store.read())(record.kind, record.id):
        fields = secrets_kept.masked(record.data, cfg, seen)  # something else names it, so it stays without the value
    else:
        return {"op": "record.delete", "record": ref, "read_version": record.version}
    return {"op": "record.edit", "record": ref, "fields": fields, "read_version": record.version}


def upkeep(store: Any, op: dict[str, Any]) -> bool:
    """Whether a step is this look's own: what it does to a fact from outside, or a question to someone, that holds
    one."""
    ref, cfg = op["record"], store.plugins.cfg
    if ref["kind"] not in ("fact", "question"):
        return False
    seen = look(store, cfg)
    found = [r for r in learned_from_outside(store.read(), cfg, seen) if (r.kind, r.id) == (ref["kind"], ref["id"])]
    return any(_op(store, cfg, r, seen) == op for r in found)


def sweep(store: Any, cfg: Any) -> str | None:
    """Set aside what was learned from outside and holds one, as one change with Undo. Returns its id, or None."""
    from engine.applier import apply_as_engine

    if cfg.checks.lints.get(secrets_kept.CHECK, "off") not in ("return", "refuse", "hold"):
        return None
    seen = look(store, cfg)
    found = learned_from_outside(store.read(), cfg, seen)
    if not found:
        return None
    ops = [_op(store, cfg, record, seen) for record in found]
    key = "secrets.set_aside_one" if len(ops) == 1 else "secrets.set_aside"
    return apply_as_engine(store, cfg, ops, word(cfg, key).format(count=len(ops)), via=VIA)
