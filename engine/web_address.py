"""Whether an address that came from outside is one a person can open. The one place that takes such an address apart:
a feed, a mail or a page may hold anything where a link should be, and an address that can't be read is no link, never
an error on the screen that lists what came with it."""

from __future__ import annotations

from typing import Any
from urllib.parse import SplitResult, urlsplit


def parts_of(address: Any) -> SplitResult | None:
    """An address taken apart, or None for one that can't be read (a stray bracket, a port that is no number)."""
    if not isinstance(address, str) or not address.strip():
        return None
    try:
        parts = urlsplit(address.strip())
        _ = parts.hostname, parts.port  # read here, since each of them can refuse what the split let through
    except ValueError:
        return None
    return parts


def openable(address: Any) -> str | None:
    """The address, without the space around it, when it is a web page a person can open: a web scheme and a host."""
    parts = parts_of(address)
    if parts is None or parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    return str(address).strip()


def readable(address: Any) -> str | None:
    """The address as given, for saving, or None when it can't be read. One with a scheme of a service's own is kept;
    a web address has to be one a browser can open."""
    parts = parts_of(address)
    if parts is None or (parts.scheme.lower() in ("http", "https") and not parts.hostname):
        return None
    return address
