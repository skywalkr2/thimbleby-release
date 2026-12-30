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

An item the assistant filed by its own judgment (no rule named a word or sender: it has no `filed_by`) can be said to be
on the wrong side (`wrong_side`): it moves, with the other open items from the same message or thread when the person
asks, in one changeset with Undo, and one describing lesson ("mail from this sender belongs on that side") is recorded
as active at once, so the next message from that sender is read with it. `siblings` is the shared lookup of the other
items from an item's message or thread.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from engine import sides
from engine.mail_addresses import name_and_address
from engine.mail_threads import is_answer, normalize_subject
from engine.storage import WriteContext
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
    """What a move did: its changeset (for Undo), how many items moved, the rule it added, if any, and how many of
    the items asked about were kept where they are in the same step."""

    changeset: str
    count: int
    rule: str | None = None
    kept: int = 0


@dataclass(frozen=True)
class Wronged:
    """What "Wrong side?" did: its changeset (for Undo), how many items moved, and the lesson it wrote (none when the
    sender isn't known)."""

    changeset: str
    count: int
    lesson: str | None = None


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


def _sender_header(view: Any, data: dict[str, Any]) -> str:
    """The From header of the mail an item came from, when it came from a watched mail item (else empty)."""
    watched = _watched(view, data)
    if not watched.get("source") or not watched.get("key"):
        return ""
    for snap in view.find("snapshot", {"source": watched["source"], "key": watched["key"]}):
        sender = (snap.data.get("message") or {}).get("sender") or ""
        if name_and_address(sender)[1].strip():
            return sender
    return ""


def sender_of(view: Any, data: dict[str, Any]) -> str | None:
    """The address of the message an item came from (lower case), when it came from a watched mail item."""
    return name_and_address(_sender_header(view, data))[1].strip().lower() or None


def by_person(view: Any, cfg: Any, data: dict[str, Any]) -> bool:
    """Whether the mail an item came from is the person's own: marked as sent by them, or from an address of theirs. A
    note they mailed to themselves and their sent mail say what they have in hand, never who they hear from."""
    from engine.reply_lines import sent_by_me

    return bool(_watched(view, data).get("by_you")) or sent_by_me(view, cfg, _sender_header(view, data))


def sender_name_of(view: Any, data: dict[str, Any]) -> str | None:
    """How a lesson names the sender of the mail an item came from: the name the message gave, else the start of the
    address before the @. Never the address itself (a lesson that names a destination grants power, design 6.22)."""
    name, address = name_and_address(_sender_header(view, data))
    return " ".join(name.split()).strip("\"'") or address.partition("@")[0].strip() or None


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


def kept_ids(view: Any, personal: str | None = None) -> set[str]:
    """The ids of the items the person decided about (kept where they are, or moved to Personal): nothing asks again."""
    return _kept(view, personal)


def _beside(view: Any, cfg: Any, where: list[str], reason: dict[str, Any], others: list[str]) -> str | None:
    """The side an item the rules filed on a guess sits on, when it is beside the person's side and is still where
    the rules put it; none for anything else (under Personal, filed by the assistant or the person, or moved since)."""
    if not reason.get("unsure") or len(where) != 1 or where[0] != reason.get("project"):
        return None
    side = sides.side_of_project(view, cfg, where[0])
    return side if side in others else None


