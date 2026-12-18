"""Looking is free (S-0975): searching, opening a saved input, opening a record and reading a saved answer make no
request, price no run and call no provider. The stand-in provider and the dispatcher's own entry points fail the
test if reached."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import dispatcher
from engine.ai.adapters.stub import set_responder
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records

NOW = datetime(2026, 10, 9, 14, 0, tzinfo=UTC)
TOKEN = "zero-ai-token"
_PM = WriteContext("pm", "trusted", "test")
PEOPLE = fixture_records(DEMO_B, "person")
PROJECTS = fixture_records(DEMO_B, "project")
BODY = "Please confirm the venue headcount by Friday."


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/", "storage.backups.automatic": False})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield ws, cfg, client
    set_responder(None)


def counts(ws) -> tuple[int, int]:
    store = Store(ws.db_path)
    try:
        view = store.read()
        return len(view.list("request", include_deleted=True)), len(view.list("run", include_deleted=True))
    finally:
        store.close()


def forbid_ai(monkeypatch) -> list[str]:
    """Any provider call, pricing or run through the dispatcher is recorded; the test then asserts there were none."""
    reached: list[str] = []
    set_responder(lambda task: reached.append("provider") or "{}")
    for name in ("process", "estimate_request", "run_price_request", "price_state_request"):

        def trap(*args, _name=name, **kwargs):
            reached.append(_name)
            raise AssertionError(_name)

        monkeypatch.setattr(dispatcher, name, trap)
    return reached


def test_search_and_source_inspection_create_no_request_and_call_no_provider(env, monkeypatch):
    ws, _, client = env
    digest = hashlib.sha256(BODY.encode("utf-8")).hexdigest()
    ws.sources_dir.mkdir(parents=True, exist_ok=True)
    (ws.sources_dir / f"{digest}.txt").write_text(BODY, encoding="utf-8")
    store = Store(ws.db_path)
    with store.transaction() as tx:
        source = tx.create(
            "source",
            {
                "received_at": NOW.isoformat(),
                "kind": "pasted",
                "title": "Headcount",
                "content_hash": digest,
                "trust": "untrusted",
            },
            _PM,
        ).id
    store.close()
    before = counts(ws)
    reached = forbid_ai(monkeypatch)
    assert client.get("/api/search", params={"q": PEOPLE[0]["full_name"].split()[0]}).status_code == 200
    assert client.get(f"/api/sources/{source}").json()["text"] == BODY
    assert client.get("/api/people").status_code == 200
    assert client.get("/api/projects").status_code == 200
    assert client.get(f"/api/sources/{source}").status_code == 200
    assert counts(ws) == before
    assert reached == []


def test_opening_a_saved_answer_creates_no_request(env, monkeypatch):
    ws, _, client = env
    asked = client.post("/api/ask", json={"question": "How do I keep a month of backups?"})
    assert asked.status_code == 200
    before = counts(ws)
    reached = forbid_ai(monkeypatch)
    listed = client.get("/api/asks")
    assert listed.status_code == 200 and [a["id"] for a in listed.json()] == [asked.json()["id"]]
    assert client.get("/api/asks").status_code == 200
    assert counts(ws) == before
    assert reached == []
