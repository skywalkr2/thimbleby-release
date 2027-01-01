"""Two entries that are one person (design 6.11, "Merging"; `person.same`).

The person says that a second entry is someone already on file. In one change with one Undo:

- everything that names the second entry names the first: every live record's own value or map key that is that id,
  what an earlier change still holds for the person, and the triage rules in the settings;
- the first entry gets the second's addresses, phone numbers, names, sides and days away, and any detail it has none
  of itself. Where both have one, the first's stays; what is lost by that is said before the press (`preview`);
- the second entry is removed. It keeps its id and says whose entry it became (`Person.same_as`), so an id that is
  still written somewhere (an answer written while the change was made, a rule put back by hand) means that person
  (`follow`), and so that forgetting the person reaches it too.

Undo (`take_back`) goes field by field. What nobody changed since is put back as it was. In a list or a map only what
the change itself did is taken back, so what was added since stays. A value changed since stays as it is, and is named.

What already happened is history and keeps the id it had: runs, watch runs, audit entries and the steps of earlier
changes that were made. An add-on's records change only where the add-on says it holds a person.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from engine import person_facts, person_memberships, sides
from engine.contacts import one_email_address, reach_lists, values_of
from engine.storage import StoreError, WriteContext

OP = "person.same"
#: The kinds of entry that the person may say are one (`organization_same` for a company).
JOINED_KINDS = ("person", "organization")
#: Kinds that record what happened: they keep the id that was true then.
HISTORY = frozenset(
    {
        "audit_entry",
        "gate_sample",
        "job_run",
        "mail_header",
        "run",
        "setting_change",
        "snapshot",
        "text_version",
        "tool_run",
        "watch_run",
    }
)
#: The person's own details that are one value each: the first entry's own value stays, an empty one is filled.
_SINGLE = ("first_name", "relation")
#: The details that hold on one side, read from a membership or, for someone on no side, from the person.
_ON_A_SIDE = ("org", "team", "stance", "why_they_matter", "since")
_FLAT = ("role", "org", "team", "stance", "why_they_matter")


# ---- whose entry an id is now ----------------------------------------------------------------------------------------


def _joined(view: Any, kind: str) -> dict[str, str]:
    rows = view.sql("SELECT id, data FROM records WHERE kind=? AND deleted=1", (kind,)).fetchall()
    said = {str(r["id"]): json.loads(r["data"]).get("same_as") for r in rows}
    direct = {pid: str(to) for pid, to in said.items() if to}
    out: dict[str, str] = {}
    for start in direct:
        at, seen = start, {start}
        while at in direct and direct[at] not in seen:
            at = direct[at]
            seen.add(at)
        out[start] = at
    return out


def joined(view: Any, kind: str = "person") -> dict[str, str]:
    """Each removed entry that turned out to be a second one, by id, with the id of the person (or the organization) it
    is now, through as many joins as there were. None of it may be changed: a read scope shares it."""
    return view.derived(("joined", kind), lambda: _joined(view, kind))


def follow(view: Any, record_id: str, kind: str = "person") -> str:
    """The id of the person (or the organization) an id means now: itself, unless that entry was joined into another."""
    return joined(view, kind).get(record_id, record_id)


def followed(view: Any, value: Any) -> Any:
    """A value with every id of a joined entry in it replaced by the person or the organization it is now; the same
    object when it holds none."""
    for kind in JOINED_KINDS:
        for other, kept in joined(view, kind).items():
            value = swapped(value, other, kept)
    return value


def entries_of(view: Any, record_id: str, kind: str = "person") -> list[Any]:
    """The removed entries that were joined into this person (or organization), directly or through another."""
    found = [view.get(kind, o, include_deleted=True) for o, kept in joined(view, kind).items() if kept == record_id]
    return [f for f in found if f is not None]


# ---- one id for another ----------------------------------------------------------------------------------------------


def swapped(value: Any, other: str, kept: str) -> Any:
    """The value with each text and each map key that is exactly `other` replaced by `kept`. A list that then names
    the person twice names them once, and a map that had both ids keeps the later day, or every day, of the two. The
    same object when nothing in it is that id."""
    if isinstance(value, str):
        return kept if value == other else value
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        same = True
        for key, held in value.items():
            name, inner = kept if key == other else key, swapped(held, other, kept)
            same = same and name == key and inner is held
            out[name] = _both(out[name], inner) if name in out else inner
        return value if same else out
    if isinstance(value, list):
        items = [swapped(v, other, kept) for v in value]
        if all(a is b for a, b in zip(items, value, strict=True)):
            return value
        return _once(items, [a is not b for a, b in zip(items, value, strict=True)])
    return value


def _both(a: Any, b: Any) -> Any:
    """Two values a map held under the two ids: every item of two lists, else the later of two days, else the first."""
    if isinstance(a, list) and isinstance(b, list):
        return sorted({*a, *b}) if all(isinstance(x, str) for x in [*a, *b]) else [*a, *(x for x in b if x not in a)]
    return max(a, b) if isinstance(a, str) and isinstance(b, str) else a


#: What an entry of a list says about a person beside who they are, when the list names each person once.
_ONE_EACH = ({"person", "team"}, {"person", "role"})


def _once(items: list[Any], changed: list[bool]) -> list[Any]:
    """The items with the person named once: an exact repeat goes, and so does a second owner's or role's entry, the
    first entry's own staying (with the other's team when it had none)."""
    out: list[Any] = []
    ours: list[bool] = []
    for item, new in zip(items, changed, strict=True):
        at = next((i for i, held in enumerate(out) if (new or ours[i]) and _same_entry(held, item)), None)
        if at is None:
            out.append(item)
            ours.append(new)
        elif item != out[at]:
            first, second = (out[at], item) if new else (item, out[at])
            out[at] = {**first, **{k: v for k, v in second.items() if first.get(k) is None}}
            ours[at] = False
    return out


def _same_entry(a: Any, b: Any) -> bool:
    if a == b:
        return True
    one_each = isinstance(a, Mapping) and isinstance(b, Mapping) and any(set(a) | set(b) <= f for f in _ONE_EACH)
    return one_each and a.get("person") == b.get("person")


def _in_note(value: Any, other: str, kept: str) -> Any:
    """A signal's note that is a small saved object, with the id in it replaced."""
    quoted = f'"{other}"'
    return value.replace(quoted, f'"{kept}"') if isinstance(value, str) and quoted in value else value


