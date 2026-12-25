"""The passwords and codes the app keeps, one row for each, for the section of Settings that shows them (design 7.9).

A value the person marked and one the app told by itself look the same here. A row never holds the value: `value_of`
gives one, for one row, when the person asks to see it. A row of one the person marked is named by that record's id; any
other by the record it stands in and its place there, with the version that was read, so a press on a list that is out
of date changes nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from engine import secret_marks, secrets_kept
from engine.act_codes import plain_name
from engine.id_words import short, whole_title
from engine.secret_words import Secret, bare, replaced
from engine.secrets_kept import GAP, Look
from engine.storage import StoreError

#: The records a row can say it stands in: the ones with a page of their own that shows their words.
PAGES = ("fact", "note", "action", "question", "event", "series", "project", "person", "organization")


@dataclass(frozen=True)
class Where:
    """The record one stands in, as its title reads without any value."""

    kind: str
    id: str
    title: str


@dataclass(frozen=True)
class Row:
    """One password or code as the list shows it."""

    id: str
    version: int
    name: str
    earlier: bool
    where: Where | None


@dataclass(frozen=True)
class _Held:
    row: Row
    value: str
    mark: str | None
    stands: tuple[str, str] | None


def _where(view: Any, seen: Look, key: tuple[str, str] | None) -> Where | None:
    record = view.get(*key) if key is not None and key[0] in PAGES else None
    if record is None:
        return None
    title = whole_title(record.data) or ""  # cut only afterwards: the start of a long value would stay in it
    return Where(record.kind, record.id, short(replaced(title, seen.over(title, around=title, asked=True), GAP)))


def _every(store: Any, cfg: Any) -> list[_Held]:
    view, now, seen = store.read(), secrets_kept.read(store, cfg), secrets_kept.look(store, cfg)
    replaced_facts = secrets_kept.replaced_facts(view)
    out: list[_Held] = []
    marked = {bare(m.value) for m in now.marks.values() if m.is_one}
    versions = {r.id: r.version for r in view.get_many(secret_marks.KIND, now.marks).values()}
    for mark in now.marks.values():
        if not mark.is_one or mark.id not in versions:
            continue
        kind = secret_marks.kind_of(mark.stands_in) if mark.stands_in else None
        stands = (kind, mark.stands_in) if kind and mark.stands_in else None
        row = Row(mark.id, versions[mark.id], mark.name, mark.earlier, _where(view, seen, stands))
        out.append(_Held(row, mark.value, mark.id, stands))
    places: dict[str, list[tuple[tuple[str, str], int, Secret]]] = {}
    for key in secrets_kept.in_order(view, now):
        if key[0] != secret_marks.KIND:
            for at, secret in enumerate(secrets_kept.told_in(now, key)):
                places.setdefault(bare(secret.value), []).append((key, at, secret))
    for value, held in places.items():
        if value in marked:
            continue
        shown = [p for p in held if p[0][0] in PAGES] or held
        (kind, record_id), at, secret = shown[-1]
        record = view.get(kind, record_id)
        if record is None:
            continue
        names = seen.known.get(value) or [secret]
        old = all(now.find.is_earlier(n) for n in names) or all(
            k[0] == "fact" and k[1] in replaced_facts for k, _, _ in shown
        )
        row_id, name = f"{kind}:{record_id}:{at}", plain_name(cfg, names, frozenset({value}))
        row = Row(row_id, record.version, name, old, _where(view, seen, (kind, record_id)))
        out.append(_Held(row, secret.value, None, (kind, record_id)))
    return out


def rows(store: Any, cfg: Any) -> list[Row]:
    """Every password and code held, by name, an old one after the one that took its place."""
    return sorted((h.row for h in _every(store, cfg)), key=lambda r: (r.name.casefold(), r.earlier, r.id))


def _one(store: Any, cfg: Any, row_id: str, version: int) -> _Held:
    from engine.route_words import said

    found = next((h for h in _every(store, cfg) if h.row.id == row_id), None)
    if found is None:
        raise StoreError(said("secrets.gone"))
    if found.row.version != version:
        raise StoreError(said("secrets.changed"))
    return found


def value_of(store: Any, cfg: Any, row_id: str, version: int) -> str:
    """The value of one row, for the person who asked to see it."""
    return _one(store, cfg, row_id, version).value


def change(store: Any, cfg: Any, row_id: str, version: int, name: str, value: str) -> dict[str, Any]:
    """The step that puts another value or another name in the place of one row's."""
    held = _one(store, cfg, row_id, version)
    op: dict[str, Any] = {"op": "secret.keep", "name": name, "value": value}
    if held.mark is not None:
        return {**op, "id": held.mark, "read_version": version}
    op["was"] = held.value
    if held.stands is not None and held.stands[0] in secret_marks.STANDS_IN:
        op["record"] = {"kind": held.stands[0], "id": held.stands[1]}
    return op


def not_one(store: Any, cfg: Any, row_id: str, version: int) -> dict[str, Any]:
    """The step that says one row is no password or code."""
    held = _one(store, cfg, row_id, version)
    return {"op": "secret.not_one", "name": held.row.name[:80], "value": held.value}
