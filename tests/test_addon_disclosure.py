"""The line before an add-on's kind of work starts (S-1072, design 6.25 "Before submit"): the same side, material,
account, data path and price state the core's own work shows, worked out for the add-on's task kind without calling an
account or making a request. The test add-on is `tests/fixtures/plugins/proof_pub` (its chapters are restricted)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from engine.ai.adapters.stub import set_responder
from engine.plugin_api.testing import plugin_workspace
from tests.addon_proof_fixture import PUB, chapter

TASK = "proof-pub/draft-chapter"


@pytest.fixture(autouse=True)
def _no_responder():
    yield
    set_responder(None)


def _client(ws):
    from api.app import create_app

    return TestClient(create_app(ws.ws, ws.cfg, "t", start_worker=False), headers={"Authorization": "Bearer t"})


def test_the_line_before_an_add_ons_work_names_the_account_its_data_path_and_the_price_state(tmp_path):
    with plugin_workspace(PUB, root=tmp_path) as ws:
        made = chapter(ws)
        asked: list[str] = []
        set_responder(lambda task: asked.append(task.kind) or "{}")
        before = len(ws.store.read().list("request"))
        got = _client(ws).get(
            "/api/disclosure",
            params={"kind": "task", "task": TASK, "record_kind": "proof-pub/chapter", "record_id": made.id},
        )
        assert got.status_code == 200, got.text
        body = got.json()
        assert body["kind"] == "task" and body["task"] == TASK
        assert body["record"] == {"kind": "proof-pub/chapter", "id": made.id}
        assert body["account"] and body["data_path"] in ("local", "remote", "unknown")
        assert body["price_state"] in ("priced", "flat", "unknown") and body["confirm_above_usd"] >= 0
        assert asked == [] and len(ws.store.read().list("request")) == before, "it calls nobody and makes no request"


def test_a_restricted_chapter_names_no_account_that_may_not_see_it_and_with_none_set_up_none_is_named(tmp_path):
    with plugin_workspace(PUB, root=tmp_path) as ws:
        made = chapter(ws)
        about = {"kind": "task", "task": TASK, "record_kind": "proof-pub/chapter", "record_id": made.id}
        client = _client(ws)
        ws.cfg.ai.providers["stub"].allowed_data = ["open", "internal"]
        held = client.get("/api/disclosure", params=about).json()
        assert (held["account"], held["data_path"], held["price_state"]) == (None, None, None)
        ws.cfg.ai.providers["stub"].allowed_data = ["open", "internal", "restricted"]
        assert client.get("/api/disclosure", params=about).json()["account"] == "stub"
        # With no account set up for the work, none is named, never the first one as a stand-in.
        tier = ws.cfg.ai.tiers["routine"]
        tier.use, tier.fallback = "missing/default", []
        ws.cfg.ai.tasks.pop(TASK, None)
        for name in ws.cfg.ai.tiers:
            ws.cfg.ai.tiers[name].use, ws.cfg.ai.tiers[name].fallback = "missing/default", []
        none = client.get("/api/disclosure", params=about).json()
        assert (none["account"], none["data_path"], none["price_state"]) == (None, None, None)


def test_the_line_says_the_side_the_chosen_side_or_every_side(tmp_path):
    with plugin_workspace(PUB, root=tmp_path) as ws:
        side = ws.add_side("Studio", "job")
        client = _client(ws)
        on = client.get("/api/disclosure", params={"kind": "task", "task": TASK, "side": side}).json()
        assert on["side"] == side and on["side_name"] == "Studio" and not on["spans_every_side"]
        every = client.get("/api/disclosure", params={"kind": "task", "task": TASK}).json()
        assert every["side"] is None and every["spans_every_side"]


def test_the_line_refuses_work_that_is_not_an_add_ons_or_a_record_that_is_not_there(tmp_path):
    with plugin_workspace(PUB, root=tmp_path) as ws:
        client = _client(ws)
        for params in (
            {"kind": "task"},
            {"kind": "task", "task": "ask"},
            {"kind": "task", "task": "proof-pub/nothing"},
            {"kind": "task", "task": TASK, "record_kind": "proof-pub/chapter", "record_id": "gone"},
        ):
            assert client.get("/api/disclosure", params=params).status_code == 404, params