def _repointed(view: Any, kind: str, data: Mapping[str, Any], other: str, kept: str, own: set[str]) -> dict[str, Any]:
    """The fields of one record that name `other`, as they read with `kept` there instead. `own` limits an add-on's
    record to the fields it says hold a person."""
    if kind == "changeset":
        ops = [
            {
                **o,
                "op": swapped(o["op"], other, kept),
                **({"asks": swapped(a, other, kept)} if (a := o.get("asks")) else {}),
            }
            if o.get("status") == "held"
            else o
            for o in data.get("ops") or []
        ]
        return {"ops": ops} if ops != data.get("ops") else {}
    out: dict[str, Any] = {}
    for name, value in data.items():
        if name in ("id", "same_as") or ("/" in kind and name not in own):
            continue
        new = swapped(value, other, kept)
        if kind == "signal" and name == "note":
            new = _in_note(value, other, kept)
        if new is not value and new != value:
            out[name] = new
    if kind == "question" and str(data.get("key") or "").startswith(f"{other}|"):
        out["key"] = f"{kept}|{data['key'].partition('|')[2]}"
    return out


def naming(
    view: Any, models: Mapping[str, Any], references: Mapping[str, Any], other: str, kept: str, kind: str = "person"
) -> Iterator[Any]:
    """Every live record that names `other`, with the fields to change. `kind` is the kind both ids are of."""
    texts = [f'"{other}"', f'\\"{other}\\"', f'"{other}|']
    for each in sorted(models):
        if each in HISTORY:
            continue
        own = {_field(p) for p, target in references.get(each) or () if target == kind} if "/" in each else set()
        if "/" in each and not own:
            continue
        for found in view.shared_mentioning_any(each, texts):
            if each == kind and found.id in (other, kept):
                continue
            if fields := _repointed(view, each, found.data, other, kept, own):
                yield found, fields


def _field(path: str) -> str:
    from engine.records import path_field

    return path_field(path)


# ---- two entries as one ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Lost:
    """A detail both entries have that differs: the first entry's stays, and the other's is lost by the join."""

    field: str
    kept: Any
    other: Any
    side: str | None = None


