"""The mail an offered area holds (design 6.32, "Personal life"; 6.5, mail set aside).

While an area of life the assistant offered waits for the person, mail about it from the senders of the items it would
take waits with it (a sender may write about several interests: `engine.offer_about` says which one a message is about,
and one about none stays in the folder): what the assistant's sorting (or a built-in rule) set aside leaves the Set
aside folder and is shown with the offer, whichever of the two came first. The person's answer settles it. Taking the
offer hands that mail in, filed under the area. "No" sets it aside for the reason the person gave; the messages the
offer's items came from stay where they are, as they were read and something in them was worth an item. An
offer that stops standing by itself gives its mail back to the folder as the sorting had it. "Not now" changes nothing.

`settle` reads where each offer stands and moves the mail to match, so it can run at any time and after an Undo: an
offer that stands again takes back the mail its "No" had set aside. What the person set aside by hand, or a rule of
their own did, is never touched. Mail the person sent is nobody's to hold back: it waits with no offer, and no "No"
sets it aside.
"""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime
from typing import Any

from engine import areas, offer_about, set_aside
from engine.mail_addresses import name_and_address
from engine.storage import StoreError, WriteContext

_W = WriteContext(actor="engine", trust="trusted", op="offer_mail.settle")
_PM = WriteContext(actor="pm", trust="trusted", op="offer_mail.declined")
#: The parts of a mark the app keeps so a message can go back to the folder just as the sorting had it.
_PARTS = ("section", "rule", "reason", "by")


def _word(cfg: Any, key: str, **said: str) -> str:
    from engine.sides import word

    return word(cfg, key).format(**said)


def _address(data: dict[str, Any]) -> str:
    return name_and_address(str((data.get("message") or {}).get("sender") or ""))[1].strip().lower()


def _own(view: Any, cfg: Any, snap: Any) -> bool:
    """Whether a message is the person's own: from an address of theirs, or read as sent by them."""
    from engine.reply_lines import sent_by_me

    if sent_by_me(view, cfg, str((snap.data.get("message") or {}).get("sender") or "")):
        return True
    sent = (view.get("source", r.data.get("source") or "") for r in set_aside.requests_of(view, snap))
    return any((s.data.get("watched") or {}).get("by_you") for s in sent if s is not None)


def messages_of(view: Any, items: list[tuple[str, str]]) -> list[Any]:
    """The mail items (snapshots) these items, each a (kind, id), came from, each once."""
    from engine.filing import _watched

    pairs = []
    for kind, record_id in items:
        record = view.get(kind, record_id)
        watched = _watched(view, record.data) if record is not None else {}
        if watched.get("source") and watched.get("key"):
            pairs.append((watched["source"], watched["key"]))
    found = view.snapshots_by_key(pairs)
    mail = {snap.id: snap for snaps in found.values() for snap in snaps if snap.data.get("message")}
    return [mail[k] for k in sorted(mail)]


class _Waiting:
    """Which of these offers a message waits with: one that holds an item from its sender and that it is about. The
    person themselves is no sender."""

    def __init__(self, view: Any, cfg: Any, offers: list[Any]) -> None:
        self._words: dict[str, offer_about.Words] = {}
        self._from: dict[str, set[str]] = {}
        subjects: dict[str, dict[str, str]] = {}
        for offer in offers:
            items = [(i["kind"], i["id"]) for i in offer.data["items"]]
            source = messages_of(view, items)
            texts = [areas.words_of_item(view, kind, record_id) for kind, record_id in items]
            texts += [str(snap.data.get("title") or "") for snap in source]
            self._words[offer.id] = offer_about.words_of(cfg, str(offer.data["name"]), texts)
            for snap in source:
                if (address := _address(snap.data)) and not _own(view, cfg, snap):
                    self._from.setdefault(address, set()).add(offer.id)
                    subjects.setdefault(address, {})[snap.id] = str(snap.data.get("title") or "")
        for mark in ("with_offer", "set_aside") if subjects else ():
            for snap in view.marked("snapshot", mark):
                if (address := _address(snap.data)) in subjects:
                    subjects[address][snap.id] = str(snap.data.get("title") or "")
        self._wording = {address: offer_about.own_wording(said.values()) for address, said in subjects.items()}

    def offer_for(self, data: dict[str, Any]) -> str | None:
        """The id of the offer this message (a snapshot's data) waits with, or None."""
        address = _address(data)
        from_them = self._from.get(address, set())
        if not from_them:
            return None
        sender = str((data.get("message") or {}).get("sender") or "")
        told = offer_about.about(str(data.get("title") or ""), self._words, sender, self._wording[address])
        return told if told in from_them else None


def held(view: Any, offer_id: str) -> list[Any]:
    """The mail items waiting with this offer, newest first."""
    mine = [s for s in view.marked("snapshot", "with_offer") if s.data["with_offer"].get("offer") == offer_id]
    mine = [s for s in mine if not s.data.get("deleted") and not s.data.get("gone")]
    return sorted(mine, key=lambda s: str((s.data.get("message") or {}).get("received") or ""), reverse=True)


