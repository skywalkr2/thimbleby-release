"""The long-use workspace seeder (`tools/perf/seed.py`, S-1050) makes exactly the counts a size names, the same every
time, and a workspace that opens and answers its main screens. Run on the small size: the full sizes take a minute and
are made by hand (`uv run python -m tools.perf.seed mature <new folder>`)."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine.storage import Store
from engine.workspace import Workspace
from tools.perf.seed import SIZES, seed_workspace

#: Each of these is one already in a new workspace or made as the pattern for the rest (a person, a to-do, its change
#: and the request it came from), so the bulk adds the size's count less one.
SIZE = SIZES["small"]


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    path = tmp_path_factory.mktemp("perf") / "ws"
    report = seed_workspace(path, "small")
    return path, report


def test_the_small_size_holds_exactly_the_counts_it_names(seeded):
    _, report = seeded
    counts = report.counts
    assert counts["ledger"] == SIZE.ledger
    assert counts["person"] == SIZE.people
    assert counts["lesson"] == SIZE.learnings
    assert counts["fact"] == SIZE.facts
    assert counts["source"] == counts["snapshot"] == SIZE.mail
    assert counts["run"] == SIZE.finished
    assert counts["request"] == SIZE.mail + 1
    assert counts["changeset"] == SIZE.changesets + 1


def test_the_retired_learnings_and_the_backlog_are_what_the_size_says(seeded):
    path, _ = seeded
    store = Store(Workspace(path).db_path)
    try:
        view = store.read()
        lessons = view.list("lesson")
        assert sum(1 for x in lessons if x.data["status"] == "retired") == SIZE.retired
        queued = [r for r in view.list("request") if r.data["state"] == "queued"]
        assert len(queued) == SIZE.mail - SIZE.finished
    finally:
        store.close()


def test_the_same_seed_makes_the_same_workspace(tmp_path, seeded):
    from datetime import datetime

    _, first = seeded
    anchor = datetime.fromisoformat(first.anchor.replace("Z", "+00:00"))
    again = seed_workspace(tmp_path / "again", "small", anchor=anchor)
    assert again.counts == first.counts
    ids = lambda root: sorted(  # noqa: E731
        r.id for r in (lambda s: s.read().list("lesson"))(Store(Workspace(root).db_path))
    )
    assert ids(tmp_path / "again") == ids(seeded[0])


def test_the_seeded_workspace_opens_and_its_main_screens_answer(seeded):
    path, _ = seeded
    ws = Workspace(path)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    app = create_app(ws, cfg, "seed-token", ui_dist=path / "no-ui")
    app.state.sessions.pin("seed-token")
    with TestClient(
        app, base_url=f"http://127.0.0.1:{cfg.server.port}", headers={"Authorization": "Bearer seed-token"}
    ) as client:
        for screen in ("/api/status", "/api/today/queue", "/api/people", "/api/changes", "/api/knowledge/learned"):
            assert client.get(screen).status_code == 200, screen
    app.state.store.close()


def test_a_hot_record_has_a_deep_history_and_the_ledger_agrees_with_its_record(seeded):
    path, _ = seeded
    store = Store(Workspace(path).db_path)
    try:
        view = store.read()
        row = view.sql("SELECT id, version FROM records WHERE kind='action' ORDER BY version DESC LIMIT 1").fetchone()
        assert row["version"] > 100
        last = view.sql(
            "SELECT version, after FROM ledger WHERE kind='action' AND record_id=? ORDER BY seq DESC LIMIT 1",
            (row["id"],),
        ).fetchone()
        assert last["version"] == row["version"]
        assert json.loads(last["after"]) == view.get("action", row["id"]).data["text"]
    finally:
        store.close()
