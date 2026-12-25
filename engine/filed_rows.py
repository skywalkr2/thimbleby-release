"""Where the items that left the "which side" question went (design 7.20 and 6.32).

An item that waits under a side on a guess (`engine.filing.waiting`) leaves the question by itself as well as by the
person's answer. Handled for you lists each one that did, in the last `watch.handled_keep_days`, with where it is now
and who put it there:

- `filed`, the assistant or a rule: a later change gave it a project, or a reason that is no longer a guess, or a newer
  fact that was placed took the waiting one's place;
- `moved`, the person;
- `kept`, the person saying it stays;
- `known`, filed with no question, since whose it is says where it goes: the side the sender is on, the person's word on
  a sender's mail, or the rest of its conversation (`by` and `word` say which).

An item the assistant closed is in the list of its own closes (`engine.closes`). "That's wrong" moves an item to the
side the person names, as "Wrong side?" does (`filing.wrong_side`), and on one filed from the person's own answer
(`again`) takes that answer back and asks again (`whose.ask_again`). Reads only: nothing here changes a record, calls AI
or reaches a service.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from engine import filing, sides, whose
from engine.closes import changesets_since
from engine.handled import _expired, _moment, kept_since
from engine.unfiled import KINDS, PERSON, _projects

How = Literal["filed", "moved", "kept", "known"]
#: The reasons that file something with no question because of whose it is.
_KNOWN = ("people", "sender", "thread")


@dataclass(frozen=True)
class FiledRow:
    """An item that left the question: what it is, how and when it left, where it is now (`project`, its name, and the
    side that project is on) and the other sides it can be moved to, each as (its top project, its name)."""

    kind: str
    id: str
    version: int
    title: str
    how: How
    at: str
    project: str
    where: str
    side: str | None
    others: tuple[tuple[str, str], ...]
    by: str | None = None
    word: str | None = None
    again: bool = False


def _on_a_guess(view: Any, cfg: Any, kind: str, data: dict[str, Any], personal: str, others: list[str]) -> bool:
    """Whether an item filed as `data` says waited for an answer: right under Personal with no reason or the rules'
    guess for one, or beside the person's side on that guess."""
    where = _projects(kind, data)
    reason = data.get("filed_by") or {}
    if where == [personal]:
        return not reason or bool(reason.get("unsure"))
    return filing._beside(view, cfg, where, reason, others) is not None


def _named(op: dict[str, Any]) -> tuple[str | None, str] | None:
    """The record an op changes, when it names one that was there already: (its kind when the op says it, its id)."""
    record = op.get("record")
    if isinstance(record, dict) and record.get("id"):
        return record.get("kind"), str(record["id"])
    return (None, str(op["id"])) if isinstance(op.get("id"), str) else None


def _touched(view: Any, cutoff: datetime) -> list[tuple[str, str]]:
    """The items the changes since the cutoff name or made, each once, oldest change first."""
    found: dict[tuple[str, str], None] = {}
    for change in changesets_since(view, cutoff):
        for outcome in change.data["ops"]:
            op = (outcome.get("op") or {}) if outcome.get("status") == "applied" else {}
            if op:
                made = [(r.get("kind"), str(r.get("id"))) for r in outcome.get("records") or []]
                found.update({(k, i): None for k, i in made if k in KINDS and _known(view, k, view.get(k, i))})
            if op.get("op") == "fact" and op.get("supersedes"):
                found.update(
                    {("fact", str(r["id"])): None for r in outcome.get("records") or [] if r["kind"] == "fact"}
                )
                continue
            named = _named(op)
            if named is None:
                continue
            for kind in [named[0]] if named[0] else KINDS:
                if kind in KINDS and view.get(kind, named[1]) is not None:
                    found[(kind, named[1])] = None
    return list(found)


def _known(view: Any, kind: str, record: Any) -> str | None:
    """When an item was filed by whose it is; None for one that wasn't, or that someone has moved since."""
    reason = (record.data.get("filed_by") or {}) if record is not None else {}
    if reason.get("by") not in _KNOWN or reason.get("unsure"):
        return None
    if _projects(kind, record.data) != [reason.get("project")]:
        return None
    steps = view.ledger(kind=kind, record_id=record.id, fields=("filed_by",))
    return str(steps[-1]["at"]) if steps else view.creators(kind)[record.id][1]


