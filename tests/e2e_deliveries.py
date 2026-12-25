"""What the delivery journey's server is seeded with (`tests/e2e_server.py --delivery`), apart from the server so a test
can read it without starting one."""

from __future__ import annotations

from datetime import UTC, datetime

from engine.storage import WriteContext


def seed_delivery(store, cfg) -> dict[str, str]:
    """A delivery the assistant made from a shop's mail that gave an order number and no tracking number, with no day
    yet. Returns what the browser test reads."""
    ctx = WriteContext(actor="assistant", trust="untrusted", op="event.add")
    with store.transaction() as tx:
        entry = tx.create(
            "event",
            {
                "title": "Lantern Goods delivery: a lamp",
                "start": datetime.now(UTC).date().isoformat(),
                "trust": "untrusted",
                "delivery": {"order": "LG-55102", "status": "on_its_way", "dated": False},
            },
            ctx,
        )
    return {"id": entry.id, "title": "Lantern Goods delivery: a lamp"}
