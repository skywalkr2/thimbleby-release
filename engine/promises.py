"""Promises on Today and on screen (design 6.33): which open actions are late with nothing heard, and the one view of a
promise every screen shows (its words, who owes it to whom, its date and where that came from, how it is known, what was
heard since), with the one correction that changes it. Promises are actions; nothing here is a new kind of record.
Reads, except `correct`, which applies the person's own edit."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from engine import action_reads, person_facts
from engine.firm_due import firm_due
from engine.origin import origins
from engine.scope import stance_of

#: The ops that end a promise or move its date, and those that end a question; one held for the person's Keep stands
#: for its action or question.
ENDING_NAMES = ("action.close", "action.drop", "action.move", "action.part", "question.done", "question.drop")


def is_promise(data: dict[str, Any]) -> bool:
    """Whether an action was read as a promise: it says who it was promised to, or how it is known."""
    return bool(data.get("promised_to")) or data.get("basis") is not None


def promised(data: Mapping[str, Any]) -> bool:
    """Whether somebody said they would do it, outright or between the lines (`basis`). A to-do somebody only asked for
    names whom it is for (`promised_to`) and is no promise, so nothing on screen calls it one."""
    return data.get("basis") is not None


@dataclass(frozen=True)
class Late:
    """An open action that needs a line: its `action`, the `due` day (none when undated), its `text`, `owner`, the
    person to chase (none when it is the person's own), `stance` (who that person is to the person, design 6.34: none
    for the person's own and for a reply owed, which a stance never gates), `quiet` days: past its date (negative
    while the date is still ahead), or, for an undated one, since it was made or last heard of, and `replies`: how many
    replies that didn't answer it has had since its line began, shown with the line (design 6.33)."""

    action: str
    due: date | None
    text: str
    owner: str | None
    project: str | None
    quiet: int
    since: date
    stance: str | None = None
    replies: int = 0


def held_endings(changesets: dict[str, dict[str, Any]], live: set[str]) -> set[str]:
    """The actions and questions an ending waits on for the person's Keep, from the changesets in `live` (those
    whose request is still open)."""
    found: set[str] = set()
    for changeset_id, cs in changesets.items():
        if changeset_id not in live:
            continue
        for outcome in cs.get("ops", []):
            op = outcome.get("op") or {}
            if outcome.get("status") == "held" and op.get("op") in ENDING_NAMES and op.get("id"):
                found.add(str(op["id"]))
    return found


#: The statuses of a change that can still hold an op for the person's Keep: it waits, some of it was taken back, or
#: it was set aside with ops unanswered. A change that was applied whole, or undone whole, holds none.
_CAN_HOLD = ("held", "partly_undone", "rejected")


def pending_endings(reader: Any) -> set[str]:
    """The actions and questions an ending waits on for the person's Keep, from the requests still
    open. Only the changes that can hold an op are read (found by their status, a
    read in the database that parses none), and only the requests that made them."""
    if reader.shared_loaded("changeset"):
        changesets = {c.id: c.data for c in reader.shared_list("changeset") if c.data["status"] in _CAN_HOLD}
    else:
        waiting = reader.ids_valued("changeset", "status", _CAN_HOLD)  # by the index on the status: no change is read
        changesets = {c.id: c.data for c in reader.get_many("changeset", waiting).values()}
    live = {
        str(r.data["changeset"])
        for r in reader.requests_of_changesets(changesets)
        if r.data.get("changeset") in changesets and not r.data.get("dismissed")
    }
    return held_endings(changesets, live)


def touched_families(store: Any, after: int, kinds: list[str]) -> list[str]:
    """The screen families the writes after ledger position `after` touch beyond what their kinds name: Follow-ups and
    the people views, when a change that would end an action was written (it waits for the person, or stopped waiting),
    or the request behind one was (set aside, brought back). Any other change leaves what is waited on as it was."""
    if "changeset" not in kinds and "request" not in kinds:
        return []
    view = store.read()
    changes = set(view.changed_ids(after, "changeset"))
    for request in view.get_many("request", view.changed_ids(after, "request")).values():
        if request.data.get("changeset"):
            changes.add(str(request.data["changeset"]))
    for changeset in view.get_many("changeset", sorted(changes)).values():
        if any((outcome.get("op") or {}).get("op") in ENDING_NAMES for outcome in changeset.data.get("ops", [])):
            return ["followups", "people"]
    return []


