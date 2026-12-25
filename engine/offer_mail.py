"""The mail an offered area holds (design 6.32, "Personal life"; 6.5, mail set aside).

While an area of life the assistant offered waits for the person, mail from the senders of the items it would take waits
with it: what the assistant's sorting (or a built-in rule) set aside leaves the Set aside folder and is shown with the
offer, whichever of the two came first. The person's answer settles it. Taking the offer hands that mail in, filed
under the area. "No" sets it aside, with the messages the offer's items came from, for the reason the person gave. An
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

from engine import areas, set_aside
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


def _held_senders(view: Any, cfg: Any, offers: list[areas.Offer]) -> dict[str, str]:
    """The offer each sender's mail waits with, by address: the oldest one an item from that sender is in. The person
    themselves is no sender."""
    found: dict[str, str] = {}
    for offer in offers:
        for snap in messages_of(view, [(kind, rid) for kind, rid, _, _ in offer.items]):
            if (address := _address(snap.data)) and not _own(view, cfg, snap):
                found.setdefault(address, offer.id)
    return found


def held(view: Any, offer_id: str) -> list[Any]:
    """The mail items waiting with this offer, newest first."""
    mine = [s for s in view.marked("snapshot", "with_offer") if s.data["with_offer"].get("offer") == offer_id]
    mine = [s for s in mine if not s.data.get("deleted") and not s.data.get("gone")]
    return sorted(mine, key=lambda s: str((s.data.get("message") or {}).get("received") or ""), reverse=True)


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
    """The person said no to an offer: the mail that waited with it, and the messages its items came from, go to the
    Set aside folder with that reason. Returns how many went."""
    now = now or datetime.now(UTC)
    view = store.read()
    offer = view.get("area_offer", offer_id)
    if offer is None:
        return 0
    waiting = held(view, offer_id)
    source = messages_of(view, [(i["kind"], i["id"]) for i in offer.data["items"]])
    moved = 0
    for snap in {s.id: s for s in [*waiting, *source]}.values():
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
    areas.forget_own_senders(store, cfg)
    standing = {o.id: o for o in areas.offers(view, cfg)}
    moved = 0
    for snap in view.marked("snapshot", "with_offer"):
        mark = snap.data["with_offer"]
        offer = made.get(mark.get("offer", ""))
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
            else:  # the offer no longer stands, and nobody answered it
                back = {part: mark[part] for part in _PARTS if mark.get(part)}
                _set_aside(tx, snap, {**back, "at": now.isoformat()}, _W)
            moved += 1
    moved += _own_mail_back(store, cfg, made)
    if not standing:
        return moved
    senders = _held_senders(view, cfg, list(standing.values()))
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
        offer = standing.get(senders.get(_address(snap.data), ""))
        if offer is not None and set_aside_by_sorting(mark):
            with contextlib.suppress(StoreError), store.transaction() as tx:
                _take(tx, snap, offer, {part: mark[part] for part in _PARTS if mark.get(part)}, cfg)
                moved += 1
    return moved


def _own_mail_back(store: Any, cfg: Any, made: dict[str, Any]) -> int:
    """Messages of the person's own that an earlier version set aside with a "No" go back to where the sorting had
    them, or out of the folder."""
    view = store.read()
    moved = 0
    for snap in view.marked("snapshot", "set_aside"):
        mark = snap.data["set_aside"]
        offer = made.get(mark.get("offer", ""))
        if offer is None or offer.data["status"] != "dismissed" or not _own(view, cfg, snap):
            continue
        with contextlib.suppress(StoreError), store.transaction() as tx:
            if was := _was(mark):
                _set_aside(tx, snap, {**was, "at": mark["at"]}, _W)
            else:
                tx.update("snapshot", snap.id, {"set_aside": None}, _W, read_version=snap.version)
            moved += 1
    return moved


def turned_down_senders(view: Any, cfg: Any) -> dict[str, str]:
    """The senders whose mail the person said they don't need tracked, by address, each with the interest they turned
    down, while what was learned from it is in use."""
    from engine.area_offers import declined_reach

    return {sender: reach.name for reach in declined_reach(view, cfg) if reach.lesson for sender in reach.senders}