def _put_by_person(view: Any, record: Any, personal: str) -> bool:
    """Whether the person put an item under Personal themselves, on whichever screen: they have decided, so it is no
    guess. An Undo that brings it back there decides nothing; what put it there before does."""
    if record.version == 1:
        return False
    name = KINDS[record.kind][1]
    there = [personal] if name == "projects" else personal
    steps = view.ledger(kind=record.kind, record_id=record.id, fields=(name,))
    last = next((s for s in reversed(steps) if s["op"] != "undo" and s["after"] == there), None)
    return last is not None and last["actor"] == PERSON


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
                or (where == [personal] and _put_by_person(view, record, personal))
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
    isn't asked again today. Moving the same sender's items a second time also adds the rule that says where that
    sender's mail goes, in use at once and part of the same step.
    `keep_items` are the others the question held, which stay where they are in the same step: each is noted as kept,
    and Undo of the move takes that note back too, so one Undo covers the whole step, the rule too."""
    from engine.applier import apply_as_person
    from engine.dispatcher import signal

    now = now or datetime.now(UTC)
    view = store.read()
    kept_items = keep_items or []
    _check_kept(view, cfg, side, kept_items)
    ops = move_ops(view, cfg, side, items)
    name = sides.side_names(view, cfg).get(side, "")
    senders_moved = sorted({s for kind, rid, _ in items if (s := sender_of(view, view.get(kind, rid).data))})
    taught = next(
        (r for s in senders_moved if moves_of(view, side, s) and (r := _taught(store, view, cfg, side, s))), []
    )
    changeset = apply_as_person(
        store,
        cfg,
        [*ops, *taught],
        sides.word(cfg, "filing.move_summary").format(side=name),
        note=sides.word(cfg, "filing.rule_source") if taught else "",
        edit_signals="one",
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
    applied = view.get("changeset", changeset).data["ops"]
    made = [r["id"] for o in applied if o["op"]["op"] == "rule.add" for r in o["records"] if r["kind"] == "rule"]
    return Moved(changeset, len(items), made[0] if made else None, len(kept_items))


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


def moved_off(view: Any, cfg: Any, source: Any, side: str) -> bool:
    """Whether the person said that something from this message's conversation, or from its sender when that is somebody
    else, belongs on a side other than this one: the last thing they said about it stands."""
    from engine.reply_lines import sent_by_me

    message = {}
    watched = source.data.get("watched") or {}
    for snap in view.find("snapshot", {"source": watched.get("source"), "key": watched.get("key")}):
        message = snap.data.get("message") or {}
    talk = {str(m) for m in (message.get("message_id"), *(message.get("references") or [])) if m}
    entry = str(message.get("sender") or "")
    address = "" if sent_by_me(view, cfg, entry) else name_and_address(entry)[1].strip().lower()
    last: str | None = None
    for signal in view.list("signal"):
        said = _noted(signal)
        if said is None or said.get("action") not in ("about", "wrong_side"):
            continue
        same = bool(talk & set(said.get("messages") or [])) or (address and address in (said.get("senders") or []))
        if same and not _undone(view, signal.data.get("changeset")):
            last = said.get("subject")
    return last is not None and last != side


def talk_of(view: Any, cfg: Any, data: dict[str, Any]) -> dict[str, list[str]]:
    """What a correction of where an item is filed is about, for its note: the address of the message's sender, when
    that is somebody else, and the ids of the message and of those it answers."""
    watched = _watched(view, data)
    found: dict[str, list[str]] = {"senders": [], "messages": []}
    if not watched.get("source") or not watched.get("key"):
        return found
    if not by_person(view, cfg, data) and (address := sender_of(view, data)):
        found["senders"] = [address]
    for snap in view.find("snapshot", {"source": watched["source"], "key": watched["key"]}):
        message = snap.data.get("message") or {}
        ids = (message.get("message_id"), *(message.get("references") or []))
        found["messages"] = list(dict.fromkeys(str(m) for m in ids if m))
    return found


def _taught(store: Any, view: Any, cfg: Any, side: str, sender: str) -> list[dict[str, Any]]:
    """The steps that add the rule the person's second move of a sender's mail states; none when a rule already says it
    or the person took that rule out."""
    from engine import sender_rules
    from engine.names import People

    return sender_rules.steps(
        view,
        cfg,
        sender,
        side,
        said="filing.rule_source",
        answered=False,
        person=People(store, cfg).pm,
        now=store.clock(),
    )


# ---- "Wrong side?" on what the assistant filed by its own judgment ---------------------------------------------------


#: How far apart, in days, an answer whose ids say nothing and the message it answers may be and still be taken for one
#: thread by their sender and subject.
ANSWER_DAYS = 3
#: The most messages of one thread that are followed; one longer than this is no conversation between people.
_THREAD_MOST = 500


def _message(snapshot: Any) -> dict[str, Any]:
    return snapshot.data.get("message") or {}


def _received(snapshot: Any) -> datetime | None:
    """When a message says it was received; None when it says nothing that reads as a time."""
    try:
        return _at(_message(snapshot).get("received"))
    except ValueError:
        return None


def _ids(snapshot: Any) -> set[str]:
    """The Message-IDs a message gives: its own and those it says it follows."""
    message = _message(snapshot)
    return {i for i in (message.get("message_id"), *(message.get("references") or [])) if i}


def message_of(view: Any, data: dict[str, Any]) -> tuple[Any, ...] | None:
    """What identifies the message an item came from: the watched item (its source and key), else the saved input. None
    for an item that came from neither."""
    watched = _watched(view, data)
    if watched.get("source") and watched.get("key"):
        return watched["source"], watched["key"]
    source = _source_of(data)
    return (source,) if source and source != "note" else None


def _threads(view: Any, begun: list[Any]) -> dict[str, Any]:
    """The kept messages of the threads these are in, by snapshot id, these among them: what one says it follows, and
    what says it follows one of them, followed until nothing new is found."""
    found = {s.id: s for s in begun}
    looked: set[str] = set()
    while (new := {i for s in found.values() for i in _ids(s)} - looked) and len(found) < _THREAD_MOST:
        looked |= new
        for snapshot in [*view.snapshots_after(new), *(s for i in sorted(new) for s in view.snapshots_of_message(i))]:
            found.setdefault(snapshot.id, snapshot)
    return found


def _answers(view: Any, snapshot: Any, thread: dict[str, Any]) -> list[Any]:
    """The messages with this one's sender and subject, a few days from it at most, that are one thread with it for want
    of ids: one of the two is an answer, and no answer among them follows a message that is kept."""
    message = _message(snapshot)
    sender = name_and_address(message.get("sender"))[1].strip().lower()
    subject = normalize_subject(snapshot.data.get("title") or "").casefold()
    when = _received(snapshot)
    if not sender or not subject or when is None:
        return []

    def unplaced(one: Any) -> bool:
        """Whether an answer's own ids lead to no message that is kept."""
        return not any(view.snapshots_of_message(i) for i in _message(one).get("references") or [])

    def answer(one: Any) -> bool:
        return is_answer(one.data.get("title") or "")

    first, last = ((when + timedelta(days=n)).date().isoformat() for n in (-ANSWER_DAYS - 1, ANSWER_DAYS + 1))
    found = []
    for other in view.snapshots_from(sender, first, last):
        came = _received(other)
        if (
            other.id in thread
            or came is None
            or abs(came - when) > timedelta(days=ANSWER_DAYS)
            or name_and_address(_message(other).get("sender"))[1].strip().lower() != sender
            or normalize_subject(other.data.get("title") or "").casefold() != subject
        ):
            continue
        answers = [one for one in (snapshot, other) if answer(one)]
        if answers and all(unplaced(one) for one in answers):
            found.append(other)
    return found


