"""A built-in mailbox's first read stops at its cap part-way through a day: the mail of that day before the oldest
message it took is still read by the next older read, and what the first read already holds is not handed in twice
(S-1544)."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta

import yaml

from engine import source_intake
from engine.config import load_config
from engine.storage import Store
from engine.watch import refresh
from engine.workspace import init_workspace
from tests import dated_imap
from tests.conftest import DEMO_B
from tests.dated_imap import DatedServer, key_of, serve, spaced

NOW = datetime(2030, 3, 4, 9, 0, tzinfo=UTC)
CONNECT_DAY = NOW.date()
# The connect day's mail before 09:00, about one message every 17 minutes from just after midnight, so the newest 20
# (the first read's cap) start part-way through the morning; then five a day on each of the week before.
TODAY = spaced(201, datetime(2030, 3, 4, 0, 2, tzinfo=UTC), 30, timedelta(minutes=17))
EARLIER = {
    100 + 5 * back + n: datetime(2030, 3, 4, 12, 0, tzinfo=UTC) - timedelta(days=back, hours=2 * n)
    for back in range(1, 8)
    for n in range(5)
}
FIRST = sorted(TODAY)[-20:]  # the newest 20: what the first read may take


def workspace(tmp_path, **watch):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    (ws.config_dir / "watch.yaml").write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "sorting": "rules",
                **watch,
                "sources": [
                    {
                        "id": "box",
                        "connector": "mailbox",
                        "label": "Mailbox",
                        "settings": {"host": dated_imap.HOST, "user": dated_imap.USER, "password": "env:MAIL_PASSWORD"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    cfg = load_config(ws.config_dir, env={})
    return ws, cfg, Store(ws.db_path, cfg=cfg)


def handed_in(store) -> Counter:
    return Counter(
        (s.data.get("watched") or {}).get("key")
        for s in store.read().list("source")
        if (s.data.get("watched") or {}).get("source") == "box"
    )


def test_a_capped_core_mailbox_first_read_followed_by_a_reach_fetches_every_message_of_the_boundary_day(
    monkeypatch, tmp_path
):
    serve(monkeypatch, {**EARLIER, **TODAY})
    ws, cfg, store = workspace(tmp_path, first_headers_days=0)
    refresh(ws, store, cfg, "box", now=NOW)
    assert DatedServer.fetched[0] == FIRST[::-1], "the newest message is fetched first"
    assert min(FIRST) > min(TODAY), "the first read stopped part-way through a day"
    assert source_intake.back_to_of(store.read(), "box") == CONNECT_DAY

    source_intake.look_further_back(ws, store, cfg, "box", 7, NOW)
    held = {s.data["key"] for s in store.read().find("snapshot", {"source": "box"})}
    assert {key_of(u) for u in TODAY} <= held, "every message of the connect day was read"
    assert {key_of(u) for u in EARLIER} <= held, "and the week before it"
    morning = {key_of(u) for u in TODAY if u < min(FIRST)}
    counts = handed_in(store)
    assert morning <= set(counts), "the morning's mail before the first read's oldest message is taken in"
    assert all(n == 1 for n in counts.values()), "what the first read held is not handed in a second time"


def test_the_year_of_headers_after_a_capped_first_read_includes_the_boundary_day(monkeypatch, tmp_path):
    serve(monkeypatch, {**EARLIER, **TODAY})
    ws, cfg, store = workspace(tmp_path)
    refresh(ws, store, cfg, "box", now=NOW)
    kept = {h.data["key"] for h in store.read().find("mail_header", {"source": "box"})}
    assert {key_of(u) for u in TODAY if u < min(FIRST)} <= kept, "the morning before the first read's mail is listed"
