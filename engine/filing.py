"""Filing when unsure (design 6.32, "Filing, the brief and facts after the reviewer's second pass").

When the filing ranks (`engine.sides.file_by_people`) can't tell whether an item belongs to Personal or to another side,
the item waits under Personal, the more private level. This module reads those items back and offers the one grouped
question that moves them. Each item is listed once: items that could be the same sides' (the sides the watched source
they came from serves, else every other side) are one question, with a choice of those sides that starts on the first
("These 4 items look like a side's. Move them there?") and Move and Keep under Personal. At most one question a day
for a set of sides, until each of them has been answered. Nothing here decides a filing: the ranks do, and the person's
click moves.

An item counts as waiting under Personal on a guess when it sits directly under the personal project, the assistant
made it after the side existed, and either no signal stamped a reason on it (`filed_by` is empty) or the reason is only
the rules' guess for a project the assistant left empty (`filed_by.unsure`). An item the rules filed beside the
person's side on that same kind of guess (it sits under a side's project, `filed_by.unsure`, and still where the rules
put it) is asked about too, grouped by the side it was filed to: it could move to Personal or to another side, and Keep
leaves it where it is. Move is the person's own
change (`record.edit` of the item's project, in one changeset with Undo, recorded as a correction like any edit of
something the assistant set; it clears the rules' reason, since the person has now decided). Keep and Move each leave a
signal (`suggestion_dismissed`, `suggestion_chosen`) whose note
names the side, so a kept item is never asked about again and a side is asked about once a day. Moving the same sender's
items a second time proposes a standing rule that says where that sender's mail goes, held for Keep like other learning.
Reads only, except `move`, `keep` and the proposal the second move makes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parseaddr
from typing import Any

from engine import sides
from engine.unfiled import KINDS, PERSON, _projects, from_input

#: What a filing signal's note names as its kind, so it is told from the other suggestion signals.
SIGNAL_KIND = "filing"


@dataclass(frozen=True)
class Waiting:
    """An item under Personal on a guess: what it is, the version the person saw and the sides it could be on."""

    kind: str
    id: str
    version: int
    text: str
    created_at: str
    could_be: tuple[str, ...]
    filed_to: str | None = None


@dataclass(frozen=True)
class Choice:
    """A side an item could move to: its top project and its name."""

    project: str
    name: str


@dataclass
class Question:
    """The question for a set of sides: the sides the items could be on (`sides`, in the person's order) and the items,
    newest first, each in exactly one question. `side` and `name` are the side the choice starts on: the first, which is
    the one side the items' source serves when it serves one."""

    sides: list[Choice]
    items: list[Waiting] = field(default_factory=list)
    #: The side the items were filed to on a guess, for items that sit beside the person's side rather than under
    #: Personal; none for items under Personal.
    kept_under: Choice | None = None

    @property
    def side(self) -> str:
        return self.sides[0].project

    @property
    def name(self) -> str:
        return self.sides[0].name


@dataclass(frozen=True)
class Summary:
    """What the Today line for the questions says: how many items, the one side's name when only one is asked about
    (none with several), the oldest item's time and the side the items sit on now (none when they sit on several)."""

    count: int
    subject: str | None
    since: str
    side: str | None = None


@dataclass(frozen=True)
class Moved:
    """What a move did: its changeset (for Undo), how many items moved, the rule it proposed, if any, and how many of
    the items asked about were kept where they are in the same step."""

    changeset: str
    count: int
    rule: str | None = None
    kept: int = 0


def _at(value: Any) -> datetime:
    when = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _source_of(data: dict[str, Any]) -> str | None:
    evidence = data.get("evidence") or {}
    return data.get("source") or (evidence.get("source") if isinstance(evidence, dict) else None)


def _watched(view: Any, data: dict[str, Any]) -> dict[str, Any]:
    source_id = _source_of(data)
    source = view.get("source", source_id) if source_id and source_id != "note" else None
    return (source.data.get("watched") if source is not None else None) or {}


def _could_be(view: Any, cfg: Any, data: dict[str, Any], others: list[str]) -> list[str]:
    """The sides besides Personal an item could be on: those its watched source serves when it serves several, else
    every other side."""
    watched = _watched(view, data)
    for watch in cfg.watch.sources:
        if watched and watch.id == watched.get("source"):
            served = [s for s in others if s in set(watch.sides)]
            if served:
                return served
    return others


def sender_of(view: Any, data: dict[str, Any]) -> str | None:
    """The address of the message an item came from (lower case), when it came from a watched mail item."""
    watched = _watched(view, data)
    if not watched.get("source") or not watched.get("key"):
        return None
    for snap in view.find("snapshot", {"source": watched["source"], "key": watched["key"]}):
        message = snap.data.get("message") or {}
        address = parseaddr(message.get("sender") or "")[1].strip().lower()
        if address:
            return address
    return None


def _noted(signal: Any) -> dict[str, Any] | None:
    """The filing note a signal carries, or none for any other signal."""
    try:
        said = json.loads(signal.data.get("note") or "")
    except ValueError:
        return None
    return said if isinstance(said, dict) and said.get("kind") == SIGNAL_KIND else None


def _kept(view: Any, personal: str | None = None) -> set[str]:
    """The ids of the items the person said to keep where they are, and those they moved to Personal (a move that was
    undone is none): either way they have decided, so nothing asks again."""
    found: set[str] = set()
    for signal in view.list("signal"):
        said = _noted(signal)
        if said is None:
            continue
        if (said.get("action") == "keep" and not _undone(view, said.get("step"))) or (
            said.get("action") == "move"
            and personal is not None
            and said.get("subject") == personal
            and not _undone(view, signal.data.get("changeset"))
        ):
            found.update(signal.data["refs"])
    return found


def _beside(view: Any, cfg: Any, where: list[str], reason: dict[str, Any], others: list[str]) -> str | None:
    """The side an item the rules filed on a guess sits on, when it is beside the person's side and is still where
    the rules put it; none for anything else (under Personal, filed by the assistant or the person, or moved since)."""
    if not reason.get("unsure") or len(where) != 1 or where[0] != reason.get("project"):
        return None
    side = sides.side_of_project(view, cfg, where[0])
    return side if side in others else None


def waiting(view: Any, cfg: Any) -> list[Waiting]:
    """Every open item the assistant put under Personal on a guess, and every one the rules filed beside the person's
    side on a guess, newest first. None without a personal project or another side."""
    personal = sides.personal_project(view, cfg)
    others = sides.side_list(view, cfg)
    if personal is None or not others:
        return []
    made = view.creators("project")
    starts = [_at(made[s.project][1]) for s in others if s.project in made]
    since = min(starts) if starts else None
    other_ids = [s.project for s in others]
    every = [personal, *other_ids]
    kept = _kept(view, personal)
    replaced = {f.data["supersedes"] for f in view.shared_having("fact", ("supersedes",)) if f.data.get("supersedes")}
    found: list[Waiting] = []
    for kind, (text_field, _, open_statuses) in KINDS.items():
        creators = view.creators(kind)
        # What the person made themselves is never asked about, so only the records someone else made are read.
        for record in view.shared_among(kind, [rid for rid, (who, _) in creators.items() if who != PERSON]):
            data = record.data
            who, at = creators.get(record.id, (PERSON, ""))
            reason = data.get("filed_by") or {}
            where = _projects(kind, data)
            beside = _beside(view, cfg, where, reason, other_ids)
            if (
                who == PERSON
                or record.id in kept
                or (where != [personal] and beside is None)
                or (where == [personal] and reason and not reason.get("unsure"))
                or (open_statuses and data.get("status") not in open_statuses)
                or (kind == "fact" and record.id in replaced)
                or (kind == "note" and from_input(view, data))
                or (since is not None and at and _at(at) < since)
            ):
                continue
            could = _could_be(view, cfg, data, other_ids) if beside is None else [p for p in every if p != beside]
            found.append(
                Waiting(kind, record.id, record.version, str(data.get(text_field) or ""), at, tuple(could), beside)
            )
    return sorted(found, key=lambda i: (i.created_at, i.id), reverse=True)


def _answered_today(view: Any, cfg: Any, side: str, now: datetime) -> bool:
    """Whether the person already answered the question for this side today (Move or Keep)."""
    from engine.today import zone

    here = zone(cfg)
    today = now.astimezone(here).date()
    for signal in view.list("signal"):
        said = _noted(signal)
        if said is None or said.get("subject") != side or _undone(view, said.get("step")):
            continue
        if _at(signal.data["at"]).astimezone(here).date() == today:
            return True
    return False


def questions(view: Any, cfg: Any, now: datetime) -> list[Question]:
    """The questions to ask now: the waiting items grouped by the sides they could be on, each item once, a group's
    question held back while every one of its sides was answered today. Groups in the order of their first side in the
    person's list of sides, then the rest."""
    items = waiting(view, cfg)
    order = {p: n for n, p in enumerate(sides.side_ids(view, cfg))}
    names = sides.side_names(view, cfg)
    groups: dict[tuple[str | None, tuple[str, ...]], list[Waiting]] = {}
    for item in items:
        could = tuple(sorted(item.could_be, key=lambda p: order.get(p, len(order))))
        groups.setdefault((item.filed_to, could), []).append(item)
    asked: list[Question] = []
    for (filed_to, could), mine in sorted(
        groups.items(), key=lambda g: (g[0][0] is not None, [order.get(p, len(order)) for p in g[0][1]], g[0][0] or "")
    ):
        if all(_answered_today(view, cfg, p, now) for p in could):
            continue
        under = Choice(filed_to, names[filed_to]) if filed_to in names else None
        asked.append(Question([Choice(p, names[p]) for p in could if p in names], mine, under))
    return [q for q in asked if q.sides]


def summary(view: Any, cfg: Any, now: datetime) -> Summary | None:
    """The one Today line for all the questions (the line plugs into Today's review group): how many items, which side
    when there is only one and the items sit under Personal (items filed beside a side name none), and the oldest
    item's time; none when there is nothing to ask."""
    asked = questions(view, cfg, now)
    if not asked:
        return None
    every = {(i.kind, i.id): i for q in asked for i in q.items}
    personal = sides.personal_project(view, cfg)
    held = {q.kept_under.project if q.kept_under is not None else personal for q in asked}
    return Summary(
        count=len(every),
        subject=asked[0].name if len(asked) == 1 and len(asked[0].sides) == 1 and asked[0].kept_under is None else None,
        since=min((i.created_at for i in every.values()), default=""),
        side=next(iter(held)) if len(held) == 1 else None,
    )


# ---- Move and Keep ---------------------------------------------------------------------------------------------------


def move_ops(view: Any, cfg: Any, side: str, items: list[tuple[str, str, int | None]]) -> list[dict[str, Any]]:
    """The edits that move these items to a side (or to Personal): one `record.edit` each, with the version the person
    saw. Refused, naming the item, for one that is neither under Personal nor still where the rules guessed it went,
    or isn't a kind that can be filed."""
    personal = sides.personal_project(view, cfg)
    if side not in sides.side_ids(view, cfg):
        raise ValueError("that isn't one of your sides")
    ops = []
    for kind, record_id, seen in items:
        if kind not in KINDS:
            raise ValueError(f"a {kind} can't be filed under a project")
        record = view.get(kind, record_id)
        if record is None:
            raise ValueError(f"there is no {kind} {record_id}")
        where = _projects(kind, record.data)
        reason = record.data.get("filed_by") or {}
        guessed = _beside(view, cfg, where, reason, [s.project for s in sides.side_list(view, cfg)]) is not None
        if where != [personal] and not guessed:
            raise ValueError(f"{kind} {record_id} was moved meanwhile")
        if where == [side]:
            raise ValueError(f"{kind} {record_id} is under that side already")
        field_name = KINDS[kind][1]
        fields = {field_name: [side] if field_name == "projects" else side}
        if reason:
            fields["filed_by"] = None  # the person decided, so the rules' reason no longer stands
        ops.append(
            {
                "op": "record.edit",
                "record": {"kind": kind, "id": record_id},
                "fields": fields,
                "read_version": seen or record.version,
            }
        )
    from_personal = [i for i in items if _projects(i[0], view.get(i[0], i[1]).data) == [personal]]
    return [*ops, *_notes_of(view, personal, side, from_personal)]


def _notes_of(
    view: Any, personal: str | None, side: str, items: list[tuple[str, str, int | None]]
) -> list[dict[str, Any]]:
    """The edits that move the notes kept from the same inputs along with the items: a note takes its input's side."""
    moved = {(kind, rid) for kind, rid, _ in items}
    inputs = {src for kind, rid, _ in items if kind != "note" and (src := _source_of(view.get(kind, rid).data))}
    return [
        {
            "op": "record.edit",
            "record": {"kind": "note", "id": note.id},
            "fields": {"project": side},
            "read_version": note.version,
        }
        for note in view.list("note")
        if ("note", note.id) not in moved and note.data.get("source") in inputs and note.data.get("project") == personal
    ]


def _note(action: str, side: str, **more: Any) -> str:
    return json.dumps({"kind": SIGNAL_KIND, "subject": side, "action": action, **more})


def _check_kept(view: Any, cfg: Any, side: str, items: list[tuple[str, str, int | None]]) -> None:
    if side not in sides.side_ids(view, cfg):
        raise ValueError("that isn't one of your sides")
    for kind, record_id, _ in items:
        if kind not in KINDS or view.get(kind, record_id) is None:
            raise ValueError(f"there is no {kind} {record_id}")


def move(
    store: Any,
    cfg: Any,
    side: str,
    items: list[tuple[str, str, int | None]],
    now: datetime | None = None,
    keep_items: list[tuple[str, str, int | None]] | None = None,
) -> Moved:
    """Move the items to the side as the person's own change, in one changeset with Undo; the step is one correction the
    assistant learns from, however many items it moves. Each moved item is noted (`suggestion_chosen`) so the side
    isn't asked again today; moving the same sender's items a second time proposes a rule for that sender.
    `keep_items` are the others the question held, which stay where they are in the same step: each is noted as kept,
    and Undo of the move takes that note back too, so one Undo covers the whole step."""
    from engine.applier import apply_as_person
    from engine.dispatcher import signal

    now = now or datetime.now(UTC)
    view = store.read()
    kept_items = keep_items or []
    _check_kept(view, cfg, side, kept_items)
    ops = move_ops(view, cfg, side, items)
    name = sides.side_names(view, cfg).get(side, "")
    changeset = apply_as_person(
        store, cfg, ops, sides.word(cfg, "filing.move_summary").format(side=name), edit_signals="one"
    )
    view = store.read()
    for kind, rid, _ in items:
        senders = [s] if (s := sender_of(view, view.get(kind, rid).data)) else []
        signal(
            store,
            "suggestion_chosen",
            [rid],
            note=_note("move", side, senders=senders, count=1, step=changeset),
            now=now,
            changeset=changeset,
        )
    for _, rid, _ in kept_items:
        signal(store, "suggestion_dismissed", [rid], note=_note("keep", side, change="1", step=changeset), now=now)
    proposed = None
    for sender in sorted({s for kind, rid, _ in items if (s := sender_of(view, view.get(kind, rid).data))}):
        if moves_of(store.read(), side, sender) >= 2:
            proposed = proposed or propose_rule(store, cfg, side, name, sender, now)
    return Moved(changeset, len(items), proposed, len(kept_items))


def keep(store: Any, cfg: Any, side: str, items: list[tuple[str, str, int | None]], now: datetime | None = None) -> str:
    """Keep the items where they are (under Personal, or the side the rules filed them to): they are never asked about
    again, and the side isn't asked again today. Nothing about the items changes. Each item has its own signal; returns
    the first one's id."""
    from engine.dispatcher import signal

    _check_kept(store.read(), cfg, side, items)
    when = now or datetime.now(UTC)
    made = [
        signal(store, "suggestion_dismissed", [rid], note=_note("keep", side, change="1"), now=when)
        for _, rid, _ in items
    ]
    return made[0]


# ---- a rule after the second move ------------------------------------------------------------------------------------


def _undone(view: Any, changeset: str | None) -> bool:
    found = view.get("changeset", changeset) if changeset else None
    return found is not None and any(o.get("status") == "undone" for o in found.data["ops"])


def moves_of(view: Any, side: str, sender: str) -> int:
    """How many times the person moved items from this sender to the side (each Move is one, and one that was undone
    is none)."""
    steps: set[str | None] = set()
    for signal in view.list("signal"):
        said = _noted(signal)
        if (
            signal.data["kind"] == "suggestion_chosen"
            and said is not None
            and said.get("action") == "move"
            and said.get("subject") == side
            and sender in (said.get("senders") or [])
            and not _undone(view, signal.data.get("changeset"))
        ):
            steps.add(signal.data.get("changeset") or signal.id)  # one step moves several items: it is one move
    return len(steps)


def propose_rule(store: Any, cfg: Any, side: str, name: str, sender: str, now: datetime) -> str | None:
    """Propose the standing rule that says where a sender's mail goes, stating its reach. It is a proposal like any
    learning: it changes nothing until the person keeps it, and a rule that says the same is not made twice."""
    from engine.proposals import duplicate_of
    from engine.records import Scope
    from engine.storage import WriteContext

    text = sides.word(cfg, "filing.rule_text").format(sender=sender, side=name)
    data = {
        "name": f"filing-{sender}-{side}".lower(),
        "text": text,
        "applies_to": Scope().model_dump(mode="json", by_alias=True),
        "origin": "assistant",
        "trust": "trusted",
        "status": "proposed",
        "source": sides.word(cfg, "filing.rule_source"),
        "learned_at": now.isoformat(),
        "constrains": [],
    }
    with store.transaction() as tx:
        if duplicate_of(tx, "rule", data, cfg=cfg) is not None:
            return None
        if any(r.data["name"] == data["name"] for r in tx.list("rule", include_deleted=True)):
            return None
        return tx.create("rule", data, WriteContext(actor="engine", trust="trusted", op="filing.propose")).id