def _inputs_with(view: Any, data: dict[str, Any]) -> list[str]:
    """The saved inputs of the message or thread an item came from, its own among them; none for an item that came from
    no input."""
    source = _source_of(data)
    if not source or source == "note":
        return []
    watched = _watched(view, data)
    if not watched.get("source") or not watched.get("key"):
        return [source]
    pair = (watched["source"], watched["key"])
    own = view.snapshots_by_key([pair]).get(pair, [])
    thread = _threads(view, own)
    beside = [other for snapshot in own for other in _answers(view, snapshot, thread)]
    if beside:
        thread = _threads(view, [*thread.values(), *beside])
    pairs = {pair, *((s.data["source"], s.data["key"]) for s in thread.values())}
    return sorted({source, *view.sources_of_watched(pairs)})


def siblings(view: Any, cfg: Any, kind: str, record_id: str) -> list[tuple[str, str, int]]:
    """The other open items that came from the same message or thread as this one and sit on the same side, as
    (kind, id, version), oldest first: from the same saved input, the same watched message, or one its thread holds by
    the messages' own ids; an answer with no id to go by counts by its sender and subject for a few days. Each step
    is looked up from the item's own message, so what is read doesn't grow with what is kept. Items the person made
    themselves are never listed."""
    record = view.get(kind, record_id)
    if record is None or kind not in KINDS:
        return []
    own_side = sides.side_of_project(view, cfg, next(iter(_projects(kind, record.data)), None))
    others: dict[str, list[Any]] = {}
    for other in view.made_from(_inputs_with(view, record.data)):
        open_statuses = KINDS[other.kind][2]
        if (other.kind, other.id) == (kind, record_id):
            continue
        if open_statuses and other.data.get("status") not in open_statuses:
            continue
        if sides.side_of_project(view, cfg, next(iter(_projects(other.kind, other.data)), None)) == own_side:
            others.setdefault(other.kind, []).append(other)
    found = []
    for other_kind, same in others.items():
        made = view.first_entries(other_kind, [o.id for o in same])
        for other in same:
            first = made.get(other.id)
            if first is not None and first["actor"] != PERSON:
                found.append((str(first["at"]), other_kind, other.id, other.version))
    return [(k, i, version) for _, k, i, version in sorted(found, key=lambda f: (f[0], f[2]))]


def lesson_text(cfg: Any, who: str, side: str) -> str:
    """The lesson's words: who the mail is from and the side it belongs on."""
    return sides.word(cfg, "filing.wrong_lesson").format(sender=who, side=side)


