"""The sides an outward act uses information from (design 6.12, 6.18).

An act made by a run carries the provenance of that run's packet, copied by the engine from the request it served and
never from the model's answer. Its *home side* is the side of the item it is about, else the side its request was about.
Its *added sides* are the sides its provenance holds other than that; with no home side, or a part whose side could not
be told, they are marked unknown. The added sides need the person's explicit allowance (`act.allow_sides`) before a yes
is accepted, and the allowance covers the act only while its content, recipients, channel and the rest are the same.
What the person writes by hand carries no provenance: it is their own words.

The fingerprint of the act holds the added sides and whether they are allowed, so the yes covers the content, the
recipients and the sides together, and the publisher checks it again at send.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

from engine import provenance, sides
from engine.sides import words_sheet
from engine.storage import ConflictError, StoreError

#: The part of the fingerprint that holds the sides.
PART = "sides"


def _hash(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def base_of(parts: Mapping[str, str]) -> str:
    """What an allowance covers: the hash of every part of the act's fingerprint but the sides."""
    return _hash({name: value for name, value in parts.items() if name != PART})


def _added_of(held: dict[str, Any], placed: set[str]) -> dict[str, Any]:
    """The provenance, home side, added sides and whether a side is unknown, given the sides the item itself is on."""
    shown = [s for s in held.get("sides") or []]
    unknown = bool(held.get("unknown"))
    if placed:
        added = [s for s in shown if s not in placed]
    else:
        added = shown
        unknown = unknown or bool(shown)
    return {
        "provenance": held,
        "home_side": next(iter(placed)) if len(placed) == 1 else None,
        "added_sides": added,
        "sides_unknown": unknown,
    }


def _held_of(tx: Any, ctx: Any) -> tuple[Any, dict[str, Any]]:
    """The run's request and the provenance it kept; none kept counts as unknown, since missing provenance never permits
    disclosure."""
    request = tx.get("request", ctx.inputs.request) if ctx.inputs is not None else None
    kept = request.data.get("provenance") if request is not None else None
    return request, (dict(kept) if kept else {"sides": [], "level": "restricted", "unknown": True, "bound": False})


def state_of_draft(tx: Any, ctx: Any, *, about_kind: str, about: list[str], in_reply_to: str | None) -> dict[str, Any]:
    """The provenance, home side and added sides of an act being drafted. Nothing for what the person drafts, the
    engine's own reminders and notices, or a workspace with fewer than two sides. A run whose request has no recorded
    provenance counts as unknown: missing provenance never permits disclosure."""
    none: dict[str, Any] = {"provenance": None, "home_side": None, "added_sides": [], "sides_unknown": False}
    if ctx.actor != "assistant" or len(sides.side_ids(tx, ctx.cfg)) < 2:
        return none
    request, held = _held_of(tx, ctx)
    placed: set[str] = set()
    unresolved = False
    items = [(about_kind, rid) for rid in about] + ([("source", in_reply_to)] if in_reply_to else [])
    for kind, rid in items:
        found = provenance.sides_of_item(tx, ctx.cfg, kind, rid)
        if found:
            placed |= found
        else:
            unresolved = True
    if unresolved:
        placed = set()
    elif not placed and request is not None:
        found, unplaced = provenance.request_sides(SimpleNamespace(read=lambda: tx), ctx.cfg, request.data)
        if len(found) == 1 and not unplaced:  # work on several sides (a person known on two) says none of them
            placed = set(found)
    return _added_of(held, placed)


def state_of_question(tx: Any, ctx: Any, projects: list[str], source: str | None) -> dict[str, Any]:
    """The same for a question a run is writing: its own side is that of its projects, else of its source, else the
    one its request was about. Nothing for a question the person or the engine makes, or with fewer than two sides."""
    none: dict[str, Any] = {"provenance": None, "home_side": None, "added_sides": [], "sides_unknown": False}
    if ctx.actor != "assistant" or len(sides.side_ids(tx, ctx.cfg)) < 2:
        return none
    request, held = _held_of(tx, ctx)
    placed: set[str] = set()
    unresolved = False
    for project in projects:
        side = sides.side_of_project(tx, ctx.cfg, project)
        if side:
            placed.add(side)
        else:
            unresolved = True
    if not projects and source:
        found = provenance.sides_of_source(tx, ctx.cfg, source)
        if found:
            placed |= found
    if unresolved:
        placed = set()
    elif not placed and request is not None:
        found, unplaced = provenance.request_sides(SimpleNamespace(read=lambda: tx), ctx.cfg, request.data)
        if len(found) == 1 and not unplaced:  # work on several sides (a person known on two) says none of them
            placed = set(found)
    return _added_of(held, placed)