def late(
    reader: Any, cfg: Any, pm: str | None, today: date, pending: set[str], made: Callable[[str], date | None]
) -> list[Late]:
    """The open actions that need a line, never one on hold, put off, or with an ending waiting for the person.
    - The person's own, once read as promises (a plain to-do stays on the overdue line): past their date with no news
      since that day.
    - Owed by someone else, which the person waits on: when `engine.owed` says it is due a follow-up, the one rule the
      Follow-ups rows, the message and Top priorities read too.
    Each waiting-on carries the owner's stance (the screens word it by that, and Today leaves out a watched one).
    `made` gives the day an action was made. Oldest first."""
    found: list[Late] = []
    if pm is None:
        return found
    from engine.owed import Owing

    owing = Owing(reader, cfg, pm, today, made=made, pending=pending)
    rule = cfg.steward

    def stance(owner: str, data: dict[str, Any]) -> str | None:
        return None if data.get("reply_owed") else stance_of(reader, rule, owner, person_facts.side_of(reader, data))

    for record in action_reads.open_only(reader):
        d = record.data
        owners = [o["person"] for o in d.get("owners") or [] if o.get("person")]
        if d.get("status") != "open" or not owners:
            continue
        due = firm_due(d)
        text, project = str(d["text"]), d.get("project")
        if pm in owners:
            if due is None or due >= today or not is_promise(d) or record.id in pending or record.id in owing.put_off:
                continue
            if any(date.fromisoformat(str(n["on"])) >= due for n in d.get("news") or []) or owing.hold(d):
                continue
            found.append(Late(record.id, due, text, None, project, (today - due).days, due))
            continue
        # Whether it is due a follow-up is the one state every list reads (`engine.owed`).
        owed = owing.action(record, owners[0])
        if not owed.chase_due:
            continue
        since = due or owed.day or today
        found.append(
            Late(
                record.id,
                due,
                text,
                owners[0],
                project,
                (today - since).days,
                since,
                stance(owners[0], d),
                owed.replies,
            )
        )
    return sorted(found, key=lambda x: (x.since, x.action))


def waiting_on(store: Any, cfg: Any, today: date) -> list[Late]:
    """The open actions that need a line, read from the store: with the endings that wait for the person's Keep taken
    from the requests still open (one in a list the person has not opened yet waits all the same, so nobody is chased
    for it) and the day each action was made from the ledger."""
    from engine.names import People
    from engine.today import zone

    reader = store.read()

    def made(action_id: str) -> date | None:
        entries = reader.ledger(kind="action", record_id=action_id)
        stamp = str(entries[0]["at"]) if entries else ""
        if not stamp:
            return None
        at = datetime.fromisoformat(stamp)
        return (at if at.tzinfo else at.replace(tzinfo=UTC)).astimezone(zone(cfg)).date()

    return late(reader, cfg, People(store, cfg).pm, today, pending_endings(reader), made)


def is_follow_up(item: Late) -> bool:
    """Whether a waiting-on is chased with the person's one follow-up message to whoever owes it (design 6.33, 6.34): it
    is owed by someone else who is neither reported to nor only watched. The rest keep a line of their own."""
    return item.owner is not None and item.stance not in ("report_to", "watch")


