"""Two entries that are one company (design 6.11; `organization.same`).

The person says that two organizations on their list are one. In one change with one Undo:

- everything that names the one that goes names the one that stays: the people under it, and what still waits for the
  person. What already happened keeps the id it had (`person_same.naming`);
- the entry its mail is kept on (`Person.stands_for`) becomes part of the other's, so mail from either address finds the
  one company there is;
- the one that stays keeps its own name and notes. It gets the other's names as other names of its own, the other's
  notes when it has none, and its side when it is on none;
- the one that goes is removed. It keeps its id and says where it went (`Organization.same_as`), so an id still written
  somewhere, as in an answer begun before the join, means the one that stayed (`person_same.followed`).

Two join only on one side, or when one of them is on none: each side keeps its own entry of a company. One that is the
person's own work stays. Undo is the usual one: refused, with nothing put back, when something it would put back was
changed since.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from engine import companies, organizations, person_facts, person_memberships, person_same, sides
from engine.storage import StoreError, WriteContext

OP = "organization.same"
KIND = "organization"


# ---- which two may be one --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Place:
    """Where an organization is, as far as joining it goes."""

    #: The sides it is on itself.
    on: frozenset[str] = frozenset()
    #: The sides its people and the entry of its mail are on.
    people: frozenset[str] = frozenset()
    #: Whether a job, a business or another project of the person's is its work, so the two hold one name.
    own: bool = False


def places(view: Any, cfg: Any) -> dict[str, Place]:
    """Where every organization on the list is, in one look at the people."""
    found: dict[str, set[str]] = defaultdict(set)
    for person in view.list("person"):
        if person.id == cfg.workspace.user.person:
            continue  # the person is on every side, whatever business is theirs
        held = sides.person_sides(view, cfg, person.data)
        for org in organizations.works_for(person.data):
            found[org] |= {s for s in held if person_facts.value(person.data, "org", s) == org} or set(held)
        if org := person.data.get("stands_for"):
            found[org] |= set(held)
    return {
        o.id: Place(
            organizations.sides_of(view, cfg, o),
            frozenset(found[o.id]),
            bool(view.find("project", {"organization": o.id})),
        )
        for o in view.list(KIND)
    }


def _may(a: Place, b: Place) -> bool:
    """Whether two in these places may be one: on the same side, or one of them on none. One on none whose people are
    on a side stands with them, so nobody ends up under an organization of a side they aren't on."""
    if a.own and b.own:
        return False
    if a.on and b.on:
        return a.on == b.on
    if a.on or b.on:
        placed, other = (a, b) if a.on else (b, a)
        return other.people <= placed.on
    return not a.people or not b.people or bool(a.people & b.people)


def can_join(view: Any, cfg: Any) -> set[str]:
    """The organizations that there is another one to join with."""
    found = places(view, cfg)
    count = Counter(found.values())
    fits = {p for p in count if any(_may(p, q) and (p != q or count[q] > 1) for q in count)}
    return {org for org, place in found.items() if place in fits}


def choices(view: Any, cfg: Any, org_id: str) -> list[Any]:
    """The organizations this one may be joined with, by name."""
    found = places(view, cfg)
    if org_id not in found:
        return []
    fits = [o for o in view.list(KIND) if o.id != org_id and _may(found[org_id], found[o.id])]
    return sorted(fits, key=lambda o: (str(o.data["name"]).casefold(), o.id))


def _say(cfg: Any, key: str, **names: Any) -> str:
    return sides.word(cfg, f"companies.same.{key}").format(**names)


def problem(view: Any, cfg: Any, stays_id: str, goes_id: str) -> str | None:
    """Why these two can't be joined, in the person's words, or None."""
    if stays_id == goes_id:
        return _say(cfg, "itself")
    stays, goes = view.get(KIND, stays_id), view.get(KIND, goes_id)
    if stays is None or goes is None:
        return _say(cfg, "gone")
    found = places(view, cfg)
    if found[goes_id].own:
        if found[stays_id].own:
            return _say(cfg, "both_own")
        return _say(cfg, "own", name=goes.data["name"])
    if not _may(found[stays_id], found[goes_id]):
        return _say(cfg, "other_side", name=stays.data["name"], other=goes.data["name"])
    if named := person_same.settings_naming(cfg, goes_id):
        return _say(cfg, "setting", name=goes.data["name"], setting=", ".join(named))
    return None


