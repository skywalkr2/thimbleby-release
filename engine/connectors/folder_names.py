"""The names of a mailbox's folders. A mail server gives a name with letters outside plain English in IMAP's modified
UTF-7 (RFC 3501 5.1.3), where `Entwürfe` is `Entw&APw-rfe`. Everything here and on screen uses the real spelling; the
encoded form is made only when a name is sent, and is still understood where one was saved."""

from __future__ import annotations

import base64
import binascii
import re

_ENCODED = re.compile(r"&([^-]*)-")


def is_plain(name: str) -> bool:
    """Whether a name is the same in both spellings: plain English characters, and no `&`."""
    return "&" not in name and all(" " <= ch <= "~" for ch in name)


def encoded(name: str) -> str:
    """A folder's real name in the form a mail server is sent."""
    out: list[str] = []
    pending = ""
    for ch in [*name, ""]:
        if ch and not " " <= ch <= "~":
            pending += ch
            continue
        if pending:
            data = base64.b64encode(pending.encode("utf-16-be", "surrogatepass")).decode("ascii")
            out.append("&" + data.rstrip("=").replace("/", ",") + "-")
            pending = ""
        out.append("&-" if ch == "&" else ch)
    return "".join(out)


def spelled(name: str) -> str:
    """The real spelling of a name a server gave, or of one saved in the encoded form. A name that isn't in that form
    is already as it is spelled."""

    def one(found: re.Match[str]) -> str:
        body = found.group(1).replace(",", "/")
        return base64.b64decode(body + "=" * (-len(body) % 4), validate=True).decode("utf-16-be") if body else "&"

    if "&" not in name or not name.isascii():
        return name
    try:
        real = _ENCODED.sub(one, name)
    except (binascii.Error, ValueError):  # not base64, or not text once decoded
        return name
    return real if encoded(real) == name else name
