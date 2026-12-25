"""Closes the person didn't see (design 6.32, "No close goes unseen").

Every way something is closed, dropped, set aside or answered without the person making or seeing the close is one
`Close`, read from the records that already say so:

- a watched change a triage rule closed before the assistant read it (`request.auto_closed`);
- mail a rule or the assistant's sorting set aside as not work (`snapshot.set_aside`);
- an action or question the assistant closed, dropped or answered as data, in a changeset (`action.close`,
  `action.drop`, `question.drop`, `question.done`).

A close is not silent when the person made it themselves (a note, a screen, a person action), or saw and approved it:
confirmed the set-aside mail, marked a rule's close as seen, dismissed the changeset or released the op
from held. A close that was undone, or that the person took a closer look at, is no longer a close. `silent` lists the
closes nobody has seen, newest first, and `measure` counts them with their denominators for the quality figures.
Nothing here writes except `mark_seen`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from engine import reversal
from engine.reply_lines import ANSWERED_RULE
from engine.set_aside import BY_PERSON
from engine.storage import StoreError, WriteContext

CloseKind = Literal["rule", "set_aside", "assistant"]
How = Literal["closed", "set_aside", "dropped", "answered"]

#: The ops that close something, with the kind of record each closes and how.
CLOSING_OPS: dict[str, tuple[str, How]] = {
    "action.close": ("action", "closed"),
    "action.drop": ("action", "dropped"),
    "question.drop": ("question", "dropped"),
    "question.done": ("question", "answered"),
}
_SEEN = WriteContext(actor="pm", trust="trusted", op="closes.seen")
_LOOK = WriteContext(actor="pm", trust="trusted", op="triage.closer_look")
_SEEN_UNDO = WriteContext(actor="pm", trust="trusted", op="triage.closer_look_undo")


#: The op that puts a reopened to-do back to done, and with a change's Undo the ones whose "done" is an earlier close.
REOPEN_UNDO = "done.reopen.undo"
_PUT_BACK = ("undo", REOPEN_UNDO)


def closing(row: dict[str, Any]) -> bool:
    """Whether a ledger entry on a to-do closed it. An Undo that put the status back to done is no close of its own:
    the one before it stands, with who made it, when and on which words."""
    return row["field"] == "status" and row["after"] == "done" and row["op"] not in _PUT_BACK


class NotAClose(StoreError):
    """The reference names nothing that is a close."""


class ReviewElsewhere(StoreError):
    """The close is reviewed on another screen (set-aside mail is confirmed in its folder)."""


@dataclass(frozen=True)
class Close:
    """One close: what was closed, when, by which rule or run, and why. `ref` names it for `mark_seen`."""

    ref: str
    kind: CloseKind
    how: How
    title: str
    when: str
    why: str
    record: tuple[str, str] | None = None
    rule: str | None = None
    run: str | None = None
    request: str | None = None
    changeset: str | None = None
    snapshot: str | None = None
    #: The input the close rests on (a mail, a file), and its title, when one was read.
    source: str | None = None
    source_title: str | None = None
    by_person: bool = False
    approved: bool = False

    @property
    def silent(self) -> bool:
        """Nobody saw it: the person didn't make it and hasn't approved it."""
        return not self.by_person and not self.approved


@dataclass(frozen=True)
class KindCount:
    total: int
    silent: int


@dataclass(frozen=True)
class CloseMeasure:
    """Silent closes out of all closes in a period, with the counts behind the rate."""

    total: int
    silent: int
    by_person: int
    approved: int
    by_kind: dict[str, KindCount] = field(default_factory=dict)

    @property
    def rate(self) -> float | None:
        """Silent closes over all closes; None when nothing was closed, so an empty period has no rate."""
        return self.silent / self.total if self.total else None


def _moment(stamp: Any) -> datetime | None:
    if isinstance(stamp, datetime):
        return stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)
    try:
        moment = datetime.fromisoformat(str(stamp))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _text_of(view: Any, kind: str, record_id: str) -> str:
    found = view.get(kind, record_id)
    if found is None:
        return record_id
    return str(found.data.get("title") or found.data.get("text") or record_id)


def _rule_closes(view: Any) -> list[Close]:
    found = []
    for req in view.marked("request", "auto_closed"):
        mark = req.data.get("auto_closed")
        if not mark:
            continue
        source = view.get("source", req.data["source"]) if req.data.get("source") else None
        found.append(
            Close(
                ref=f"request:{req.id}",
                kind="rule",
                how="closed",
                title=str(source.data["title"]) if source is not None else req.id,
                when=str(req.data["created_at"]),
                why=str(mark.get("reason") or ""),
                record=("request", req.id),
                rule=mark.get("rule"),
                request=req.id,
                approved=bool(mark.get("reviewed_at")),
            )
        )
    return found


def _set_aside_closes(view: Any) -> list[Close]:
    found = []
    for snap in view.marked("snapshot", "set_aside"):
        mark = snap.data.get("set_aside")
        if not mark:
            continue
        data = snap.data
        received = (data.get("message") or {}).get("received")
        by_person = mark.get("by") == "person" or mark.get("rule") == BY_PERSON
        found.append(
            Close(
                ref=f"snapshot:{snap.id}",
                kind="set_aside",
                how="set_aside",
                title=str(data.get("title") or ""),
                when=str(data.get("seen_at") or received or ""),
                why=str(mark.get("reason") or ""),
                record=("snapshot", snap.id),
                rule=mark.get("rule"),
                snapshot=snap.id,
                by_person=by_person,
                # Deleted because its days were over is nobody's yes; deleted after the person confirmed it is.
                approved=bool(mark.get("confirmed_at")) or bool(data.get("deleted") and not mark.get("aged_out_at")),
            )
        )
    return found


def changesets_since(view: Any, since: datetime, leaving: frozenset[str] = frozenset()) -> list[Any]:
    """The live changes recorded on or after the day before `since` (so a time written with an offset is never missed;
    the caller checks the exact moment), found through the index on the day and read once for a read scope, without
    those in `leaving` (never parsed). Every caller of one scope gets the same list, so none may change it."""
    moment = since if since.tzinfo else since.replace(tzinfo=UTC)
    start = (moment.astimezone(UTC).date() - timedelta(days=1)).isoformat()

    def read() -> list[Any]:
        if view.shared_loaded("changeset"):
            # The scope already holds every change: the same days are picked out of them, in the same order. A stored
            # time sorts after the day it begins with, so comparing the whole text with the day picks the same changes.
            return [
                c
                for c in view.shared_list("changeset")
                if str(c.data.get("created_at") or "") >= start and c.id not in leaving
            ]
        return view.since("changeset", "created_at", start, leaving)

    return view.derived(("changesets since", start, leaving), read)


def persons_own(changeset: dict[str, Any], origin: str | None, source: Any) -> bool:
    """Whether a change is the person's own, though the assistant wrote it: one a to-do made, one asked for on screen
    or in the ask box (its request's `origin` is the person's), one their sent reply settled (the answered rule), and
    one the assistant made from reading their own sent mail (`source`, the input the request read)."""
    sent_by_you = bool(source is not None and (source.data.get("watched") or {}).get("by_you"))
    return bool(changeset.get("action")) or origin == "pm" or changeset.get("by_rule") == ANSWERED_RULE or sent_by_you


def change_is_persons(view: Any, changeset_id: str | None) -> bool:
    """`persons_own` for one change, read by its id; False for no change or one that is gone."""
    cs = view.get("changeset", changeset_id) if changeset_id else None
    if cs is None:
        return False
    request = view.get("request", cs.data["request"]) if cs.data.get("request") else None
    origin = request.data.get("origin") if request is not None else None
    source = view.get("source", request.data["source"]) if request is not None and request.data.get("source") else None
    return persons_own(cs.data, origin, source)


#: The status a closing op leaves its record in, by the kind of record and how it closed.
_LEFT_AS = {
    ("action", "closed"): "done",
    ("action", "dropped"): "dropped",
    ("question", "dropped"): "dropped",
    ("question", "answered"): "answered",
}


def _in_force(view: Any, closed: list[tuple[str, str, How, str]]) -> set[tuple[str, str]]:
    """Which of these closes (kind, id, how, the change that made it) still stand, as (change, id): the record is as the
    close left it, and nothing closed it again since. One the person reopened, whatever they did with it next, is
    no longer a close; one whose reopening was undone is again."""
    standing = [
        (kind, rid, how, cs)
        for kind, rid, how, cs in closed
        if (found := view.get(kind, rid)) is not None and found.data.get("status") == _LEFT_AS[(kind, how)]
    ]
    found: set[tuple[str, str]] = set()
    for kind in ("action", "question"):
        rows = view.entries_on(kind, "status", {rid for k, rid, _, _ in standing if k == kind})
        for k, rid, how, cs in standing:
            made = [r for r in rows.get(rid, ()) if r["after"] == _LEFT_AS[(k, how)] and r["op"] not in _PUT_BACK]
            if k == kind and made and made[-1]["changeset"] == cs:
                found.add((cs, rid))
    return found


def _assistant_closes(view: Any, since: datetime | None = None, leaving: frozenset[str] = frozenset()) -> list[Close]:
    found = []
    changesets = view.shared_list("changeset") if since is None else changesets_since(view, since, leaving)
    # Only a request's origin is read, and only for a change no to-do made: the database gives it, no request is parsed.
    asked = [c.data["request"] for c in changesets if c.data.get("request") and not c.data.get("action")]
    origins = view.values_of("request", "origin", asked)
    # The input each request read, for the mail it rests on and for whether that mail is the person's own sent mail.
    read_from = view.values_of("request", "source", asked)
    sources = view.get_many("source", set(read_from.values()))
    named: dict[str, list[tuple[str, str, How, str]]] = {"action": [], "question": []}
    for cs in changesets:
        for outcome in cs.data["ops"]:
            closing = CLOSING_OPS.get((outcome.get("op") or {}).get("op", ""))
            if closing is not None and outcome.get("status") == "applied":
                named[closing[0]].append((closing[0], outcome["op"]["id"], closing[1], cs.id))
    for kind, those in named.items():
        view.get_many(kind, {rid for _, rid, _, _ in those})
    standing = _in_force(view, [*named["action"], *named["question"]])
    for cs in changesets:
        data = cs.data
        source = sources.get(read_from.get(data.get("request") or "") or "")
        by_person = persons_own(data, origins.get(data.get("request") or ""), source)
        for outcome in data["ops"]:
            op = outcome.get("op") or {}
            closing = CLOSING_OPS.get(op.get("op", ""))
            if closing is None or outcome.get("status") != "applied":
                continue
            kind, how = closing
            if (cs.id, op["id"]) not in standing:
                continue  # taken back since: it is no close any more
            released = any(p.get("severity") == "hold" for p in outcome.get("problems") or [])
            found.append(
                Close(
                    ref=f"changeset:{cs.id}:{outcome['index']}",
                    kind="assistant",
                    how=how,
                    title=_text_of(view, kind, op["id"]),
                    when=str(data["created_at"]),
                    why=" ".join(str(op.get("reason") or (op.get("evidence") or {}).get("quote") or "").split()),
                    record=(kind, op["id"]),
                    run=data.get("run"),
                    request=data.get("request"),
                    changeset=cs.id,
                    source=source.id if source is not None else None,
                    source_title=str(source.data.get("title") or "") if source is not None else None,
                    by_person=by_person,
                    approved=(bool(data.get("reviewed")) and data.get("reviewed_by") != "app") or released,
                )
            )
    return found


def collect(
    view: Any, since: datetime | None = None, until: datetime | None = None, leaving: frozenset[str] = frozenset()
) -> list[Close]:
    """Every close in force, newest first, those the person made or saw included. With `since` and `until`, only the
    closes made in that period (one whose time can't be read is always kept). The changes in `leaving` (with `since`)
    are not read: the caller knows they close nothing."""
    found = [*_rule_closes(view), *_set_aside_closes(view), *_assistant_closes(view, since, leaving)]
    if since is not None or until is not None:
        kept = []
        for close in found:
            moment = _moment(close.when)
            if moment is not None and ((since and moment < since) or (until and moment > until)):
                continue
            kept.append(close)
        found = kept
    found.sort(key=lambda c: (_moment(c.when) or datetime.min.replace(tzinfo=UTC), c.ref), reverse=True)
    return found


def silent(view: Any, since: datetime | None = None, until: datetime | None = None) -> list[Close]:
    """The closes nobody has seen, newest first. Mail set aside is left out: it is listed in the Set aside folder, so
    each mail shows in one place (`measure` still counts it)."""
    return [c for c in collect(view, since, until) if c.silent and c.kind != "set_aside"]


def measure(view: Any, since: datetime | None = None, until: datetime | None = None) -> CloseMeasure:
    """Silent closes out of all closes made in the period, in all and for each kind of close."""
    every = collect(view, since, until)
    kinds: dict[str, KindCount] = {}
    for kind in ("rule", "set_aside", "assistant"):
        mine = [c for c in every if c.kind == kind]
        kinds[kind] = KindCount(total=len(mine), silent=sum(1 for c in mine if c.silent))
    return CloseMeasure(
        total=len(every),
        silent=sum(1 for c in every if c.silent),
        by_person=sum(1 for c in every if c.by_person),
        approved=sum(1 for c in every if c.approved and not c.by_person),
        by_kind=kinds,
    )


def mark_seen(store: Any, ref: str, now: datetime | None = None) -> None:
    """The person saw a close and it stands: a rule's close is marked, and an assistant's close is approved by looking
    over its changeset. Set-aside mail is reviewed in its folder, not here."""
    kind, _, rest = ref.partition(":")
    if kind == "request":
        with store.transaction() as tx:
            current = tx.get("request", rest)
            mark = current.data.get("auto_closed") if current is not None else None
            if not mark:
                raise NotAClose("That isn't something a rule closed.")
            stamp = (now or datetime.now(UTC)).isoformat()
            tx.update(
                "request",
                rest,
                {"auto_closed": {**mark, "reviewed_at": stamp}},
                _SEEN,
                read_version=current.version,
            )
    elif kind == "changeset":
        from engine.dispatcher import looks_good

        changeset_id = rest.partition(":")[0]
        view = store.read()
        stored = view.get("changeset", changeset_id)
        if stored is None or not any(c.changeset == changeset_id for c in _assistant_closes(view)):
            raise NotAClose("That isn't a close the assistant made.")
        looks_good(store, changeset_id)
    elif kind == "snapshot":
        raise ReviewElsewhere("Mail that was set aside is reviewed in the Set aside folder.")
    else:
        raise NotAClose("That isn't a close.")


def take_closer_look(
    store: Any, cfg: Any, request_id: str, read_version: int, note: str | None = None, now: datetime | None = None
) -> None:
    """Hand in a change a rule closed after all, and the correction it records, in one step: the request is queued and
    its mail shows in Today's list of what came in again. The note names the rule (unless the caller says what the
    person did in `note`), so the learning run knows which one the person doubted; the packet marks it as the app's own
    words, never a source to quote. Raises `NotAClose` when no rule closed it."""
    from engine.dispatcher import signal_in

    with store.transaction() as tx:
        start = tx.ledger_position()
        current = tx.get("request", request_id)
        if current is None or not current.data.get("auto_closed"):
            raise NotAClose("That isn't something a rule closed.")
        rule = current.data["auto_closed"]["rule"]
        tx.update(
            "request",
            request_id,
            {"state": "queued", "waiting": "With the assistant, starting now", "auto_closed": None},
            _LOOK,
            read_version=read_version,
        )
        source = tx.get("source", current.data["source"]) if current.data.get("source") else None
        watched = (source.data.get("watched") if source else None) or {}
        for snap in tx.find("snapshot", {"source": watched.get("source", ""), "key": watched.get("key", "")}):
            if snap.data.get("closed_by"):
                tx.update("snapshot", snap.id, {"closed_by": None}, _LOOK, read_version=snap.version)
        said = note or f'The person asked for a closer look at what the rule "{rule}" closed.'
        signal_in(tx, cfg, "pulled_back", [request_id], said, now, from_entry=start)


def take_back_closer_look(store: Any, request_id: str) -> None:
    """Undo Take a closer look on a change a rule closed, while the assistant hasn't started on it: the request is
    closed by the same rule with the same reason again, the item is left out of Today's list again and the correction
    is taken back. Raises `NotAClose` when nothing was handed in this way and `StoreError` once the assistant has
    started."""
    with store.transaction() as tx:
        request = tx.get("request", request_id)
        found = reversal.signal_of(tx, ("pulled_back",), "request", request_id) if request is not None else None
        if found is None or request.data.get("auto_closed"):
            raise NotAClose("That isn't a change that was brought back.")
        started = "The assistant has started reading it, so it can't be put back."
        after = reversal.take_back_in(store, tx, found, _SEEN_UNDO, started)
    after()