def would_take(offer: areas.Offer, cfg: Any) -> list[offer_about.Told]:
    """The items an offer would file, one row for one thing."""
    return offer_about.told_once(cfg, ((text, ()) for *_, text in offer.items))


def waits_with(view: Any, cfg: Any, offer_id: str) -> list[offer_about.Told]:
    """The messages that wait with an offer, newest first, one row for the messages of one thing."""
    said = ((str(s.data.get("title") or ""), _conversation(s.data)) for s in held(view, offer_id))
    return offer_about.told_once(cfg, said)


def _conversation(data: dict[str, Any]) -> set[str]:
    """The ids that tell the conversation a message is in: its own and those it follows."""
    message = data.get("message") or {}
    return {str(i) for i in (message.get("message_id"), *(message.get("references") or [])) if i}


def _say(tx: Any, snap: Any, waiting: str, mark: dict[str, str] | None = None) -> None:
    """Say on the message's set-aside request where the message is now."""
    for req in set_aside.requests_of(tx, snap):
        if req.data.get("set_aside"):
            changes: dict[str, Any] = {"waiting": waiting}
            if mark is not None:
                changes["set_aside"] = {**req.data["set_aside"], **mark}
            tx.update("request", req.id, changes, _W, read_version=req.version)


def _take(tx: Any, snap: Any, offer: areas.Offer, was: dict[str, str], cfg: Any) -> None:
    """The message leaves the Set aside folder and waits with the offer."""
    tx.update(
        "snapshot",
        snap.id,
        {"set_aside": None, "closed_by": None, "with_offer": {**was, "offer": offer.id}},
        _W,
        read_version=snap.version,
    )
    _say(tx, snap, _word(cfg, "areas.mail_waits", name=offer.name))


def _was(mark: dict[str, str]) -> dict[str, str]:
    """The sorting's own mark, kept in a declined mark under `was_...` names (empty when the sorting made none)."""
    return {part: mark[f"was_{part}"] for part in _PARTS if mark.get(f"was_{part}")}


def _set_aside(tx: Any, snap: Any, mark: dict[str, str], w: WriteContext) -> None:
    tx.update("snapshot", snap.id, {"set_aside": mark, "with_offer": None}, w, read_version=snap.version)
    _say(tx, snap, f"Set aside: {mark['reason']}", {k: mark[k] for k in _PARTS if mark.get(k)})


def _declined(cfg: Any, offer_id: str, was: dict[str, str], now: datetime) -> dict[str, str]:
    """The mark a message gets when the person turned its offer down: theirs, with the reason they gave."""
    return {
        "section": was.get("section") or "sales",
        "rule": set_aside.BY_PERSON,
        "reason": _word(cfg, "areas.mail_declined"),
        "by": "person",
        "at": now.isoformat(),
        "offer": offer_id,
        **{f"was_{part}": was[part] for part in _PARTS if was.get(part)},
    }


def turned_down(store: Any, cfg: Any, offer_id: str, now: datetime | None = None) -> int:
    """The person said no to an offer: the mail that waited with it, which the sorting had set aside before, goes back
    to the Set aside folder with that reason. Returns how many went."""
    now = now or datetime.now(UTC)
    view = store.read()
    offer = view.get("area_offer", offer_id)
    if offer is None:
        return 0
    # Which of the offers that still wait each message is about, this one among them: mail about another interest, kept
    # with this one before, isn't what the person said no to (`settle` moves it on).
    others = [o for o in view.list("area_offer") if o.data["status"] == "offered" and o.id != offer_id]
    waits = _Waiting(view, cfg, [offer, *others])
    waiting = [s for s in held(view, offer_id) if waits.offer_for(s.data) == offer_id]
    moved = 0
    for snap in waiting:
        data = snap.data
        if data.get("deleted") or data.get("gone") or data.get("set_aside") or _own(view, cfg, snap):
            continue
        with contextlib.suppress(StoreError), store.transaction() as tx:  # changed meanwhile: it stays as it is
            _set_aside(tx, snap, _declined(cfg, offer_id, data.get("with_offer") or {}, now), _PM)
            moved += 1
    return moved


def _hand_in(tx: Any, store: Any, ws: Any, cfg: Any, snap: Any, project: str | None, now: datetime) -> None:
    """The person took the offer: the message is read like any other, filed under the area."""
    tx.update("snapshot", snap.id, {"with_offer": None}, _W, read_version=snap.version)
    set_aside.restore_in(tx, store, ws, cfg, snap.id, _W, now)
    for req in set_aside.requests_of(tx, snap)[-1:]:
        if project and tx.get("project", project) is not None and not req.data.get("changeset"):
            tx.update("request", req.id, {"project": project}, _W, read_version=req.version)


