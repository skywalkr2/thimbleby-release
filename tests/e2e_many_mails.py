"""What the browser test of true answers is seeded with (`tests/e2e_server.py --many-mails N`, beside `--acts`): N mails
the assistant read with nothing to do, so they are listed together in Handled for you; the stand-in channel made slow,
which refuses to take the first `REFUSED` of them back the first time it is asked; and one to-do with no reminder yet,
for the test to set one on."""

from __future__ import annotations

import hashlib
import time
from datetime import UTC, datetime, timedelta

from engine.storage import WriteContext

SECONDS = 0.15
REFUSED = 3
TODO = "Water the seedlings"
WHY = "The folder is being tidied."


def seed_many_mails(ws, store, cfg, channel, source: str, many: int) -> dict:
    """Seed the mails and slow the channel. What the test reads: their titles and why some aren't taken back."""
    from engine.channels import ChannelFailed

    send, undo = channel.send, channel.undo
    refused: set[str] = set()

    def slowly(act, attempt_key, context=None):
        time.sleep(SECONDS)
        return send(act, attempt_key, context)

    def back(act, service_id, context=None):
        time.sleep(SECONDS)
        if len(refused) < REFUSED and act.about[0].id not in refused:
            refused.add(act.about[0].id)
            return ChannelFailed("refused", WHY)
        return undo(act, service_id, context)

    channel.send, channel.undo = slowly, back
    store.plugins.core_channels["fake"] = channel.registration()
    ctx = WriteContext(actor="engine", trust="trusted", op="e2e.many-mails")
    now = datetime.now(UTC)
    titles = [f"Catalogue page {n:02}" for n in range(1, many + 1)]
    with store.transaction() as tx:
        for n, title in enumerate(titles):
            at, key, sender = (now - timedelta(minutes=n)).isoformat(), f"<page-{n}@example.com>", "pages@example.com"
            text = f"From: Pages <{sender}>\nSubject: {title}\n\nFor your files."
            digest = hashlib.sha256(text.encode()).hexdigest()
            (ws.sources_dir / f"{digest}.txt").write_text(text, encoding="utf-8")
            watched = {"source": source, "key": key, "change": "new", "author": sender}
            saved = tx.create(
                "source",
                {
                    "received_at": at,
                    "kind": "watched:mailbox",
                    "title": title,
                    "content_hash": digest,
                    "trust": "untrusted",
                    "watched": watched,
                },
                ctx,
            ).id
            tx.create(
                "snapshot",
                {
                    "source": source,
                    "key": key,
                    "title": title,
                    "content_hash": digest,
                    "seen_at": at,
                    "message": {"sender": f"Pages <{sender}>", "received": at},
                },
                ctx,
            )
            request = tx.create(
                "request",
                {
                    "origin": "input",
                    "state": "done",
                    "task": "intake",
                    "source": saved,
                    "created_at": at,
                },
                ctx,
            )
            made = tx.create(
                "changeset",
                {"request": request.id, "status": "applied", "trust": "untrusted", "ops": [], "created_at": at},
                ctx,
            )
            tx.update("request", request.id, {"changeset": made.id}, ctx, read_version=request.version)
    with store.transaction() as tx:
        todo = tx.create("action", {"text": TODO, "owners": [{"person": cfg.workspace.user.person}]}, ctx).id
    return {"todo": {"id": todo, "text": TODO}, "titles": titles, "refused": REFUSED, "why": WHY}
