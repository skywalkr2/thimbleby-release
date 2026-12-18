"""The stage requests Today and Stages read (S-1133): the route selects them in storage, through an index on the
requests that name a stage entry, so the work is in proportion to them and not to every request ever made. It answers
what a walk of every request answered, including with records deleted."""

import json
import re

import pytest
from fastapi.testclient import TestClient

import engine.storage.store as store_module
from api.app import create_app
from engine.storage import Store, WriteContext
from engine.workspace import Workspace, init_workspace

_PM = WriteContext(actor="pm", trust="trusted", op="test")
_STATEMENT = re.compile(r"^\s*(SELECT|WITH)\b", re.I)
TOKEN = "stage-requests-token"
BASE = {"task": "ask", "origin": "pm", "state": "queued", "created_at": "2026-01-01T00:00:00Z"}
ENTRY = {"kind": "action", "record": "ACT-1", "stage": "draft", "changeset": "CS-1"}


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "ws"
    init_workspace(root, git=False)
    return root


def _add(root, plain: int = 0, staged: int = 0, deleted_staged: int = 0, first_plain: bool = True) -> list[str]:
    """Plain requests, requests that wait for the go of a stage entry, and some of those later deleted."""
    store = Store(Workspace(root).db_path)
    made: list[str] = []
    try:
        with store.transaction() as tx:
            for n in range(staged + deleted_staged):
                data = {
                    **BASE,
                    "state": "needs_you",
                    "approval": "required",
                    "waiting": f"waiting for your go {n}",
                    "estimate_usd": 0.25 + n,
                    "stage_start": {**ENTRY, "record": f"ACT-{n}"},
                }
                made.append(tx.create("request", data, _PM).id)
                if n % 3 == 0:  # unrelated history is made between them
                    tx.create("request", {**BASE, "note": f"between {n}"}, _PM)
            for n in range(plain):
                tx.create("request", {**BASE, "state": "done" if n % 2 else "queued", "note": f"plain {n}"}, _PM)
            for rid in made[staged:]:
                tx.delete("request", rid, _PM, read_version=tx.get("request", rid).version)
    finally:
        store.close()
    return made[:staged]


def _legacy(view) -> list[str]:
    """What the route read before: every request, those naming a stage entry kept."""
    return [r.id for r in view.list("request") if r.data.get("stage_start")]


def test_the_marked_stage_requests_are_those_a_walk_of_every_request_keeps_deleted_ones_left_out(workspace):
    _add(workspace, plain=40, staged=7, deleted_staged=3)
    store = Store(Workspace(workspace).db_path)
    try:
        view = store.read()
        marked = [r.id for r in view.marked("request", "stage_start")]
        assert marked == _legacy(view)
        assert len(marked) == 7
        assert len(view.list("request")) > 50  # unrelated history is there to be skipped
    finally:
        store.close()


def _rows_parsed(store: Store, call) -> int:
    """How many stored rows the call turned into records."""
    real, count = store_module._stored, {"n": 0}

    def counting(row):
        count["n"] += 1
        return real(row)

    store_module._stored = counting
    try:
        call()
    finally:
        store_module._stored = real
    return count["n"]


def test_the_work_of_reading_the_stage_requests_does_not_grow_with_unrelated_request_history(workspace):
    _add(workspace, staged=4)
    store = Store(Workspace(workspace).db_path)
    try:
        small = _rows_parsed(store, lambda: store.read().marked("request", "stage_start"))
        scanned_small = _rows_parsed(store, lambda: store.read().list("request"))
    finally:
        store.close()
    _add(workspace, plain=600)
    store = Store(Workspace(workspace).db_path)
    try:
        large = _rows_parsed(store, lambda: store.read().marked("request", "stage_start"))
        scanned_large = _rows_parsed(store, lambda: store.read().list("request"))
        seen: list[str] = []
        store._conn.set_trace_callback(seen.append)
        store.read().marked("request", "stage_start")
        store._conn.set_trace_callback(None)
        plans = [
            [row[3] for row in store._conn.execute("EXPLAIN QUERY PLAN " + sql)]
            for sql in seen
            if _STATEMENT.match(sql) and "marked_request_stage_start" in sql
        ]
    finally:
        store.close()
    assert small == large == 4
    assert scanned_large > scanned_small + 500  # the walk it replaces did grow
    assert plans and all("marked_request_stage_start" in " ".join(plan) for plan in plans)


def test_the_route_answers_what_the_walk_of_every_request_answered_on_a_mixed_history(workspace):
    ids = _add(workspace, plain=30, staged=6, deleted_staged=2)
    ws = Workspace(workspace)
    app = create_app(ws, ws.config(env={}, flags={"server.base_path": "/"}), TOKEN, ui_dist=workspace / "no-ui")
    app.state.sessions.pin(TOKEN)
    store = app.state.store
    with TestClient(app, base_url="http://127.0.0.1:8765", headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        answer = client.get("/api/stages/requests")
        assert answer.status_code == 200
        walked = [
            {
                "id": r.id,
                "version": r.version,
                "estimate_usd": r.data.get("estimate_usd"),
                **{key: r.data[key] for key in ("task", "state", "approval", "waiting", "stage_start")},
            }
            for r in store.read().list("request")
            if r.data.get("stage_start")
        ]
        assert [r["id"] for r in answer.json()] == ids
        assert json.dumps(answer.json(), sort_keys=True) == json.dumps(walked, sort_keys=True)