def settle(store: Any, cfg: Any, now: datetime | None = None, ws: Any = None) -> int:
    """Move each offer's mail to where the offer stands now (see the top of this module). A message that changed
    meanwhile is left for the next time. Returns how many messages moved."""
    from engine.sorting_lessons import set_aside_by_sorting
    from engine.workspace import Workspace

    view = store.read()
    made = {o.id: o for o in view.list("area_offer")}
    if not made:
        return 0
    now = now or datetime.now(UTC)
    ws = ws or Workspace(store.path.parent)
    areas.narrow_declined_lessons(store, cfg)
    standing = {o.id: o for o in areas.offers(view, cfg)}
    moved = 0
    marked = list(view.marked("snapshot", "with_offer"))
    # The offers a message could be about: those that stand, and those answered while mail still waits with them.
    asked = {*standing, *(s.data["with_offer"].get("offer") for s in marked)}
    waits = _Waiting(view, cfg, [o for o in made.values() if o.id in asked])
    for snap in marked:
        mark = snap.data["with_offer"]
        offer = made.get(mark.get("offer", ""))
        if offer is not None and waits.offer_for(snap.data) != offer.id:
            offer = None  # it is about another area, or none: this one's answer isn't its answer
        if offer is not None and offer.id in standing and not snap.data.get("set_aside"):
            continue
        with contextlib.suppress(StoreError), store.transaction() as tx:
            if snap.data.get("deleted") or snap.data.get("gone") or snap.data.get("set_aside"):
                tx.update("snapshot", snap.id, {"with_offer": None}, _W, read_version=snap.version)
                continue
            if offer is not None and offer.data["status"] == "kept":
                _hand_in(tx, store, ws, cfg, snap, offer.data.get("project"), now)
            elif offer is not None and offer.data["status"] == "dismissed" and not _own(view, cfg, snap):
                _set_aside(tx, snap, _declined(cfg, offer.id, mark, now), _PM)
            elif (other := standing.get(waits.offer_for(snap.data) or "")) is not None:
                _take(tx, snap, other, {part: mark[part] for part in _PARTS if mark.get(part)}, cfg)
            else:  # the offer no longer stands and nobody answered it, or the message isn't about it
                back = {part: mark[part] for part in _PARTS if mark.get(part)}
                _set_aside(tx, snap, {**back, "at": now.isoformat()}, _W)
            moved += 1
    moved += _given_back(store, cfg, made)
    if not standing:
        return moved
    for snap in view.marked("snapshot", "set_aside"):
        if not set_aside.in_folder(snap.data):
            continue
        mark = snap.data["set_aside"]
        again = standing.get(mark.get("offer", ""))
        if again is not None:  # its "No" was undone
            with contextlib.suppress(StoreError), store.transaction() as tx:
                if was := _was(mark):
                    _take(tx, snap, again, was, cfg)
                else:
                    tx.update("snapshot", snap.id, {"set_aside": None}, _W, read_version=snap.version)
                moved += 1
            continue
        offer = standing.get(waits.offer_for(snap.data) or "")
        if offer is not None and set_aside_by_sorting(mark):
            with contextlib.suppress(StoreError), store.transaction() as tx:
                _take(tx, snap, offer, {part: mark[part] for part in _PARTS if mark.get(part)}, cfg)
                moved += 1
    return moved


def _given_back(store: Any, cfg: Any, made: dict[str, Any]) -> int:
    """What an earlier version set aside with a "No" though it was never the offer's to hold: messages of the person's
    own, and those the offer's items came from, which no sorting had set aside. They go back to where the sorting had
    them, or out of the folder."""
    view = store.read()
    moved = 0
    for snap in view.marked("snapshot", "set_aside"):
        mark = snap.data["set_aside"]
        offer = made.get(mark.get("offer", ""))
        if offer is None or offer.data["status"] != "dismissed" or (_was(mark) and not _own(view, cfg, snap)):
            continue
        with contextlib.suppress(StoreError), store.transaction() as tx:
            if was := _was(mark):
                _set_aside(tx, snap, {**was, "at": mark["at"]}, _W)
            else:
                tx.update("snapshot", snap.id, {"set_aside": None}, _W, read_version=snap.version)
            moved += 1
    return moved


def turned_down_for(view: Any, cfg: Any, changes: dict[str, dict[str, Any]]) -> dict[str, str]:
    """The interest the person said they don't need tracked that each of these new messages is about, by the message's
    key: it is from a sender of that interest's mail, and its subject speaks of it. A message about something else is
    left out."""
    from engine.area_offers import declined_reach
    from engine.triage import sender_address

    reaches = [r for r in declined_reach(view, cfg) if r.lesson and r.senders]
    if not reaches:
        return {}
    waits = _Waiting(view, cfg, [offer for r in reaches if (offer := view.get("area_offer", r.offer)) is not None])
    names = {r.offer: r.name for r in reaches}
    found = {}
    for key, change in changes.items():
        data = {"title": change.get("title"), "message": {"sender": sender_address(change)}}
        if (offer_id := waits.offer_for(data)) is not None:
            found[key] = names[offer_id]
    return found


def turned_down_senders(view: Any, cfg: Any) -> dict[str, str]:
    """The senders whose mail the person said they don't need tracked, by address, each with the interest they turned
    down, while what was learned from it is in use."""
    from engine.area_offers import declined_reach

    return {sender: reach.name for reach in declined_reach(view, cfg) if reach.lesson for sender in reach.senders}
