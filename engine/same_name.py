"""What tells two records of one name apart where the person picks between them or reads them in one list: the side each
is on, else the address it is written to at. The one place that decides it, for people and for organizations."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any


def _side(view: Any, cfg: Any, record: Any, names: Mapping[str, str]) -> str:
    from engine import organizations, sides

    if record.kind == "organization":
        held = organizations.sides_of(view, cfg, record)
    else:
        held = sides.person_sides(view, cfg, record.data)
        org = view.get("organization", record.data.get("stands_for") or "") if not held else None
        held = organizations.sides_of(view, cfg, org) if org is not None else held
    return ", ".join(names[s] for s in names if s in held)


def apart(view: Any, cfg: Any, records: Iterable[Any]) -> dict[str, str]:
    """For each of these records whose name another of them has, what stands beside it: its side when that differs
    between them, else one address. Nothing for a name of its own, or for two that nothing tells apart."""
    from engine import sides

    called: dict[str, list[Any]] = defaultdict(list)
    for r in records:
        called[" ".join(str(r.data.get("name") or r.data.get("full_name") or "").split()).casefold()].append(r)
    found: dict[str, str] = {}
    names = sides.side_names(view, cfg)
    for group in called.values():
        if len(group) < 2:
            continue
        where = {r.id: _side(view, cfg, r, names) for r in group}
        if len(set(where.values())) < len(group):
            reached = {r.id: next(iter((r.data.get("how_to_reach") or {}).get("email") or []), "") for r in group}
            where = {i: " · ".join(x for x in (said, reached[i]) if x) for i, said in where.items()}
        found |= {i: said for i, said in where.items() if said}
    return found


def option_names(view: Any, cfg: Any, people: Any, ids: Iterable[str]) -> list[tuple[str, str]]:
    """Each person offered as an answer with the words that stand for them, told apart where two have one name."""
    offered = list(ids)
    known = [r for i in offered if (r := view.get("person", i)) is not None] if cfg is not None else []
    beside = apart(view, cfg, known) if len(known) > 1 else {}
    return [(i, f"{people.name(i)} ({beside[i]})" if i in beside else people.name(i)) for i in offered]
