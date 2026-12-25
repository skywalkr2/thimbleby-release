"""What the person said is a password or a code, or is none (design 6.7).

The finder (`engine/secret_words.py`) tells most of them by the words beside them. The rest the person says themselves:
one `kept_secret` record for each, written only by their own `secret.keep` and `secret.not_one`. `marks` reads them for
`engine/secrets_kept.held`, which every check looks in; `apply` writes them.

One that was typed in on its own is written down as a fact too, in the same change, so the assistant knows it and one
Undo takes both back. Changing one makes the new value the one its name means; the one before stays known as an old one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from engine.route_words import said
from engine.secret_words import Finder, Secret, bare, finder, holds_value, replaced
from engine.sides import word
from engine.storage import StoreError, WriteContext

KIND = "kept_secret"
#: The records one can be picked in, each with the fields whose words are the person's to pick from.
STANDS_IN = {"fact": ("text",), "note": ("text",), "action": ("text", "notes")}
#: The fewest letters and digits a value has: one alone would be in every text there is.
_LEAST = 2


@dataclass(frozen=True)
class Mark:
    """One as it is stored, with the texts of the record it was picked in that hold it."""

    id: str
    name: str
    value: str
    is_one: bool
    earlier: bool
    stands_in: str | None
    own_fact: bool
    beside: frozenset[str] = frozenset()

    def secrets(self, find: Finder) -> list[Secret]:
        """How the finder looks for it: once for each word its name may be asked for by."""
        return [
            Secret(0, 0, self.value, label, about, None, self.name, marked=True, past=self.earlier, beside=self.beside)
            for label, about in find.names_given(self.name)
        ]


def kind_of(record_id: str) -> str | None:
    """Which of the kinds one can stand in an id is of."""
    from engine.records import REGISTRY

    return next((k for k in STANDS_IN if record_id.startswith(f"{REGISTRY[k].prefix}-")), None)


def texts_of(kind: str, data: dict[str, Any]) -> list[str]:
    """The words of a record the person picks from, in the order it shows them."""
    found: list[str] = []
    for name in STANDS_IN.get(kind, ()):
        value = data.get(name)
        for one in value if isinstance(value, list) else [value]:
            text = one.get("text") if isinstance(one, dict) else one
            if isinstance(text, str) and text.strip():
                found.append(text)
    return found


def of(view: Any, record: Any, marker: str) -> Mark | None:
    """One record as a mark; None for one read back from a file its value was left out of."""
    data = record.data
    if data["value"] == marker:
        return None
    ref, beside = data.get("stands_in"), frozenset[str]()
    if ref and (kind := kind_of(ref)) and (stands := view.get(kind, ref)) is not None:
        beside = frozenset(t for t in texts_of(kind, stands.data) if holds_value(t, data["value"]))
    return Mark(
        record.id,
        data["name"],
        data["value"],
        data.get("is_one", True),
        data.get("earlier", False),
        ref,
        data.get("own_fact", False),
        beside,
    )


def values(view: Any) -> tuple[frozenset[str], frozenset[str]]:
    """The values the person said are one, by their letters and digits alone, and those they said are none."""
    held: tuple[set[str], set[str]] = (set(), set())
    for record in view.list(KIND):
        held[0 if record.data["is_one"] else 1].add(bare(record.data["value"]))
    return frozenset(held[0]), frozenset(held[1])


# ---- writing ---------------------------------------------------------------------------------------------------


def _fact_text(cfg: Any, name: str, value: str) -> str:
    """The fact that says it: "The wifi password is ...", or for a name with no such word in it "The password or code
    for Netflix is ..."."""
    find = finder(cfg)
    first, _, rest = name.partition(" ")
    if rest and find.leads(first):
        name = rest
    return word(cfg, "secrets.fact" if find.names_a_secret(name) else "secrets.fact_for").format(name=name, value=value)


def _write_fact(tx: Any, cfg: Any, name: str, value: str, w: WriteContext, instead: Any = None, was: str = "") -> str:
    """The fact that holds it from now on: the words of the one before with the new value in its place, or new ones."""
    data: dict[str, Any] = {"basis": "person", "trust": "trusted"}
    text = _fact_text(cfg, name, value)
    if instead is not None:
        kept = ("project", "about", "event", "series", "key", "reaches_children")
        data |= {k: instead.data[k] for k in kept if instead.data.get(k)} | {"supersedes": instead.id}
        old = instead.data["text"]
        look = Secret(0, 0, was, called=name, marked=True)
        spots = list(finder(cfg).alone(old, [look], asked=True))
        if spots:
            text = replaced(old, spots, value)
    return tx.create("fact", {**data, "text": text}, w).id


def _all(tx: Any, value: str) -> list[Any]:
    return [r for r in tx.list(KIND) if bare(r.data["value"]) == bare(value)]


def one_line(text: str) -> str:
    return " ".join(text.split())