def _normal(data: Mapping[str, Any]) -> dict[str, Any]:
    """A person's record with what holds on a side on that side's membership."""
    out = dict(data)
    return {**out, **(person_memberships.moved(out) or {})}


def _names(data: Mapping[str, Any]) -> list[str]:
    return [n for n in [data.get("full_name"), *(data.get("aliases") or [])] if isinstance(n, str) and n.strip()]


def merged(view: Any, cfg: Any, kept: Mapping[str, Any], other: Mapping[str, Any]) -> tuple[dict[str, Any], list[Lost]]:
    """The changes that give the first entry what the second has and it has not, and what is lost by keeping its own."""
    a, b = _normal(kept), _normal(other)
    lost: list[Lost] = []
    out: dict[str, Any] = {}

    reach = reach_lists(a.get("how_to_reach"))
    for kind, values in reach_lists(b.get("how_to_reach")).items():
        reach[kind] = values_of([*reach.get(kind, []), *values])
    names = values_of(_names(b))
    if addresses := [n for n in names if one_email_address(n)]:
        from engine.applier import contact_kind

        if email := contact_kind(cfg, "email"):
            reach[email] = values_of([*reach.get(email, []), *addresses])
    out["how_to_reach"] = reach
    own = {n.casefold() for n in _names(a)}
    out["aliases"] = [*(a.get("aliases") or []), *(n for n in names if "@" not in n and n.casefold() not in own)]
    said = a.get("alias_sides") or []
    out["alias_sides"] = [*said, *(n for n in b.get("alias_sides") or [] if n not in said)]

    for name in _SINGLE:
        if not a.get(name):
            out[name] = b.get(name)
        elif b.get(name) and b[name] != a[name]:
            lost.append(Lost(name, a[name], b[name]))
    out["away"] = [*(a.get("away") or []), *(d for d in b.get("away") or [] if d not in (a.get("away") or []))]
    out["status"] = "active" if "active" in (a.get("status"), b.get("status")) else a.get("status")
    out["name_verified"] = bool(
        a.get("name_verified") or (b.get("name_verified") and _squashed(a["full_name"]) == _squashed(b["full_name"]))
    )
    ext = {k: dict(v) if isinstance(v, Mapping) else v for k, v in (a.get("ext") or {}).items()}
    for addon, theirs in (b.get("ext") or {}).items():
        if not isinstance(theirs, Mapping) or not isinstance(ext.get(addon, {}), dict):
            ext.setdefault(addon, theirs)
            continue
        mine = ext.setdefault(addon, {})
        for key, value in theirs.items():
            if mine.get(key) in (None, "", [], {}):
                mine[key] = value
            elif value not in (None, "", [], {}) and value != mine[key]:
                lost.append(Lost(f"{addon}/{key}", mine[key], value))
    out["ext"] = ext

    out.update(_on_sides(view, cfg, a, b, lost))
    out["track_only"] = bool(out.get("track_only"))
    both = {kept.get("id"), other.get("id")}
    out["not_same_as"] = [
        p for p in dict.fromkeys([*(a.get("not_same_as") or []), *(b.get("not_same_as") or [])]) if p not in both
    ]
    for name in ("memberships", "sides", "side", "facts_side", *_FLAT):
        out.setdefault(name, a.get(name))
    return {k: v for k, v in out.items() if v != kept.get(k)}, lost


def _squashed(text: Any) -> str:
    return " ".join(str(text or "").split()).casefold()