def question_base(data: Mapping[str, Any]) -> str:
    """What an allowance covers for a question: its words, links and who it is for."""
    return _hash(
        {"to": data.get("to"), "title": data.get("title"), "text": data.get("text"), "links": data.get("links")}
    )


def question_problem(view: Any, cfg: Any, data: Mapping[str, Any]) -> str | None:
    """Why a message with this question can't be copied or marked sent: it uses information from other sides the
    person hasn't allowed, or whose allowance no longer covers it. None when it needs none, or all are allowed. The
    words are the approval card's."""
    return problem(view, cfg, data, {"question": question_base(data)})


def allow_question(tx: Any, op: Any, ctx: Any, w: Any) -> list[dict[str, Any]]:
    """The person's allowance of exactly the added sides the question has (and of unknown ones when it may use them),
    or, with none named, taking it back. A change to the question's words voids it."""
    found = tx.get("question", op.id)
    if found is None:
        raise StoreError(f"there is no question {op.id}")
    # The tick covers the question the person was shown: one that changed since is refused, so nothing is allowed on it.
    if op.read_version is not None and op.read_version != found.version:
        raise ConflictError("question", found.id, ["sides_allowed"])
    data = found.data
    added, unknown = list(data.get("added_sides") or []), bool(data.get("sides_unknown"))
    if not op.sides and not op.unknown:
        allowed = None
    else:
        if not added and not unknown:
            raise StoreError(words_sheet()["act.sides.nothing"])
        if set(op.sides) != set(added) or op.unknown != unknown:
            raise StoreError(words_sheet()["act.sides.changed"])
        allowed = {
            "sides": sorted(op.sides),
            "unknown": op.unknown,
            "covers": base_of({"question": question_base(data)}),
            "by": ctx.cfg.workspace.user.person,
            "at": ctx.store.clock(),
        }
    if allowed is None and not data.get("sides_allowed"):
        return [{"kind": "question", "id": found.id}]
    tx.update("question", found.id, {"sides_allowed": allowed}, w, read_version=found.version)
    return [{"kind": "question", "id": found.id}]


def part_of(data: Mapping[str, Any], base: str) -> str | None:
    """The sides' part of an act's fingerprint, or None for an act that uses nothing from other sides (so a yes given
    before this existed still holds): the added sides and what the person allowed, when it still covers the act."""
    added = list(data.get("added_sides") or [])
    unknown = bool(data.get("sides_unknown"))
    if not added and not unknown:
        return None
    given = data.get("sides_allowed")
    covered = given if given and given.get("covers") == base else None
    allowed = None if covered is None else {"sides": sorted(covered["sides"]), "unknown": bool(covered.get("unknown"))}
    return _hash({"added": sorted(added), "unknown": unknown, "allowed": allowed})


def names_of(view: Any, cfg: Any, ids: list[str]) -> list[str]:
    """The person's own names for these sides."""
    known = sides.side_names(view, cfg)
    return [known.get(i) or i for i in ids]


def problem(view: Any, cfg: Any, data: Mapping[str, Any], parts: Mapping[str, str]) -> str | None:
    """Why an act can't be said yes to or sent: it uses information from other sides the person hasn't allowed, or whose
    allowance no longer covers it. None when it needs none, or all are allowed."""
    added = list(data.get("added_sides") or [])
    unknown = bool(data.get("sides_unknown"))
    if not added and not unknown:
        return None
    given = data.get("sides_allowed")
    covered = given if given and given.get("covers") == base_of(parts) else None
    missing = [s for s in added if covered is None or s not in covered["sides"]]
    unknown_open = unknown and (covered is None or not covered.get("unknown"))
    if not missing and not unknown_open:
        return None
    return sides_text(view, cfg, missing, unknown_open)


def sides_text(view: Any, cfg: Any, missing: list[str], unknown_open: bool) -> str:
    """The approval card's words for sides that need the person's allowance: the sides by the person's own names, and a
    side that could not be told."""
    words = words_sheet()
    named = names_of(view, cfg, missing)
    if unknown_open and not named:
        return str(words["act.sides.unknown"])
    text = str(words["act.sides.not_allowed"]).format(sides=listed(named))
    return text + (" " + str(words["act.sides.and_unknown"]) if unknown_open else "")


def listed(names: list[str]) -> str:
    """Several names as one phrase."""
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]