def check(name: str, value: str) -> None:
    """Refuse a name or a value nothing can be told by, in words that never repeat the value."""
    if not one_line(name):
        raise StoreError(said("secrets.no_name"))
    if len(bare(value)) < _LEAST:
        raise StoreError(said("secrets.too_short"))
    if holds_value(name, value):
        raise StoreError(said("secrets.name_holds_it"))


def _keep(tx: Any, cfg: Any, op: Any, w: WriteContext) -> list[dict[str, Any]]:
    name, value = one_line(op.name), one_line(op.value.get_secret_value())
    check(name, value)
    touched: list[dict[str, Any]] = []

    def made(kind: str, record_id: str) -> str:
        touched.append({"kind": kind, "id": record_id})
        return record_id

    stands, own = op.record.id if op.record is not None else None, False
    if op.record is not None:
        found = tx.get(op.record.kind, op.record.id) if op.record.kind in STANDS_IN else None
        looked_for = op.was.get_secret_value() if op.was is not None else value
        if found is None or not any(holds_value(t, looked_for) for t in texts_of(found.kind, found.data)):
            raise StoreError(said("secrets.not_in_there"))
    before, was = None, op.was.get_secret_value() if op.was is not None else None
    if op.id is not None:
        before = tx.get(KIND, op.id)
        if before is None:
            raise StoreError(said("secrets.gone"))
        if op.read_version is not None and before.version != op.read_version:
            raise StoreError(said("secrets.changed"))
        was, stands = before.data["value"], before.data.get("stands_in")
    same_name = [r for r in _all(tx, value) if r.data["is_one"] and r.data["name"].casefold() == name.casefold()]
    now = [r for r in same_name if not r.data["earlier"] and (before is None or r.id != before.id)]
    if now or (before is not None and (before.data["name"], before.data["value"]) == (name, value)):
        raise StoreError(said("secrets.already_there"))
    for old in _all(tx, value):  # it is one after all, and one that was given up is the one again
        given_up = not old.data["is_one"] or old in same_name
        if given_up and (before is None or old.id != before.id):
            tx.delete(KIND, old.id, w, read_version=old.version)
    fact = tx.get("fact", stands) if stands and kind_of(stands) == "fact" else None
    if fact is not None and tx.find("fact", {"supersedes": fact.id}):
        fact = None  # something newer already says it
    changed = was is not None
    if changed and (bare(was) != bare(value) or was != value or (before is not None and before.data["own_fact"])):
        if before is not None and before.data["own_fact"] and fact is not None:
            stands = made("fact", _rewrite(tx, cfg, name, value, w, fact))
            own = True
        else:
            stands = made("fact", _write_fact(tx, cfg, name, value, w, fact, was))
            own = fact is None
    elif not changed and stands is None and op.fact:
        stands, own = made("fact", _write_fact(tx, cfg, name, value, w)), True
    if changed and bare(was) != bare(value):
        if before is not None:
            tx.update(KIND, before.id, {"earlier": True}, w, read_version=before.version)
            made(KIND, before.id)
        elif not any(r.data["is_one"] for r in _all(tx, was)):
            ref = op.record.id if op.record is not None else None
            old_one = {"name": name, "value": was, "earlier": True, "stands_in": ref}
            made(KIND, tx.create(KIND, old_one, w).id)
    elif before is not None:
        changes = {"name": name, "value": value, "stands_in": stands, "own_fact": own}
        tx.update(KIND, before.id, changes, w, read_version=before.version)
        made(KIND, before.id)
        return touched
    made(KIND, tx.create(KIND, {"name": name, "value": value, "stands_in": stands, "own_fact": own}, w).id)
    return touched


def _rewrite(tx: Any, cfg: Any, name: str, value: str, w: WriteContext, fact: Any) -> str:
    """The fact this app wrote for one, written again: its words were made from the name and the value."""
    text = _fact_text(cfg, name, value)
    data = {"basis": "person", "trust": "trusted", "text": text, "supersedes": fact.id}
    return tx.create("fact", data | ({"project": fact.data["project"]} if fact.data.get("project") else {}), w).id


def _not_one(tx: Any, op: Any, w: WriteContext) -> list[dict[str, Any]]:
    name, value = one_line(op.name), op.value.get_secret_value()
    held = _all(tx, value)
    if any(not r.data["is_one"] for r in held):
        raise StoreError(said("secrets.already_none"))
    for old in held:
        tx.delete(KIND, old.id, w, read_version=old.version)
    # The fact written down with it stays, and tells of nothing by itself, a few of its words included.
    wrote = next((r.data["stands_in"] for r in held if r.data.get("own_fact")), None)
    made = tx.create(
        KIND, {"name": name, "value": value, "is_one": False, "stands_in": wrote, "own_fact": wrote is not None}, w
    )
    return [*({"kind": KIND, "id": old.id} for old in held), {"kind": KIND, "id": made.id}]


def apply(tx: Any, cfg: Any, op: Any, w: WriteContext) -> list[dict[str, Any]]:
    """Apply `secret.keep` or `secret.not_one`. Returns the records touched. No refusal repeats a value."""
    return _keep(tx, cfg, op, w) if op.op == "secret.keep" else _not_one(tx, op, w)
