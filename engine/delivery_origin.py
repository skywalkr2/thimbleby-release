"""Where a delivery's mail came from, for telling two parcels apart: the shop that sent it, the side it belongs to and
when it was received. Read from the records (the mail service's own record of the sender, the entry's project, the
source's received time), never from the words of a mail. Plain functions; a missing piece is None, which never tells
two deliveries apart."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

#: Second-level labels under a country ending that a registered name sits one level further in (`shop.co.uk`).
_SECOND_LEVEL = frozenset({"co", "com", "org", "net", "gov", "ac", "edu", "or", "ne"})


def _registered(domain: str) -> str:
    """The sender's own domain with its sending subdomains folded in: `news.shop.example` and `shop.example` are one."""
    labels = [p for p in domain.lower().rstrip(".").split(".") if p]
    if len(labels) <= 2:
        return ".".join(labels)
    keep = 3 if len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL else 2
    return ".".join(labels[-keep:])


def shop_of_source(view: Any, cfg: Any, ws: Any, source_id: str | None) -> str | None:
    """Who a mail came from: its sender's domain (subdomains folded in), or the whole address when that domain is a
    public mail service where anyone has an address. None when the records do not say."""
    from engine.set_aside import address_of, is_public_domain

    source = view.get("source", source_id) if source_id else None
    watched = (source.data.get("watched") if source is not None else None) or {}
    if not watched:
        return None
    snap = next(iter(view.find("snapshot", {"source": watched.get("source"), "key": watched.get("key")})), None)
    address = address_of(snap, ws) if snap is not None else ""
    domain = address.rpartition("@")[2]
    if not domain:
        return None
    return address if is_public_domain(domain, cfg) else _registered(domain)


def side_of_data(view: Any, cfg: Any, data: dict[str, Any], source_id: str | None = None) -> str | None:
    """The side an entry's data belongs to: that of its project, else the one side its watched source serves."""
    from engine import sides

    found = sides.side_of_item(view, cfg, SimpleNamespace(data=data))
    if found is not None:
        return str(found)
    source = view.get("source", source_id) if source_id else None
    watched = ((source.data.get("watched") or {}) if source is not None else {}).get("source")
    served = sides.watch_source_side(view, cfg, watched) if watched else None
    return str(served) if served is not None and served in sides.side_ids(view, cfg) else None


def received_at(view: Any, source_id: str | None) -> datetime | None:
    """When a mail was received, from its source; None when not known."""
    source = view.get("source", source_id) if source_id else None
    value = source.data.get("received_at") if source is not None else None
    try:
        found = datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None
    # A time kept without its zone is read as UTC, so it compares with every other received time instead of raising.
    return found.replace(tzinfo=UTC) if found is not None and found.tzinfo is None else found
