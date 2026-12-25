"""Who a reply goes to, read from the saved message it answers: the address the message asks replies to (its Reply-To
line) or else its sender, and for a reply to everyone also the others on its To and Cc lines, never the person's own
addresses. A reply to a message the person sent themselves goes on to the people it was sent to. Addresses only: the
act turns an address a known person holds back into that person. Nothing here writes."""

from __future__ import annotations

from typing import Any

from engine.reply_lines import my_addresses, read_source


def of_message(ws: Any, view: Any, cfg: Any, source_id: str, action: str) -> list[dict[str, str]]:
    """The recipients of a `reply` or `reply_all` to a saved message, as the draft takes them; empty when the saved text
    has no readable header lines (the person then names who it goes to)."""
    source = view.get("source", source_id)
    read = read_source(ws, source) if source is not None else None
    if read is None:
        return []
    mine = {a.email.casefold() for a in my_addresses(view, cfg)}
    own = read.sender.email.casefold() in mine
    if own:  # where they asked replies to go is for the others, never for the person's own next message
        wanted = [(a, "to") for a in read.to]
    else:
        asked = [a for a in read.reply_to if a.email.casefold() not in mine]
        wanted = [(a, "to") for a in asked or read.senders]
    if action == "reply_all":
        wanted += [(a, "to") for a in read.to] + [(a, "cc") for a in read.cc]
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for one, role in wanted:
        key = one.email.casefold()
        if key in mine or key in seen:
            continue
        seen.add(key)
        found.append({"address": one.email, "role": role})
    if own and not any(r["role"] == "to" for r in found):  # it was only copied to people: they are who it is for
        found = [{**r, "role": "to"} for r in found]
    return found


def left_out(ws: Any, view: Any, act: dict[str, Any]) -> list[str]:
    """For a reply to everyone: who on the message it doesn't go to because their address can't be read, each as the
    message wrote them. Empty for any other act."""
    target = act.get("target") or {}
    if target.get("action") != "reply_all" or not act.get("in_reply_to"):
        return []
    source = view.get("source", act["in_reply_to"])
    read = read_source(ws, source) if source is not None else None
    return list(read.unread) if read is not None else []


def asked_elsewhere(ws: Any, view: Any, act: dict[str, Any]) -> tuple[str, str] | None:
    """For a reply whose message asks for replies at another address than the one it is from: who it is from and the
    addresses it goes to instead, both as the person reads them before their yes. None for any other act, and once the
    person has taken those addresses off."""
    target = act.get("target") or {}
    if target.get("action") not in ("reply", "reply_all") or not act.get("in_reply_to"):
        return None
    source = view.get("source", act["in_reply_to"])
    read = read_source(ws, source) if source is not None else None
    if read is None or not read.senders:
        return None
    from_ = {a.email.casefold() for a in read.senders}
    going = {str(r.get("address") or "").casefold() for r in target.get("recipients") or []}
    asked = [a.email for a in read.reply_to if a.email.casefold() in going - from_]
    return (", ".join(a.email for a in read.senders), ", ".join(asked)) if asked else None
