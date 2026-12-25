"""Mail for tests as it really arrives: the raw bytes of a message, read by the core's mailbox connector and taken in
as a read of a watched source takes it in. Nothing here writes the saved text of a message by hand, so what a test sees
is what a connector gives. Names and addresses are made up, on example.com."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from email.utils import format_datetime
from typing import Any

from engine import connectors, watch
from engine.config.schema import WatchSource
from engine.connectors import Poll, SourceItem
from engine.connectors.mailbox import message_item

#: The mail source the messages come in on, and the one that holds what the person sent.
INBOX = "work-mail"
SENT = "sent-mail"


def raw(
    *,
    sender: str | None,
    to: str | None = None,
    cc: str | None = None,
    subject: str = "The proofs",
    at: datetime,
    body: str = "Can you send them?",
    key: str = "ask-1",
    headers: tuple[str, ...] = (),
) -> bytes:
    """A message as a mail service hands it over. The address lines are given as they stand in it."""
    lines = [f"Message-ID: <{key}@mail.example.com>", f"Date: {format_datetime(at)}", f"Subject: {subject}"]
    lines += [f"{name}: {value}" for name, value in (("From", sender), ("To", to), ("Cc", cc)) if value is not None]
    lines += [*headers, "MIME-Version: 1.0", "Content-Type: text/plain; charset=utf-8", "", body, ""]
    return "\r\n".join(lines).encode()


def item(message: bytes, at: datetime | None = None) -> SourceItem:
    """The message as the core's mailbox connector reads it."""
    found = message_item(message, at.isoformat() if at else None)
    assert found is not None
    return found


def add_sources(cfg: Any) -> None:
    """The person's mailbox and their sent mail, sorted by rules alone so no sorting run is made."""
    cfg.watch.sorting = "rules"
    for name, role in ((INBOX, None), (SENT, "sent")):
        if not any(s.id == name for s in cfg.watch.sources):
            cfg.watch.sources.append(
                WatchSource(id=name, connector="mailbox", label="Work mail", first_run="all", role=role)
            )


def arrive(ws: Any, cfg: Any, store: Any, monkeypatch: Any, *messages: bytes, now: datetime, source: str = INBOX):
    """Read the source once, holding these messages; returns the saved inputs (their ids) in the order given."""
    add_sources(cfg)
    items = [item(m) for m in messages]
    real = connectors.CORE["mailbox"]
    held = replace(
        real, settings=connectors.FakeSettings, network=False, poll=lambda settings, state, context: Poll(items)
    )
    monkeypatch.setitem(connectors.CORE, "mailbox", held)
    try:
        result = watch.refresh(ws, store, cfg, source, now)
    finally:
        monkeypatch.setitem(connectors.CORE, "mailbox", real)
    assert result.outcome in ("ok", "baseline"), result
    keys = {(s.data.get("watched") or {}).get("key"): s.id for s in store.read().list("source")}
    return [keys[i.key] for i in items]


def hours_before(now: datetime, hours: float) -> datetime:
    return now - timedelta(hours=hours)
