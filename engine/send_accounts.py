"""Which mailbox a message to someone goes out from (design 7.5): the person's mailboxes, from the mail sources the
assistant reads, and the one the person's own conversation with them came through. A follow-up message is copied and
sent from the person's mail program, so this only says which mailbox to use; it sends nothing. Reads only."""

from __future__ import annotations

from typing import Any

from engine import watch
from engine.connectors import declared_reads, moment, reads
from engine.contacts import all_values
from engine.mail_addresses import name_and_address


def _address(source: Any) -> str | None:
    """The address a mail source reads as: the account an add-on source signs in as, or a mailbox's own address."""
    found = source.account or source.settings.get("from_address") or source.settings.get("user")
    return str(found).strip() if found and "@" in str(found) else None


def _mail_sources(store: Any, cfg: Any) -> list[Any]:
    declared = declared_reads(watch.connectors(store))
    return [s for s in cfg.watch.sources if s.enabled and "mail" in reads(s.connector, declared)]


def sending_accounts(store: Any, cfg: Any) -> list[str]:
    """The mailboxes the person could send from, in the order their sources are listed, each once (the same address in
    another case or beside another folder is the same mailbox)."""
    found: dict[str, str] = {}
    for source in _mail_sources(store, cfg):
        if address := _address(source):
            found.setdefault(address.casefold(), address)
    return list(found.values())


def side_account(store: Any, cfg: Any, on: list[str | None]) -> str | None:
    """The mailbox that serves the one side a message is about (`on` holds the side of each thing in it), when it
    serves no other side; the first listed of several. None when the message is about more than one side or none, or no
    mailbox is that side's own."""
    if len(set(on)) != 1 or on[0] is None:
        return None
    named = {s.id: set(s.sides) for s in _mail_sources(store, cfg)}
    return next((_address(s) for s in _mail_sources(store, cfg) if named[s.id] == {on[0]} and _address(s)), None)


def _latest_by_sender(view: Any, by_source: dict[str, str | None]) -> dict[str, tuple[Any, int, str]]:
    """The latest mail read from each sender's address: when it was received, its place among the saved messages (the
    earlier one wins between two of the same moment) and the mailbox it was read in. One pass over the saved mail."""
    latest: dict[str, tuple[Any, int, str]] = {}
    for n, (_, source, message, gone) in enumerate(view.project("snapshot", ("source", "message", "gone"))):
        mailbox = by_source.get(source)
        if gone or not mailbox or not (message or {}).get("received"):
            continue
        sender = name_and_address(message.get("sender") or "")[1].strip().casefold()
        if not sender:
            continue
        try:
            found = (moment(message["received"]), -n, mailbox)
        except (TypeError, ValueError):
            continue
        if sender not in latest or found[:2] > latest[sender][:2]:
            latest[sender] = found
    return latest


def conversation_account(store: Any, cfg: Any, person: dict[str, Any]) -> str | None:
    """The mailbox the latest mail from this person was read in (any of their addresses), or none when no mail from
    them has been read. It is the mailbox their conversation with the person is in, so a reply goes out from it. The
    saved mail is gone over once for a read scope, however many people are asked about."""
    wanted = {v.strip().casefold() for v in all_values(person.get("how_to_reach")) if "@" in v}
    if not wanted:
        return None
    by_source = {s.id: _address(s) for s in _mail_sources(store, cfg)}
    view = store.read()
    key = ("latest mail by sender", tuple(sorted((k, v or "") for k, v in by_source.items())))
    latest = view.derived(key, lambda: _latest_by_sender(view, by_source))
    found = [latest[address] for address in wanted if address in latest]
    return max(found, key=lambda f: f[:2])[2] if found else None