# ---- the change ------------------------------------------------------------------------------------------------------


def merged(view: Any, cfg: Any, stays: Any, goes: Any) -> dict[str, Any]:
    """What the one that stays gets from the other."""
    a, b = stays.data, goes.data
    known = {str(n).casefold() for n in (a["name"], *(a.get("aliases") or []))}
    out: dict[str, Any] = {}
    new = [n for n in dict.fromkeys([b["name"], *(b.get("aliases") or [])]) if n.casefold() not in known]
    if new:
        out["aliases"] = [*(a.get("aliases") or []), *new]
    if not (a.get("notes") or "").strip() and (b.get("notes") or "").strip():
        out["notes"] = b["notes"]
    if b.get("side") and not organizations.sides_of(view, cfg, stays):
        out["side"] = b["side"]
    return out


def apply(tx: Any, op: Any, cfg: Any, w: WriteContext, *, plugins: Any) -> list[dict[str, Any]]:
    """Make two one, inside the applier's transaction. Refused when they can't be, or when either changed since it was
    read."""
    if why := problem(tx, cfg, op.stays, op.goes):
        raise StoreError(why)
    stays, goes = tx.get(KIND, op.stays), tx.get(KIND, op.goes)
    for held, read in ((stays, op.stays_version), (goes, op.goes_version)):
        if read != held.version:
            raise StoreError(_say(cfg, "changed", name=held.data["name"]))
    references = plugins.references()
    if changes := merged(tx, cfg, stays, goes):
        tx.update(KIND, stays.id, changes, w, read_version=stays.version)
    mail = companies.entries(tx)
    for theirs in mail.get(goes.id, []) if mail.get(stays.id) else []:
        ours = tx.get("person", mail[stays.id][0].id)
        if fields := person_same.merged(tx, cfg, ours.data, theirs.data)[0]:
            tx.update("person", ours.id, fields, w, read_version=ours.version)
        _name_instead(tx, references, "person", theirs.id, ours.id, w)
        _remove(tx, "person", theirs.id, ours.id, w)
    _name_instead(tx, references, KIND, goes.id, stays.id, w)
    _remove(tx, KIND, goes.id, stays.id, w)
    organizations.keep_names_together(tx, cfg, KIND, stays.id, None, stays.data["name"], w)
    return [{"kind": KIND, "id": stays.id}, {"kind": KIND, "id": goes.id}]


def _name_instead(tx: Any, references: Mapping[str, Any], kind: str, goes: str, stays: str, w: WriteContext) -> None:
    for found, fields in list(person_same.naming(tx, tx.models, references, goes, stays, kind=kind)):
        if found.kind == "person":
            # Where somebody works is kept on their side from the next start of the app on. It is put there now, so
            # that start changes nothing the Undo would have to leave.
            fields |= person_memberships.moved({**found.data, **fields}) or {}
        tx.update(found.kind, found.id, fields, w, read_version=found.version)


def _remove(tx: Any, kind: str, goes: str, stays: str, w: WriteContext) -> None:
    marked = tx.update(kind, goes, {"same_as": stays}, w, read_version=tx.get(kind, goes).version)
    tx.delete(kind, goes, w, read_version=marked.version)


# ---- taking it back --------------------------------------------------------------------------------------------------


def undo_problem(tx: Any, op: Mapping[str, Any]) -> str | None:
    """Why the join can't be taken back, or None: the one that stayed has itself been joined with another since, and
    that join comes back first."""
    stays = tx.get(KIND, str(op["stays"]), include_deleted=True)
    if stays is None or not stays.deleted or not stays.data.get("same_as"):
        return None
    now = tx.get(KIND, stays.data["same_as"], include_deleted=True)
    return _say(None, "joined_since", name=stays.data["name"], into=now.data["name"] if now is not None else "")


