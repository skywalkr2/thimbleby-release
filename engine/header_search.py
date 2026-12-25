"""Local search (design 7.12): the people, projects, open to-dos, files and kept knowledge whose words contain what the
person typed. Both sides are compared through `engine/fold.py`, so a name is found however its accents and apostrophes
are typed. It reads the records and makes no AI call, so it costs nothing and can run on every keystroke."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from engine import contacts
from engine.fold import folded
from engine.secret_words import replaced

#: Most results of each kind, so the list stays short enough to scan.
PER_KIND = 5


#: The kinds of knowledge entry the search reads; only entries the person has kept (active) are found.
KNOWLEDGE_KINDS = ("lesson", "glossary_entry", "routing_entry", "style_note")


@dataclass(frozen=True)
class Hit:
    kind: str
    id: str
    title: str
    detail: str | None = None


def _matches(words: list[str], *fields: Any) -> bool:
    text = folded(" ".join(str(f) for f in fields if f))
    return all(w in text for w in words)


def _person(words: list[str], person: Any) -> Hit | None:
    """The person as a result when what was typed is in their names, their role or an address saved for them. One found
    by an address shows that address, so it is clear why they are there."""
    data = person.data
    names = [data.get("full_name"), data.get("first_name"), data.get("role"), *data.get("aliases", [])]
    if _matches(words, *names):
        return Hit("person", person.id, data["full_name"], data.get("role"))
    addresses = [value for value in contacts.all_values(data.get("how_to_reach")) if "@" in value]
    if not _matches(words, *names, *addresses):
        return None
    rest = [w for w in words if not _matches([w], *names)]
    shown = max(addresses, key=lambda a: sum(_matches([w], a) for w in rest))
    return Hit("person", person.id, data["full_name"], shown)


def search(store: Any, cfg: Any, query: str, today: date, limit: int = PER_KIND) -> list[Hit]:
    return search_with_totals(store, cfg, query, today, limit)[0]


def search_with_totals(
    store: Any, cfg: Any, query: str, today: date, limit: int = PER_KIND, show_all: frozenset[str] = frozenset()
) -> tuple[list[Hit], dict[str, int]]:
    """The hits (each kind capped at `limit`, except the kinds in `show_all`) and how many of each kind matched."""
    from engine.open_items import open_actions

    words = folded(query).split()
    if not words:
        return [], {}
    view = store.read()
    out: list[Hit] = []
    people = [hit for p in view.list("person") if (hit := _person(words, p)) is not None]
    from engine import sides

    named = [str(p.data["name"]).casefold() for p in view.list("project")]
    side_names = sides.side_names(view, cfg)

    def detail(p: Any) -> str | None:
        """What tells a project apart: its summary, and, when another project has its name, the side it is on."""
        if named.count(str(p.data["name"]).casefold()) < 2:
            return p.data.get("summary")
        side = sides.side_of_project(view, cfg, p.id)
        return " · ".join(x for x in (side_names.get(side or ""), p.data.get("summary")) if x) or None

    projects = [
        Hit("project", p.id, p.data["name"], detail(p))
        for p in view.list("project")
        if _matches(words, p.data.get("name"), *p.data.get("aliases", []))
    ]
    todos = [
        Hit("action", a.id, a.text) for a in open_actions(store, cfg, today, light=True) if _matches(words, a.text)
    ]
    all_files = view.list("file")
    replaced = {f.data.get("replaces") for f in all_files}
    files = [
        Hit("file", f.id, f.data["name"], f.data.get("file_kind"))
        for f in all_files
        if f.id not in replaced and _matches(words, f.data.get("name"))
    ]
    knowledge = [
        Hit(kind, e.id, e.data["text"], e.data.get("meaning"))
        for kind in KNOWLEDGE_KINDS
        for e in view.list(kind)
        if e.data.get("status") == "active"
        and _matches(words, e.data.get("text"), e.data.get("term"), e.data.get("meaning"))
    ]
    totals: dict[str, int] = {}
    for hit in people + projects + todos + files + knowledge:
        totals[hit.kind] = totals.get(hit.kind, 0) + 1
    shown: dict[str, int] = {}
    for hit in people + projects + todos + files + knowledge:
        if hit.kind in show_all or shown.get(hit.kind, 0) < limit:
            shown[hit.kind] = shown.get(hit.kind, 0) + 1
            out.append(hit)
    return _without_passwords(store, cfg, out), totals


def _without_passwords(store: Any, cfg: Any, hits: list[Hit]) -> list[Hit]:
    """The hits with every password and code left out of their words: a search for what one is for never shows it. A
    person's own details are theirs to look up here."""
    from engine.secrets_kept import GAP, look

    seen = look(store, cfg)

    def plain(text: str | None) -> str | None:
        return replaced(text, seen.over(text, around=text), GAP) if text else text

    return [h if h.kind == "person" else replace(h, title=plain(h.title) or "", detail=plain(h.detail)) for h in hits]