def view(store: Any, cfg: Any, action_id: str) -> dict[str, Any] | None:
    """One promise as its screens show it, or None when there is no such action: the exact words and where they came
    from, who owes it (in the owner format) and to whom, the date with the words it was read from, whether it was said
    or worked out, and what was heard since, newest first, a delivered part credited to the owners."""
    from engine.names import People

    reader = store.read()
    record = reader.get("action", action_id)
    if record is None:
        return None
    d = record.data
    people = People(store, cfg)
    owners = d.get("owners") or []
    names = [people.owner(o, d) for o in owners]
    news = [
        {
            "place": place,
            "on": n["on"],
            "text": n["text"],
            "quote": n.get("quote"),
            "delivered": bool(n.get("delivered")),
            "credited": names if n.get("delivered") else [],
        }
        for place, n in sorted(enumerate(d.get("news") or []), key=lambda heard: str(heard[1]["on"]), reverse=True)
    ]
    return {
        "action": record.id,
        "version": record.version,
        "text": d["text"],
        "status": d["status"],
        "quote": (d.get("evidence") or {}).get("quote"),
        "owners": [{"id": o["person"], "name": n} for o, n in zip(owners, names, strict=True)],
        "mine": people.pm is not None and any(o["person"] == people.pm for o in owners),
        "promised_to": [{"id": p, "name": people.name(p)} for p in d.get("promised_to") or []],
        "promised": promised(d),
        "due": d.get("due"),
        "due_words": d.get("due_words"),
        "due_check": bool(d.get("due_check")),
        "basis": d.get("basis"),
        "said_by": people.name(d["said_by"]) if d.get("said_by") else None,
        "origin": origins(reader, "action", [action_id]).get(action_id),
        "news": news,
    }


def not_about(store: Any, cfg: Any, action_id: str, place: int, read_version: int, now: datetime | None = None) -> str:
    """Take one piece of news off a to-do because it is about something else: the person's own change, with Undo, and a
    correction the assistant learns from. The message it came from stays where it came in. A part that was delivered
    changed the to-do's words as well, so that is taken back with Undo where it was done. Returns the change's id."""
    from engine.applier import apply_as_person
    from engine.dispatcher import signal
    from engine.route_words import said
    from engine.sides import word

    record = store.read().get("action", action_id)
    heard = list(record.data.get("news") or []) if record is not None else []
    if not 0 <= place < len(heard) or heard[place].get("delivered"):
        raise ValueError(said("routes.nothing_to_change"))
    gone = heard[place]
    op = {
        "op": "record.edit",
        "record": {"kind": "action", "id": action_id},
        "fields": {"news": [n for at, n in enumerate(heard) if at != place]},
        "read_version": read_version,
    }
    change = apply_as_person(store, cfg, [op], word(cfg, "promises.news_off"), edit_signals="none")
    note = f"news on this to-do that is not about it, taken off by the person: {gone['text']!r}"
    refs = [action_id, *([gone["source"]] if gone.get("source") else [])]
    signal(store, "edited", refs, note=note, now=now or datetime.now(UTC), changeset=change)
    return change


def _owners_after(owners: list[dict[str, Any]], part: str | None, owner: str) -> list[dict[str, Any]]:
    """The owners once `owner` has taken over `part`'s place: same team, the others kept, nobody listed twice."""
    after: list[dict[str, Any]] = []
    for o in owners:
        now = {**o, "person": owner} if o.get("person") == part else o
        if all(a.get("person") != now.get("person") for a in after):
            after.append(now)
    return after


def correction(
    current: dict[str, Any],
    *,
    owner: str | None = None,
    part: str | None = None,
    promised_to: list[str] | None = None,
    basis: str | None = None,
    due: date | None = None,
) -> dict[str, Any]:
    """The fields of one correction to a promise, for the person's own `record.edit`. A new date drops the words the old
    one was read from and the doubt about them, since the person chose this one. A new owner takes over `part`'s place
    (and the team they act for) when several people owe it, and the others stay. Only what differs is returned."""
    fields: dict[str, Any] = {}
    if owner is not None:
        before = current.get("owners") or []
        after = _owners_after(before, part, owner) if len(before) > 1 else [{"person": owner}]
        if [o.get("person") for o in before] != [o["person"] for o in after]:
            fields["owners"] = after
    if promised_to is not None:
        fields["promised_to"] = list(promised_to)
    if basis is not None:
        fields["basis"] = basis
    if due is not None:
        fields |= {"due": due.isoformat(), "due_words": None, "due_check": False}
    return {k: v for k, v in fields.items() if k == "owners" or current.get(k) != v}
