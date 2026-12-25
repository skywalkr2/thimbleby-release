"""Deliveries on the app's own calendar: one entry for a parcel or order, kept up to date by every mail about it.

An `event.add` with a `delivery` finds the entry for that order or tracking number and updates it, never adding a
second one. Matching is exact on the order number or the tracking number (trimmed, capitals ignored), never on wording.
These are plain functions: the applier passes the records in and writes what they return.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date
from typing import Any

from engine.records import DELIVERY_STATUSES, Delivery


def _key(value: str | None) -> str | None:
    """A number as compared: trimmed, capitals ignored; None for nothing."""
    text = (value or "").strip().casefold()
    return text or None


_LONG_NUMBER = re.compile(r"(?:\btracking(?:\s+(?:number|no\.?|#))?\s*[:#]?\s*)?\d{12,}", re.IGNORECASE)


def without_number(text: str, tracking: str | None = None) -> str:
    """Words for a screen with the delivery's tracking number left out: a run of twelve or more digits, and the entry's
    own tracking number wherever the words repeat it, with the word "tracking" that introduces it. The number is kept
    only in the delivery's details and the carrier's link; any text shown names the carrier and where the parcel is."""
    out = _LONG_NUMBER.sub("", text)
    kept = (tracking or "").strip()
    if len(kept) >= 6:
        out = re.sub(
            r"(?:\btracking(?:\s+(?:number|no\.?|#))?\s*[:#]?\s*)?" + re.escape(kept), "", out, flags=re.IGNORECASE
        )
    out = re.sub(r"\s{2,}", " ", out)
    out = re.sub(r"\s+([,;:.)])", r"\1", out)
    return out.strip(" \t·-–—:,;(")


def entry_title(data: dict[str, Any]) -> str:
    """A calendar entry's title as shown: for a delivery, without its tracking number (the words the assistant wrote can
    repeat it); any other entry's title as it is."""
    title = str(data.get("title") or "")
    delivery = data.get("delivery")
    if not delivery:
        return title
    return without_number(title, delivery.get("tracking")) or str(delivery.get("carrier") or "")


#: How many letters and digits an order number has before it is taken as one order's whatever the mail's domain.
_UNIQUE_ORDER = 10


def revived(entry: Any, op: Any, newer: bool) -> bool:
    """Whether a mail about a called-off delivery says it went ahead after all: received after the mail the entry was
    last changed from, and further along than the entry was (a later step, or a tracking number the entry never had).
    Such a mail makes a new entry, so a parcel on its way is never swallowed by the called-off one."""
    if not newer:
        return False
    kept = Delivery.model_validate(entry.data["delivery"])
    new = op.delivery
    return _rank(new.status) > _rank(kept.status) or (new.tracking is not None and kept.tracking is None)


def _rank(status: str) -> int:
    return DELIVERY_STATUSES.index(status)


def clean_number(value: str | None) -> str | None:
    """A tracking number as a person pastes it: the spaces around it and inside it dropped (a number has none); None
    for nothing."""
    text = "".join((value or "").split())
    return text or None