def _on_sides(view: Any, cfg: Any, a: Mapping[str, Any], b: Mapping[str, Any], lost: list[Lost]) -> dict[str, Any]:
    """The sides both entries are on, what the person is on each, and the values that are on no side yet."""
    held_a, held_b = sides.person_sides(view, cfg, dict(a)), sides.person_sides(view, cfg, dict(b))
    held = [s for s in sides.side_ids(view, cfg) if s in {*held_a, *held_b}]
    # A side that no longer exists is not known to the list of sides; it stays on the record as it was.
    held += [s for s in dict.fromkeys([*(a.get("sides") or []), *(b.get("sides") or [])]) if s not in held]
    of_a = {str(m["side"]): dict(m) for m in person_facts.memberships(a)}
    of_b = {str(m["side"]): dict(m) for m in person_facts.memberships(b)}
    flat_a = {f: a.get(f) for f in (*_FLAT, "track_only") if a.get(f)}
    flat_b = {f: b.get(f) for f in (*_FLAT, "track_only") if b.get(f)}
    only = held[0] if len(held) == 1 else None
    if only:  # what was on no side belongs to the only side there is
        of_a = {only: _fill(of_a.get(only) or {"side": only}, _as_member(flat_a), only, lost)} if flat_a else of_a
        of_b = {only: _fill(of_b.get(only) or {"side": only}, _as_member(flat_b), only, [])} if flat_b else of_b
        flat_a, flat_b = {}, {}
    members = []
    for side in held:
        if side in of_a and side in of_b:
            members.append(_fill(of_a[side], of_b[side], side, lost))
        elif found := of_a.get(side) or of_b.get(side):
            members.append(found)
        elif side in held_a or side in held_b:
            members.append({"side": side})
    out: dict[str, Any] = {"memberships": members}
    word_from = {"sides": held} if held and all(s in sides.side_ids(view, cfg) for s in held) else {}
    fields, _ = sides.person_write(view, cfg, word_from)
    out.update(fields if fields else {"sides": held, "side": a.get("side") or b.get("side")})
    for name in _FLAT:
        if flat_a.get(name) and flat_b.get(name) and flat_a[name] != flat_b[name]:
            lost.append(Lost(name, flat_a[name], flat_b[name]))
        out[name] = flat_a.get(name) or flat_b.get(name)
    out["track_only"] = bool(flat_a.get("track_only") or (flat_b.get("track_only") and not flat_a and not of_a))
    # Values of the second entry that hold for no side yet are asked about, never taken as holding for every side.
    out["facts_side"] = a.get("facts_side") if flat_a and not flat_b else None
    return out