def bring_back(tx: Any, op: Mapping[str, Any], rows: list[dict[str, Any]], w: WriteContext) -> list[dict[str, Any]]:
    """Bring back what the join removed, and the steps that wait as they were. Returns the other ledger entries, for
    the Undo to revert: with the removed ones back first, an id put back means the entry it named again."""
    removed = {(r["kind"], r["record_id"]) for r in rows if r["field"] is None}
    for kind, record_id in removed:
        gone = tx.get(kind, record_id, include_deleted=True)
        if gone.deleted:
            tx.undelete(kind, record_id, w, read_version=gone.version)
            tx.update(kind, record_id, {"same_as": None}, w, read_version=tx.get(kind, record_id).version)
    waited: dict[str, Any] = {}
    for row in rows:
        if row["kind"] == "changeset" and row["field"] == "ops":
            waited.setdefault(row["record_id"], row["before"])
    for record_id, before in waited.items():
        if (held := tx.get("changeset", record_id)) is not None:
            person_same.waits_again(tx, held, before, w)
    return [r for r in rows if r["kind"] != "changeset" and (r["kind"], r["record_id"]) not in removed]


# ---- what will move, said before the press ---------------------------------------------------------------------------


@dataclass
class Preview:
    """What joining two does, before it is done."""

    stays: Any
    goes: Any
    problem: str | None = None
    #: How many people work for the one that goes, and how much is open with it, as its page counts it.
    people: int = 0
    todos: int = 0
    questions: int = 0
    #: The names the one that stays gets as other names of its own.
    names: list[str] = field(default_factory=list)
    #: The notes that are lost because both have some.
    lost_notes: str | None = None
    #: Messages the person said yes to that go to the one that goes: each asks for a new yes.
    approved: int = 0


def preview(store: Any, cfg: Any, stays_id: str, goes_id: str) -> Preview:
    """What joining `goes_id` into `stays_id` would do. Raises StoreError when either isn't there."""
    from engine.record_page import open_by_organization

    view = store.read()
    stays, goes = view.get(KIND, stays_id), view.get(KIND, goes_id)
    if stays is None or goes is None:
        raise StoreError(_say(cfg, "gone"))
    out = Preview(stays, goes, problem(view, cfg, stays_id, goes_id))
    if out.problem:
        return out
    out.people = sum(goes_id in organizations.works_for(p.data) for p in view.list("person"))
    actions, questions = open_by_organization(view, cfg.workspace.user.person, cfg).get(goes_id, ([], []))
    out.todos, out.questions = len(actions), len(questions)
    changes = merged(view, cfg, stays, goes)
    had = stays.data.get("aliases") or []
    out.names = [n for n in changes.get("aliases") or [] if n not in had]
    theirs = (goes.data.get("notes") or "").strip()
    if theirs and "notes" not in changes and theirs != (stays.data.get("notes") or "").strip():
        out.lost_notes = theirs
    mail = companies.entries(view)
    if mail.get(stays_id):
        going = {p.id for p in mail.get(goes_id, [])}
        out.approved = sum(
            any(r.get("person") in going for r in (a.data.get("target") or {}).get("recipients") or [])
            for a in view.find("act", {"status": "approved"})
        )
    return out


# ---- the person's own act --------------------------------------------------------------------------------------------


def join(store: Any, cfg: Any, stays_id: str, goes_id: str, *, stays_version: int, goes_version: int) -> str:
    """Make two one, as the person's own change, and return its id."""
    from engine.applier import apply_as_person

    view = store.read()
    if why := problem(view, cfg, stays_id, goes_id):
        raise StoreError(why)
    op = {
        "op": OP,
        "stays": stays_id,
        "goes": goes_id,
        "stays_version": stays_version,
        "goes_version": goes_version,
    }
    stays, goes = (view.get(KIND, i).data["name"] for i in (stays_id, goes_id))
    said = _say(cfg, "summary", other=goes, name=stays)
    return apply_as_person(store, cfg, [op], said, all_or_nothing=True, edit_signals="none")