def match(
    entries: list[Any],
    order: str | None,
    tracking: str | None,
    *,
    shop: str | None = None,
    side: str | None = None,
    shop_of: Callable[[Any], str | None] | None = None,
    side_of: Callable[[Any], str | None] | None = None,
) -> Any | None:
    """The entry for the delivery with this order number or tracking number, among `entries` (records of the calendar):
    one that has a delivery, with the same tracking number, else the same order number. An order number match counts
    only when at least one side has no tracking number (two different tracking numbers are two parcels, even in one
    order) and, when both shops are known and the number is short, they are the same shop: two shops' order 1024 are
    two deliveries, while a long order number is one order whoever mails about it. An entry
    on another side never matches, whichever number. A live entry is preferred; a called-off one is returned only
    when no live one matches, so the caller can leave it called off. None when neither number is given or none
    matches. `shop` and `side` are the new mail's; `shop_of` and `side_of` say an entry's (None when not known, which
    never tells two apart)."""
    wanted_order, wanted_tracking = _key(order), _key(tracking)
    if wanted_order is None and wanted_tracking is None:
        return None

    def same_side(entry: Any) -> bool:
        there = side_of(entry) if side_of is not None else None
        return side is None or there is None or there == side

    def same_shop(entry: Any) -> bool:
        # A long order number names one order whoever mails about it: the shop's order mail and its shipper's notice
        # come from two domains. Only a short number, which two shops may both use, needs the shops to agree.
        if wanted_order is not None and len(re.sub(r"[^0-9a-z]", "", wanted_order)) >= _UNIQUE_ORDER:
            return True
        there = shop_of(entry) if shop_of is not None else None
        return shop is None or there is None or there == shop

    def found(pool: list[Any]) -> Any | None:
        # The side is asked only of an entry whose number matches, so a long calendar is never read entry by entry.
        if wanted_tracking is not None:
            for entry in pool:
                if _key(entry.data["delivery"].get("tracking")) == wanted_tracking and same_side(entry):
                    return entry
        if wanted_order is not None:
            for entry in pool:
                kept = _key(entry.data["delivery"].get("tracking"))
                if (
                    _key(entry.data["delivery"].get("order")) == wanted_order
                    and (kept is None or wanted_tracking is None)
                    and same_side(entry)
                    and same_shop(entry)
                ):
                    return entry
        return None

    having = [e for e in entries if e.data.get("delivery")]
    return found([e for e in having if not e.data.get("cancelled")]) or found(
        [e for e in having if e.data.get("cancelled")]
    )


def new_entry(op: Any, received: date) -> dict[str, Any]:
    """The start, end and delivery a new delivery entry holds. With no date given it sits on the day the mail came,
    marked as not dated; a mail that says it arrived is dated by that day."""
    given = op.start is not None
    arrived = op.delivery.status == "arrived"
    delivery = Delivery(**op.delivery.model_dump(), dated=given or arrived)
    return {
        "start": op.start if given else received.isoformat(),
        "end": op.end if given else None,
        "delivery": delivery.model_dump(),
    }


def merged(entry: Any, op: Any, received: date, older: bool = False) -> dict[str, Any]:
    """The fields of `entry` that the mail changes, and none that stay as they are:

    - the order, tracking number and carrier the mail gives replace the ones kept; those it leaves out stay;
    - the status only moves forward, and a mail that is behind the entry's status (an older mail read late) leaves the
      dates alone as well;
    - a mail that was received before the one the entry was last changed from (`older`) only fills what the entry has
      no value for: it never replaces a day, a status, an order, a tracking number or a carrier;
    - a start the mail gives replaces the start and the end together (no end then means one day), and the entry is
      dated; an arrival with no date puts an undated entry on the day the mail came."""
    kept = Delivery.model_validate(entry.data["delivery"])
    new = op.delivery
    ahead = not older and _rank(new.status) >= _rank(kept.status)
    delivery = kept.model_copy()
    for field in ("order", "tracking", "carrier"):
        given = getattr(new, field)
        if given is not None and (ahead or getattr(kept, field) is None):
            setattr(delivery, field, given)
    if ahead:
        delivery.status = new.status
    changes: dict[str, Any] = {}
    if ahead and op.start is not None:
        changes |= {"start": op.start, "end": op.end}
        delivery.dated = True
    elif ahead and new.status == "arrived" and not kept.dated:
        changes |= {"start": received.isoformat(), "end": None}
        delivery.dated = True
    elif older and op.start is not None and not kept.dated:
        # An undated entry takes the only day there is, though that mail is the older one.
        changes |= {"start": op.start, "end": op.end}
        delivery.dated = True
    if delivery != kept:
        changes["delivery"] = delivery.model_dump()
    return {k: v for k, v in changes.items() if v != entry.data.get(k)}
