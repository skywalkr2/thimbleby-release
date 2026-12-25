"""What the person's answers about who something is from and which side they are on added to the records, and what of it
still stands (design 6.7, "Show it and ask").

"That's wrong" takes back exactly what one answer added. So the answer's own record says what it was about (who, which
side, or both) and what it added: the address, the other spelling, the messages it named the person on, the sides, and
whether it made the person. It is read from the answer's own change, never worked out from how the person looks now. An
answer kept by an earlier version says none of this, and its change is read when it is needed.

What an answer added is its own to take back only while the last step that put it there is that answer's: an address the
person took off and wrote back themselves is theirs, and so is a side whose details they changed since."""

from __future__ import annotations

import json
from collections.abc import Callable, Collection, Iterable
from dataclasses import asdict, dataclass, replace
from typing import Any

from engine import person_facts
from engine.contacts import all_values

#: What the signal of an answer names as its kind.
SIGNAL_KIND = "whose"


@dataclass(frozen=True)
class Given:
    """What one answer added. `said` is who, side or both."""

    changeset: str
    person: str
    said: str
    address: str = ""
    spelling: str = ""
    sources: tuple[str, ...] = ()
    sides: tuple[str, ...] = ()
    made: bool = False

    def note(self) -> dict[str, Any]:
        """The part of the answer's record that says it."""
        kept = asdict(self) | {"sources": list(self.sources), "sides": list(self.sides)}
        return {k: v for k, v in kept.items() if k not in ("changeset", "person")}


def _said(who: bool, side: bool) -> str:
    return "both" if who and side else "side" if side else "who"


def added(view: Any, changeset: str, person: str) -> Given:
    """What an answer about a person added, read from its own change: each step that changed something."""
    change = view.get("changeset", changeset)
    address, sources, joined, made = "", [], [], False
    for outcome in (change.data["ops"] if change is not None else None) or []:
        op, touched = outcome.get("op") or {}, outcome.get("records") or []
        if not touched:
            continue
        if op.get("op") == "person.add":
            made = any(r.get("id") == person for r in touched)
        elif op.get("op") == "person.contact":
            address = str(op.get("value") or "").strip().lower()
        elif op.get("op") == "person.join":
            joined.append(str(op["side"]))
        elif op.get("op") == "record.edit" and "from_person" in (op.get("fields") or {}):
            sources += [str(r["id"]) for r in touched if r.get("kind") == "source"]
    spelling = ""
    for step in view.changes_of(changeset):
        if (step["kind"], step["record_id"], step["field"]) == ("person", person, "aliases") and step["op"] != "undo":
            new = [n for n in step["after"] or [] if n not in (step["before"] or [])]
            spelling = new[-1] if new else spelling
    who = bool(address or sources or spelling or made)
    return Given(changeset, person, _said(who, bool(joined)), address, spelling, tuple(sources), tuple(joined), made)


def _answers(view: Any) -> dict[str, list[Given]]:
    """Every answer that says something of a person, by person, oldest first."""
    found: dict[str, list[tuple[str, str, Given]]] = {}
    for record in view.list("signal"):
        note, change = record.data.get("note") or "", record.data.get("changeset")
        if f'"{SIGNAL_KIND}"' not in note or not change:
            continue
        try:
            said = json.loads(note)
        except ValueError:
            continue
        if not isinstance(said, dict) or said.get("kind") != SIGNAL_KIND or said.get("about") == "wrong":
            continue
        person = said.get("person")
        if not person:
            continue
        if said.get("said") in ("who", "side", "both"):
            given = Given(
                change,
                person,
                said["said"],
                said.get("address") or "",
                said.get("spelling") or "",
                tuple(said.get("sources") or ()),
                tuple(said.get("sides") or ()),
                bool(said.get("made")),
            )
        else:
            given = added(view, change, person)
        found.setdefault(person, []).append((str(record.data.get("at") or ""), record.id, given))
    return {person: [g for _, _, g in sorted(of, key=lambda a: a[:2])] for person, of in found.items()}