def _as_member(flat: Mapping[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in flat.items() if k != "role"}
    if flat.get("role"):
        out["roles"] = [{"name": str(flat["role"])}]
    return out


def _fill(mine: Mapping[str, Any], theirs: Mapping[str, Any], side: str, lost: list[Lost]) -> dict[str, Any]:
    """One side's membership with what it has none of filled in from the other entry's."""
    out = dict(mine)
    for name in _ON_A_SIDE:
        if not out.get(name):
            if theirs.get(name):
                out[name] = theirs[name]
        elif theirs.get(name) and theirs[name] != out[name]:
            lost.append(Lost(name, out[name], theirs[name], side))
    roles = list(out.get("roles") or [])
    for role in theirs.get("roles") or []:
        same = next((r for r in roles if _squashed(r.get("name")) == _squashed(role.get("name"))), None)
        if same is None:
            roles.append(role)
        elif role.get("note") and not same.get("note"):
            roles[roles.index(same)] = {**same, "note": role["note"]}
        elif role.get("note") and role["note"] != same["note"]:
            lost.append(Lost("role_note", same["note"], role["note"], side))
    if roles:
        out["roles"] = roles
    dates = list(out.get("dates") or [])
    for day in theirs.get("dates") or []:
        same = next((d for d in dates if _squashed(d.get("name")) == _squashed(day.get("name"))), None)
        if same is None:
            dates.append(day)
        elif (same["month"], same["day"]) != (day["month"], day["day"]):
            lost.append(Lost("dates", same, day, side))
        elif day.get("year") and not same.get("year"):
            dates[dates.index(same)] = {**same, "year": day["year"]}
    if dates:
        out["dates"] = dates
    return out


# ---- what may be joined ----------------------------------------------------------------------------------------------


def problem(view: Any, cfg: Any, kept_id: str, other_id: str) -> str | None:
    """Why these two can't be joined, in the person's words, or None."""
    say = lambda key, **kw: sides.word(cfg, f"same.{key}").format(**kw)  # noqa: E731
    you = cfg.workspace.user.person
    if kept_id == other_id:
        return say("themselves")
    kept, other = view.get("person", kept_id), view.get("person", other_id)
    if kept is None or other is None:
        gone = view.get("person", other_id, include_deleted=True) if other is None else None
        if gone is not None and gone.data.get("same_as"):
            return say("already", name=gone.data["full_name"])
        return say("gone")
    if other_id == you:
        return say("you")
    if kept.data.get("forgotten_on") or other.data.get("forgotten_on"):
        return say("forgotten")
    if named := settings_naming(cfg, other_id):
        return say("setting", name=other.data["full_name"], setting=", ".join(named))
    return None


def _walk(value: Any, path: str, wanted: str) -> Iterable[str]:
    if isinstance(value, str):
        if value == wanted:
            yield path
    elif isinstance(value, Mapping):
        for key, held in value.items():
            if key == wanted:
                yield path
            yield from _walk(held, f"{path}.{key}" if path else str(key), wanted)
    elif isinstance(value, list | tuple):
        for held in value:
            yield from _walk(held, path, wanted)


def settings_naming(cfg: Any, person_id: str) -> list[str]:
    """The settings that name a person by id, beside the triage rules (which a join changes) and who the workspace
    belongs to (never joined into someone), by key."""
    held = {name: f.model_dump(mode="json") if hasattr(f, "model_dump") else f for name, f in cfg.files.items()}
    found = _walk(held, "", person_id)
    return sorted({p for p in found if p not in ("watch.triage.people", "workspace.user.person")})


def rules_naming(cfg: Any, person_id: str) -> list[Any]:
    """The triage rules that name a person by id."""
    return [r for r in cfg.watch.triage if person_id in r.people]


# ---- the change ------------------------------------------------------------------------------------------------------


def apply(tx: Any, op: Any, cfg: Any, w: WriteContext, *, plugins: Any) -> list[dict[str, Any]]:
    """Make two entries one, inside the applier's transaction. Refused when they can't be, or when either changed since
    it was read."""
    if why := problem(tx, cfg, op.person, op.other):
        raise StoreError(why)
    kept, other = tx.get("person", op.person), tx.get("person", op.other)
    for held, read in ((kept, op.read_version), (other, op.other_read_version)):
        if read is not None and read != held.version:
            raise StoreError(sides.word(cfg, "same.changed").format(name=held.data["full_name"]))
    changes, _ = merged(tx, cfg, kept.data, other.data)
    if changes:
        tx.update("person", kept.id, changes, w, read_version=kept.version)
    for found, fields in list(naming(tx, tx.models, plugins.references(), other.id, kept.id)):
        tx.update(found.kind, found.id, fields, w, read_version=found.version)
    marked = tx.update("person", other.id, {"same_as": kept.id}, w, read_version=other.version)
    tx.delete("person", other.id, w, read_version=marked.version)
    return [{"kind": "person", "id": kept.id}, {"kind": "person", "id": other.id}]


# ---- taking it back --------------------------------------------------------------------------------------------------


def undo_problem(tx: Any, op: Mapping[str, Any]) -> str | None:
    """Why the join can't be taken back, or None: the entry it was joined into has itself been joined into another
    since (that join comes back first)."""
    kept = tx.get("person", str(op.get("person")), include_deleted=True)
    if kept is not None and kept.deleted and kept.data.get("same_as"):
        now = tx.get("person", kept.data["same_as"], include_deleted=True)
        name = now.data["full_name"] if now is not None else ""
        return sides.word(None, "same.joined_since").format(name=kept.data["full_name"], into=name)
    return None


def take_back(tx: Any, entries: list[dict[str, Any]], op: Mapping[str, Any], w: WriteContext) -> list[dict[str, str]]:
    """Put back every record the join changed, and return what it could not put back because it was changed since, each
    as {kind, id, field}. A record removed since stays removed."""
    kept_id, other_id = str(op["person"]), str(op["other"])
    left: list[dict[str, str]] = []
    by_record: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for entry in sorted(entries, key=lambda e: e["seq"]):
        by_record.setdefault((entry["kind"], entry["record_id"]), []).append(entry)
    for (kind, record_id), rows in by_record.items():
        current = tx.get(kind, record_id, include_deleted=True)
        if current is None:
            continue
        if current.deleted:
            if (kind, record_id) != ("person", other_id):
                continue
            tx.undelete(kind, record_id, w, read_version=current.version)
            current = tx.get(kind, record_id)
        before: dict[str, Any] = {}
        after: dict[str, Any] = {}
        for row in rows:
            if row["field"]:
                before.setdefault(row["field"], row["before"])
                after[row["field"]] = row["after"]
        changes: dict[str, Any] = {}
        if kind == "changeset":  # a step answered since was answered for the person kept, and stays as it was done
            waits_again(tx, current, before.get("ops") or [], w)
            continue
        for name, was in before.items():
            changes[name], whole = put_back(
                was, after[name], current.data.get(name), lambda v: swapped(v, other_id, kept_id)
            )
            if not whole:
                left.append({"kind": kind, "id": record_id, "field": name})
        tx.update(kind, record_id, changes, w, read_version=current.version)
    return left


def waits_again(tx: Any, change: Any, before: list[dict[str, Any]], w: WriteContext) -> None:
    """Put the steps of a change that still wait for the person back as they were `before` a join. One answered since
    stays as it was done."""
    waiting = {o["index"]: o for o in before if o.get("status") == "held"}
    ops = [waiting.get(o["index"], o) if o["status"] == "held" else o for o in change.data["ops"]]
    tx.update("changeset", change.id, {"ops": ops}, w, read_version=change.version)


def put_back(before: Any, after: Any, now: Any, image: Callable[[Any], Any]) -> tuple[Any, bool]:
    """What a value that a change took from `before` to `after` is once that change is taken back, now that it reads
    `now`, and whether all of the change could be. `image` is what the change made of an entry of a list. What was
    added or changed since stays; what was removed since stays removed."""
    if now == after:
        return before, True
    if before == after:
        return now, True
    if isinstance(now, Mapping) and isinstance(after, Mapping) and isinstance(before, Mapping):
        out: dict[str, Any] = {}
        whole = True
        for key, held in now.items():
            if key not in after:
                out[key] = held
            elif key in before:
                out[key], fine = put_back(before[key], after[key], held, image)
                whole = whole and fine
            elif held != after[key]:
                empty = type(after[key])() if isinstance(after[key], dict | list) else None
                out[key], fine = put_back(empty, after[key], held, image)
                whole = whole and fine
        for key, held in before.items():
            if key not in now and key not in after:
                out[key] = held
            elif key not in now and held != after.get(key):
                whole = False
        return out, whole
    if isinstance(now, list) and isinstance(after, list) and isinstance(before, list):
        if all(isinstance(v, Mapping) and "side" in v for v in [*now, *after, *before]):
            return _by_side(before, after, now, image)
        out_list: list[Any] = []
        used: list[int] = []
        for held in now:
            if held not in after:
                out_list.append(held)
                continue
            for i, was in enumerate(before):
                if i not in used and _same_entry(image(was), held):
                    out_list.append(was)
                    used.append(i)
        # An entry the change altered that is not there now was changed or removed since.
        missing = [was for i, was in enumerate(before) if i not in used and image(was) != was]
        return out_list, not missing
    return now, False


def _by_side(before: list, after: list, now: list, image: Callable[[Any], Any]) -> tuple[list, bool]:
    """`put_back` for a person's memberships, one for each side."""
    maps = [{str(v["side"]): v for v in values} for values in (before, after, now)]
    out, whole = put_back(*maps, image)
    return list(out.values()), whole


# ---- what will move, said before the press ---------------------------------------------------------------------------


@dataclass
class Preview:
    """What joining two entries does, before it is done."""

    kept: Any
    other: Any
    problem: str | None = None
    #: How many records of each kind name the second entry, the most first.
    moves: list[tuple[str, int]] = field(default_factory=list)
    #: The ways to reach them, and the names, the first entry gets.
    reach: list[str] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    #: The sides the first entry gets, by id.
    sides: list[str] = field(default_factory=list)
    lost: list[Lost] = field(default_factory=list)
    #: The triage rules that name the second entry, by name.
    rules: list[str] = field(default_factory=list)
    #: Messages the person said yes to that go to the second entry: each asks for a new yes.
    approved: int = 0
    #: The first entry is the person's own.
    into_you: bool = False


def preview(store: Any, cfg: Any, kept_id: str, other_id: str) -> Preview:
    """What joining `other_id` into `kept_id` would do. Raises StoreError when either isn't there."""
    view = store.read()
    kept, other = view.get("person", kept_id), view.get("person", other_id)
    if kept is None or other is None:
        raise StoreError(sides.word(cfg, "same.gone"))
    out = Preview(kept, other, problem(view, cfg, kept_id, other_id))
    if out.problem:
        return out
    changes, out.lost = merged(view, cfg, kept.data, other.data)
    counts: dict[str, int] = {}
    for found, _ in naming(view, store.plugins.records, store.plugins.references(), other_id, kept_id):
        if found.kind == "changeset" or found.kind == "signal":
            continue
        counts[found.kind] = counts.get(found.kind, 0) + 1
        if found.kind == "act" and found.data.get("status") == "approved":
            out.approved += 1
    out.moves = sorted(counts.items(), key=lambda c: (-c[1], c[0]))
    had = {v.casefold() for values in reach_lists(kept.data.get("how_to_reach")).values() for v in values}
    new = reach_lists(changes.get("how_to_reach"))
    out.reach = [v for values in new.values() for v in values if v.casefold() not in had]
    out.names = [n for n in changes.get("aliases") or [] if n not in (kept.data.get("aliases") or [])]
    before = sides.person_sides(view, cfg, dict(kept.data))
    out.sides = [s for s in changes.get("sides") or [] if s not in before]
    out.rules = [r.name for r in rules_naming(cfg, other_id)]
    out.into_you = kept_id == cfg.workspace.user.person
    return out


# ---- the person's own act --------------------------------------------------------------------------------------------


def join(
    ws: Any,
    store: Any,
    cfg: Any,
    kept_id: str,
    other_id: str,
    *,
    read_version: int | None = None,
    other_read_version: int | None = None,
) -> str:
    """Make two entries one, as the person's own change, and return its id. The triage rules that name the second
    entry are saved with the first; when they can't be, nothing is changed."""
    from engine.applier import apply_as_person, undo

    view = store.read()
    if why := problem(view, cfg, kept_id, other_id):
        raise StoreError(why)
    kept, other = view.get("person", kept_id), view.get("person", other_id)
    rules = [{"name": r.name, "both": kept_id in r.people} for r in rules_naming(cfg, other_id)]
    op = {
        "op": OP,
        "person": kept_id,
        "other": other_id,
        "read_version": read_version or kept.version,
        "other_read_version": other_read_version or other.version,
        "rules": rules,
    }
    said = sides.word(cfg, "same.summary").format(other=other.data["full_name"], name=kept.data["full_name"])
    change = apply_as_person(store, cfg, [op], said, all_or_nothing=True, edit_signals="none")
    if rules:
        try:
            _save_rules(ws, cfg, store, lambda name, people: _once_each(swapped(people, other_id, kept_id)))
        except Exception as err:
            undo(store, change)
            names = ", ".join(r["name"] for r in rules)
            why = sides.word(cfg, "same.rule").format(name=other.data["full_name"], rule=names)
            raise StoreError(why) from err
    return change


def _once_each(people: list[str]) -> list[str]:
    return list(dict.fromkeys(people))


def _save_rules(ws: Any, cfg: Any, store: Any, change: Callable[[str, list[str]], list[str]]) -> None:
    """Save the triage rules with the people each names changed; nothing is saved when none changes."""
    from engine import settings as config_screens

    before = [r.model_dump(mode="json", exclude_defaults=True) for r in cfg.watch.triage]
    after = [
        {**r, "people": change(str(r.get("name") or ""), list(r["people"]))} if r.get("people") else r for r in before
    ]
    if after == before:
        return
    config_screens.save(
        ws,
        cfg,
        store,
        changes={"watch.triage": after},
        reset=[],
        read_fingerprint=config_screens.fingerprint(ws.config_dir),
        allow=("watch.triage",),
    )


def put_rules_back(ws: Any, cfg: Any, store: Any, changeset_id: str) -> bool:
    """Once a join was taken back, put the second entry back on the triage rules that named it. A rule removed since,
    or that no longer names the first entry, stays as it is. Returns whether the rules are as they should be: they
    aren't when they could not be saved."""
    found = store.read().get("changeset", changeset_id)
    ops = [o["op"] for o in (found.data["ops"] if found else []) if o["status"] == "undone" and o["op"].get("op") == OP]
    named = {r["name"]: (op["person"], op["other"], r["both"]) for op in ops for r in op.get("rules") or []}
    if not named:
        return True

    def again(name: str, people: list[str]) -> list[str]:
        if name not in named:
            return people
        kept, other, both = named[name]
        if kept not in people or other in people:
            return people
        return [*people, other] if both else [other if p == kept else p for p in people]

    try:
        _save_rules(ws, cfg, store, again)
    except Exception:
        return False
    return True
