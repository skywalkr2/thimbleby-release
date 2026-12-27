"""Which mail Came in doesn't list, but counts on one quiet line (design 7.7).

Mail the sorting set aside is out of Came in already. This leaves out one more kind: automatic mail (a mailing, or what
a service sends by itself, by the mail service's own marks) that was read and gave the person nothing. Everything else
is listed, and some mail always is, whatever its marks: mail that made, changed or asked something, or that couldn't be
read or is still waiting; mail from a person on file, or in a conversation the person wrote in; a bill, an order or a
delivery; a subject about money, a deadline, a sign-in, an account, a cancellation or an official matter; a message that
came back; and the first one from a sender, written to the person alone. The words only ever keep a message in the list:
what a message says of itself never takes it out.

A plain function over what is stored; nothing here calls AI. The assistant's own judgment of what matters is not made
here."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from engine.contacts import known_addresses
from engine.mail_addresses import name_and_address
from engine.mail_kinds import kind_of_change
from engine.triage import NOTICE_CATEGORY, SALES_CATEGORIES, addressed_to_one, sender_address


def _automatic(message: dict[str, Any]) -> bool:
    if message.get("automatic") == "bounce":
        return False
    seen = {str(c).strip().lower() for c in message.get("categories") or []}
    return bool(message.get("bulk") or message.get("automatic") or seen & {NOTICE_CATEGORY, *SALES_CATEGORIES})


def _says(cfg: Any, title: str) -> bool:
    """Whether a subject is about money, a deadline, a sign-in, an account, a cancellation or an official matter."""
    from engine import late_cancellation

    words = [*cfg.watch.automated_mail.keep_words, *cfg.ui.today.mail_always_listed_words]
    found = "|".join(re.escape(str(w).strip()) for w in words if str(w).strip())
    named = bool(found) and re.search(rf"(?<!\w)(?:{found})(?!\w)", title, re.IGNORECASE) is not None
    return named or late_cancellation.says_so(title, cfg)


def _ids(message: dict[str, Any]) -> list[str]:
    return [str(r) for r in message.get("references") or [] if r]


def _written_in(view: Any, held: Iterable[dict[str, Any]], sending: set[str]) -> set[str]:
    """The message ids, of those these messages follow, that the person sent themselves."""
    wanted = {i for data in held for i in _ids(data["message"])}
    if not wanted:
        return set()
    return {
        str((snap.data.get("message") or {}).get("message_id"))
        for snap in view.shared_mentioning_any("snapshot", wanted)
        if snap.data["source"] in sending or (snap.data.get("message") or {}).get("in_sent") is True
    }


def _seen_before(view: Any, held: dict[str, dict[str, Any]]) -> set[str]:
    """The senders, by address, whose earlier mail was read before the first of these messages."""
    if not held:
        return set()
    first = {address: str(data["message"].get("received")) for address, data in held.items()}
    found = set()
    written = {name_and_address(str(data["message"].get("sender") or ""))[1].strip() for data in held.values()}
    for snap in view.shared_mentioning_any("snapshot", {*held, *(w for w in written if w)}):
        address = sender_address(snap.data)
        if address in first and str((snap.data.get("message") or {}).get("received")) < first[address]:
            found.add(address)
    return found


def quiet(view: Any, cfg: Any, held: list[dict[str, Any]], sending: set[str]) -> set[tuple[str, str]]:
    """The messages, by source and key, that Came in only counts."""
    from engine.handled import _mail_requests, _read_nothing

    marked = [data for data in held if _automatic(data["message"])]
    if not marked:
        return set()
    known = known_addresses(view)
    handed = _mail_requests(view, [(data["source"], data["key"]) for data in marked])
    left = []
    for data in marked:
        request = _read_nothing(view, handed.get((data["source"], data["key"]), []))
        if request is None or request.data.get("mail_kind") not in (None, "none"):
            continue
        if sender_address(data) in known or _says(cfg, str(data.get("title") or "")):
            continue
        if kind_of_change(cfg.watch.mail_kinds, {**data, "now": ""}):
            continue
        left.append(data)
    mine = _written_in(view, left, sending)
    left = [data for data in left if not mine & set(_ids(data["message"]))]
    alone: dict[str, dict[str, Any]] = {}
    for data in sorted(left, key=lambda d: str(d["message"]["received"])):
        if not data["message"].get("bulk") and addressed_to_one(data) and (address := sender_address(data)):
            alone.setdefault(address, data)
    before = _seen_before(view, alone)
    first = {(d["source"], d["key"]) for address, d in alone.items() if address not in before}
    return {(data["source"], data["key"]) for data in left} - first
