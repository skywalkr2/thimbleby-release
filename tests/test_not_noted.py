"""A call the app can't note durably never reaches the provider: the work waits like a run that did no work, with no
try counted, and goes again by itself; after several times in a row the person is told, in plain words (source review
of Phase 2, finding 6)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from engine.ai import spending
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.dispatcher import NOT_NOTED, process
from engine.intake import hand_in
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

NOW = datetime(2026, 10, 9, 14, 0, tzinfo=UTC)


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path)
    yield ws, cfg, store
    store.close()
    set_responder(None)


def test_a_call_that_cant_be_noted_never_reaches_the_provider_and_waits_with_no_try(env, monkeypatch):
    ws, cfg, store = env
    asked: list = []
    set_responder(lambda task: asked.append(task) or json.dumps({"summary": "Nothing to do.", "ops": []}))

    def full(*_args, **_kwargs):
        raise OSError("no space left on device")

    monkeypatch.setattr(spending, "write_whole", full)
    request = hand_in(ws, store, note="Book the proof review for Friday.", now=NOW).request
    process(ws, store, cfg, Router(cfg, store, env={}), request, now=NOW)
    data = store.read().get("request", request).data
    assert asked == []  # the provider was never called
    assert data["state"] == "queued" and data["waiting"].startswith(NOT_NOTED)
    assert data["cause"]["kind"] == "retry" and not data.get("retries") and not data.get("attempts")
    assert not store.read().list("run")  # nothing ran, so nothing is recorded
