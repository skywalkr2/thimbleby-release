"""A workspace made before the app had highlights, just updated to the newest version that has them, for the browser
test of what's new after an upgrade (`tests/e2e_server.py --upgraded`). The highlights are the app's own."""

from __future__ import annotations

import json

from engine import app_update, update_offer, whats_new
from engine.state_file import write_whole

BEFORE = "0.1.0"
PAGE = "https" + "://example.com/releases/newest"


def upgrade(ws) -> str:
    """The app has just been updated, and nobody has looked yet. Returns the version it is now."""
    now = whats_new.releases()[0]["version"]
    update_offer.current_version = lambda: now
    (ws.private_dir / whats_new.STATE_FILE).unlink(missing_ok=True)
    result = {"status": "ok", "version": now, "from": BEFORE, "page": PAGE, "notes": []}
    write_whole(ws.private_dir / app_update.RESULT_FILE, json.dumps(result))
    whats_new.settle(ws)
    return now