def _holders(steps: Iterable[dict[str, Any]], values: Callable[[Any], Iterable[str]]) -> dict[str, str | None]:
    """The change that put each value a field holds there. A value an Undo brings back is again of the change that had
    put it there before it was taken out."""
    now: dict[str, str | None] = {}
    before: dict[str, str | None] = {}
    for step in steps:
        old, new = set(values(step["before"])), set(values(step["after"]))
        for value in old - new:
            before[value] = now.pop(value, None)
        for value in new - old:
            now[value] = before.get(value) if step["op"] == "undo" else step["changeset"]
    return now


def _values(field: str) -> Callable[[Any], Iterable[str]]:
    if field == "how_to_reach":
        return lambda held: [v.lower() for v in all_values(held)]
    if field == "from_person":
        return lambda held: [held] if held else []
    return lambda held: [v for v in held or [] if isinstance(v, str)]


def _unchanged(view: Any, person: Any, changesets: Collection[str]) -> bool:
    """Whether a person is still as these answers left them, the one that made them among them."""
    left: dict[str, Any] = {}
    for step in view.ledger(kind="person", record_id=person.id):
        field = step["field"]
        if field is None:
            continue
        if step["changeset"] in changesets and step["op"] != "undo":
            left[field] = step["after"]
        else:
            left.setdefault(field, step["before"])
    return all((person.data.get(field) or None) == (value or None) for field, value in left.items())


def _side_untouched(view: Any, person: Any, given: Given, side: str) -> bool:
    """Whether what is kept of a person on a side is still what the answer that put them there wrote."""
    wrote = None
    for step in view.changes_of(given.changeset):
        if (step["kind"], step["record_id"], step["field"]) == ("person", person.id, "memberships"):
            wrote = step["after"] if step["op"] != "undo" else wrote
    then = person_facts.membership_of({"memberships": wrote or []}, side)
    return (then or None) == (person_facts.membership_of(person.data, side) or None)


def _standing(view: Any, person_id: str) -> list[Given]:
    answers = view.derived(("whose answers",), lambda: _answers(view)).get(person_id) or []
    person = view.get("person", person_id) if answers else None
    if person is None:
        return []
    steps = view.ledger(kind="person", record_id=person_id, fields=("how_to_reach", "aliases", "sides"))
    held = {
        field: _holders([s for s in steps if s["field"] == field], _values(field))
        for field in ("how_to_reach", "aliases", "sides")
    }

    def named_by(source: str, change: str) -> bool:
        found = view.get("source", source)
        if found is None or found.data.get("from_person") != person_id:
            return False
        rows = view.ledger(kind="source", record_id=source, fields=("from_person",))
        return _holders(rows, _values("from_person")).get(person_id) == change

    found = []
    for given in answers:
        change = given.changeset
        still = replace(
            given,
            address=given.address if held["how_to_reach"].get(given.address) == change else "",
            spelling=given.spelling if held["aliases"].get(given.spelling) == change else "",
            sources=tuple(s for s in given.sources if named_by(s, change)),
            sides=tuple(
                s for s in given.sides if held["sides"].get(s) == change and _side_untouched(view, person, given, s)
            ),
            made=given.made and _unchanged(view, person, (change,)),
        )
        if still.address or still.spelling or still.sources or still.sides:
            found.append(still)
    return found


def standing(view: Any, person: str | None) -> list[Given]:
    """The answers about a person that something of still stands, oldest first, each with only that."""
    return view.derived(("whose standing", person), lambda: _standing(view, person)) if person else []


def together(view: Any, who: Given, side: Given) -> Given:
    """Two standing answers about one person as one to take back: who a message is from, and the side that was then
    asked of the person picked. Someone the first answer made is still only theirs when nothing but the second changed
    them since."""
    person = view.get("person", who.person)
    changes = (who.changeset, side.changeset)
    made = any(g.made and g.changeset == who.changeset for g in _answers(view).get(who.person) or [])
    both = tuple(dict.fromkeys([*who.sides, *side.sides]))
    return replace(who, said="both", sides=both, made=made and _unchanged(view, person, changes))
