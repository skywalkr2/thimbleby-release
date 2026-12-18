"""What Today's first screen reads cost on a long-used workspace (S-1198): the reads that look for what refers to a
project, for a person's own note and for the paid runs go through an index of their own, so no pass over a big kind of
records is made, and each answers what the pass answered."""

import pytest

from engine.records import referrers, referrers_among
from engine.setup import first_go_waiting
from engine.storage import Store, WriteContext
from engine.storage.db import REFERRING
from engine.workspace import Workspace, init_workspace

_PM = WriteContext(actor="pm", trust="trusted", op="test")
_SOURCE = {"kind": "paste", "received_at": "2026-01-01T00:00:00Z", "content_hash": "h", "trust": "trusted"}


@pytest.fixture
def store(tmp_path):
    from api.app import create_app

    root = tmp_path / "ws"
    init_workspace(root, git=False)
    ws = Workspace(root)
    app = create_app(ws, ws.config(env={}, flags={"server.base_path": "/"}), "t", ui_dist=tmp_path / "no-ui")
    yield app.state.store
    app.state.store.close()


def _traced(store: Store, read):
    """What `read` returns, and the statements it made."""
    statements: list[str] = []
    conn = store._conn
    conn.set_trace_callback(statements.append)
    try:
        return read(), statements
    finally:
        conn.set_trace_callback(None)


def test_what_refers_to_a_project_is_found_through_an_index_and_is_the_same_as_before(store):
    with store.transaction() as tx:
        mine = tx.create("project", {"name": "Mine"}, _PM).id
        other = tx.create("project", {"name": "Other"}, _PM).id
        owners = [{"person": tx.create("person", {"full_name": "Test Owner"}, _PM).id}]
        for _ in range(30):
            tx.create(
                "request",
                {"task": "notes", "origin": "input", "state": "done", "created_at": "2026-01-01T00:00:00Z"},
                _PM,
            )
        tx.create("action", {"text": "Own it", "status": "open", "project": mine, "owners": owners}, _PM)
        tx.create("action", {"text": "Not it", "status": "open", "project": other, "owners": owners}, _PM)
        tx.create("fact", {"text": "Filed", "project": mine}, _PM)
        tx.create("source", {**_SOURCE, "projects": [other, mine], "title": "t"}, _PM)
        tx.create("source", {**_SOURCE, "projects": [], "title": "none"}, _PM)
    view = store.read()
    found, statements = _traced(store, lambda: referrers_among(view, "project", [mine, other]))
    assert found[mine] == referrers(view, "project", mine) and found[other] == referrers(view, "project", other)
    assert {kind for kind, _ in found[mine]} >= {"action", "fact", "source"}
    for kind, field in REFERRING:
        assert any(f"INDEXED BY referring_{kind}_{field}" in s for s in statements), (kind, field)


def test_a_persons_own_note_is_found_through_an_index_without_reading_the_other_requests(store):
    with store.transaction() as tx:
        for _ in range(20):
            tx.create(
                "request",
                {"task": "notes", "origin": "input", "state": "done", "created_at": "2026-01-01T00:00:00Z"},
                _PM,
            )
        own = tx.create(
            "request",
            {"task": "notes", "origin": "pm", "state": "queued", "note": "Mine", "created_at": "2026-01-02T00:00:00Z"},
            _PM,
        ).id
    found, statements = _traced(store, lambda: store.read().find("request", {"origin": "pm", "task": "notes"}))
    assert [r.id for r in found] == [own]
    assert any("INDEXED BY request_origin_task" in s for s in statements)


def test_the_paid_runs_are_found_through_an_index_and_a_run_with_no_cost_is_never_read(store):
    with store.transaction() as tx:
        request = tx.create(
            "request", {"task": "notes", "origin": "input", "state": "done", "created_at": "2026-01-01T00:00:00Z"}, _PM
        ).id
        base = {
            "request": request,
            "provider": "p",
            "model": "m",
            "tier": "fast",
            "task": "notes",
            "outcome": "ok",
            "started_at": "2026-01-01T00:00:00Z",
        }
        for _ in range(10):
            tx.create("run", base, _PM)
        tx.create("run", {**base, "cost_usd": 0}, _PM)
        paid = tx.create("run", {**base, "cost_usd": 0.5}, _PM).id
    found, statements = _traced(store, lambda: store.read().runs_with_cost())
    assert [r.id for r in found] == [paid]
    assert any("INDEXED BY run_with_cost" in s for s in statements)


def test_the_first_go_count_reads_only_the_requests_held_for_the_person(store):
    with store.transaction() as tx:
        for _ in range(20):
            tx.create(
                "request",
                {"task": "notes", "origin": "input", "state": "queued", "created_at": "2026-01-01T00:00:00Z"},
                _PM,
            )
    count, statements = _traced(store, lambda: first_go_waiting(store))
    assert count == 0
    assert not [s for s in statements if "request_unfinished" in s]
