"""A workspace the worker has run answers Today's queue as quickly as a fresh copy (S-1170): the worker's reading of
many watched places leaves one run for each, and the queue's work then grows with the number of places, never with its
square. A queue that looks up every place's latest run once for each place made a copy that the app had run take over
forty seconds where the same data fresh took two."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import yaml

from engine.storage import Store
from engine.today_queue import queue
from engine.worker import Events, Worker
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

NOW = datetime(2026, 6, 1, 9, 0, tzinfo=UTC)


def _worker(tmp_path, places: int):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    sources = [
        {
            "id": f"place-{n:03d}",
            "connector": "folder",
            "label": f"Place {n}",
            "every_minutes": 30,
            "settings": {"path": f"inbox/place-{n:03d}", "patterns": ["*.txt"]},  # none of them exists
        }
        for n in range(places)
    ]
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump({"version": 1, "sources": sources}), encoding="utf-8")
    cfg = ws.config(env={}, flags={})
    store = Store(ws.db_path, cfg=cfg)
    return ws, cfg, store, Worker(ws, store, cfg, Events(), now=lambda: NOW)


def _parses_for_the_queue_after_the_worker_has_read(tmp_path, places: int, monkeypatch) -> int:
    ws, cfg, store, worker = _worker(tmp_path, places)
    try:
        assert worker.run_due_watches() == places  # the worker's own reading: one failed run for each place
        assert len(store.read().list("watch_run")) == places
        count = {"n": 0}
        real = json.loads

        def counting(*args, **kwargs):
            count["n"] += 1
            return real(*args, **kwargs)

        monkeypatch.setattr(json, "loads", counting)
        # The worker's own threads read Today's lines with no request around them: the caller opens no read scope.
        queue(ws, store, cfg, NOW)
        monkeypatch.setattr(json, "loads", real)
        return count["n"]
    finally:
        store.close()


def test_the_queues_work_after_the_worker_has_read_grows_with_the_places_not_their_square(tmp_path, monkeypatch):
    few = _parses_for_the_queue_after_the_worker_has_read(tmp_path / "few", 20, monkeypatch)
    many = _parses_for_the_queue_after_the_worker_has_read(tmp_path / "many", 80, monkeypatch)
    # Four times the places may cost about four times the parses; sixteen times is the square.
    assert many <= few * 6, f"{few} parses for 20 places, {many} for 80"