def _left(view: Any, cfg: Any, kind: str, record: Any, personal: str, others: list[str]) -> tuple[How, str] | None:
    """How and when an item last left the question by a change to where it is filed or why; None when it never waited,
    or waits still. Its earlier states are read back from the ledger."""
    field_name = KINDS[kind][1]
    names = (field_name, "filed_by")
    if _on_a_guess(view, cfg, kind, record.data, personal, others):
        return None
    state = {name: record.data.get(name) for name in names}
    steps: dict[str, list[dict[str, Any]]] = {}
    for entry in view.ledger(kind=kind, record_id=record.id, fields=names):
        steps.setdefault(str(entry["changeset"] or entry["seq"]), []).append(entry)
    for step in reversed(list(steps.values())):
        for entry in reversed(step):
            state[entry["field"]] = entry["before"]
        if state[field_name] and _on_a_guess(view, cfg, kind, state, personal, others):
            return ("moved" if step[-1]["actor"] == PERSON else "filed"), str(step[-1]["at"])
    earlier = view.get("fact", record.data["supersedes"]) if kind == "fact" and record.data.get("supersedes") else None
    if earlier is not None and _on_a_guess(view, cfg, kind, earlier.data, personal, others):
        return "filed", view.creators(kind)[record.id][1]
    return None


def _kept_at(view: Any) -> dict[str, str]:
    """When the person last said each item stays where it is, by item id."""
    found: dict[str, str] = {}
    for signal in view.list("signal"):
        said = filing._noted(signal)
        if said is None or said.get("action") != "keep" or filing._undone(view, said.get("step")):
            continue
        for ref in signal.data["refs"]:
            found[ref] = max(found.get(ref, ""), str(signal.data["at"]))
    return found


def rows(store: Any, cfg: Any, now: datetime | None = None, side: str | None = None) -> list[FiledRow]:
    """Every item that left the question in the days Handled for you keeps, newest first, each once. With a `side`, only
    those that are on it now. None without a personal project or another side: nothing was ever asked."""
    view = store.read()
    personal = sides.personal_project(view, cfg)
    others = [s.project for s in sides.side_list(view, cfg)]
    if personal is None or not others:
        return []
    cutoff = kept_since(cfg, now)
    names = sides.side_names(view, cfg)
    kept = {ref: at for ref, at in _kept_at(view).items() if not _expired(at, cutoff)}
    items = dict.fromkeys(_touched(view, cutoff))
    for ref in kept:
        items.update({(kind, ref): None for kind in KINDS if view.get(kind, ref) is not None})
    replaced = {f.data["supersedes"] for f in view.shared_having("fact", ("supersedes",)) if f.data.get("supersedes")}
    found = []
    for kind, record_id in items:
        record = view.get(kind, record_id)
        where = _projects(kind, record.data)
        if (
            len(where) != 1
            or view.creators(kind).get(record_id, (PERSON, ""))[0] == PERSON
            or (kind == "fact" and record_id in replaced)
            or (kind == "note" and filing.from_input(view, record.data))
        ):
            continue
        left = _left(view, cfg, kind, record, personal, others)
        if left is None and record_id in kept:
            left = ("kept", kept[record_id])
        if left is None or left[0] != "kept":
            known = _known(view, kind, record)
            left = ("known", known) if known else left
        if left is None or _expired(left[1], cutoff):
            continue
        project = view.get("project", where[0])
        on = sides.side_of_project(view, cfg, where[0])
        if project is None or (side is not None and on != side):
            continue
        why = record.data.get("filed_by") or {}
        found.append(
            FiledRow(
                kind=kind,
                id=record_id,
                version=record.version,
                title=" ".join(str(record.data.get(KINDS[kind][0]) or "").split()),
                how=left[0],
                at=left[1],
                project=where[0],
                where=str(project.data["name"]),
                side=on,
                others=tuple((i, names[i]) for i in sides.side_ids(view, cfg) if i != on and i in names),
                by=why["by"] if left[0] == "known" else None,
                word=(sides.person_name(view, why.get("person")) if why.get("by") == "people" else why.get("word"))
                if left[0] == "known"
                else None,
                again=left[0] == "known" and whose.can_ask_again(view, cfg, record.data),
            )
        )
    return sorted(found, key=lambda r: (_moment(r.at), r.id), reverse=True)