def wrong_side(
    store: Any,
    cfg: Any,
    side: str,
    kind: str,
    record_id: str,
    read_version: int | None = None,
    *,
    with_message: bool = False,
    now: datetime | None = None,
    project: str | None = None,
) -> Wronged:
    """Say an item the assistant filed by its own judgment is on the wrong side: it moves to the side's top project
    (with the other items of its message or thread, when `with_message`) as the person's own change in one changeset
    with Undo. One `edited` signal records the correction and names the one describing lesson written with it, which is
    active at once (it only describes), so no second lesson is asked of a run. The lesson names the sender by the name
    the message gave (never the address, which would make it grant power); with no sender known, only the move is
    made. With a `project` of that side, a suggestion was taken (`FiledBy.suggested`): the item moves to that
    project, and the note says so. An item filed with the project its message is about teaches about its sender or
    conversation by the note alone. Refused, in words, for an item that is gone or a side that isn't one."""
    from engine import knowledge
    from engine.applier import apply_as_person
    from engine.dispatcher import signal
    from engine.names import People
    from engine.ops import LessonAddOp
    from engine.records import Scope

    when = now or datetime.now(UTC)
    view = store.read()
    if side not in sides.side_ids(view, cfg):
        raise ValueError("that isn't one of your sides")
    record = view.get(kind, record_id) if kind in KINDS else None
    if record is None:
        raise ValueError(f"there is no {kind} {record_id}")
    if project is not None and sides.side_of_project(view, cfg, project) != side:
        raise ValueError("that project isn't on that side")
    target = project or side
    talk = talk_of(view, cfg, record.data)
    by_message = (record.data.get("filed_by") or {}).get("by") == "message"
    chosen = [(kind, record_id, read_version or record.version)]
    if with_message:
        chosen += siblings(view, cfg, kind, record_id)
    ops = []
    for item_kind, item_id, seen in chosen:
        found = view.get(item_kind, item_id)
        if _projects(item_kind, found.data) == [target]:
            continue
        field_name = KINDS[item_kind][1]
        fields: dict[str, Any] = {field_name: [target] if field_name == "projects" else target}
        if found.data.get("filed_by"):
            fields["filed_by"] = None
        ops.append(
            {
                "op": "record.edit",
                "record": {"kind": item_kind, "id": item_id},
                "fields": fields,
                "read_version": seen,
            }
        )
    if not ops:
        raise ValueError(f"{kind} {record_id} is under that side already")
    name = sides.side_names(view, cfg).get(side, "")
    top = view.get("project", target)
    shown = name if project is None or top is None else str(top.data.get("name") or "")
    sender = sender_name_of(view, record.data) if project is None and not by_message else None
    changeset = apply_as_person(
        store, cfg, ops, sides.word(cfg, "filing.move_summary").format(side=shown), edit_signals="none"
    )
    lesson = None
    if sender and cfg.dispatch.knowledge.learn:  # the sender's name is their own words: one that grants power is unused
        standing = knowledge.Standing(
            person=False,
            pm=People(store, cfg).pm,
            origin="assistant",
            trust="trusted",
            source=None,
            request=None,
            now=store.clock(),
            hold_days=cfg.dispatch.knowledge.discards_hold_days,
            alike=1.0,  # two senders' lessons differ by the sender alone, so only the same words are the same
            corrected=True,  # the person's own correction: what it only describes is active at once
            cfg=cfg,
        )
        op = LessonAddOp(text=lesson_text(cfg, sender, name), applies_to=Scope())
        with store.transaction() as tx:
            if knowledge.held_step(tx, op, standing) is None:
                lesson = knowledge.apply(tx, op, _WRONG_SIDE, standing)[0]["id"]
    refs = [item_id for _, item_id, _ in chosen]
    if side == sides.personal_project(view, cfg):
        # The person has decided where these belong: the grouped question never asks about them again.
        for item_id in refs:
            signal(
                store,
                "suggestion_chosen",
                [item_id],
                note=_note("move", side, senders=[], count=1, step=changeset),
                now=when,
                changeset=changeset,
            )
    signal(
        store,
        "edited",
        refs,
        note=_note("about" if project else "wrong_side", side, count=len(ops), **talk),
        now=when,
        changeset=changeset,
        learned=[lesson] if lesson else None,
    )
    return Wronged(changeset, len(ops), lesson)


_WRONG_SIDE = WriteContext(actor="engine", trust="trusted", op="filing.wrong_side")
