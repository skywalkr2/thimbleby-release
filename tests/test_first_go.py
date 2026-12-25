"""The first runs in a workspace wait for one go (design 7.8, `ai.budgets.first_go`): the first request is held with its
estimate, Today shows one line for all of them, one Go starts them all, and after the go the usual amount to confirm
applies. Only the go ends the wait. The fixture workspace turns the wait off by default; these tests turn it on."""

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine.ai.account_state import CHECK_TASK
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.config.schema import Price
from engine.dispatcher import FIRST_GO, grant_first_go, process
from engine.intake import hand_in
from engine.setup import first_go_given, give_first_go, keep_earlier_go
from engine.storage import Store, WriteContext
from engine.today_queue import queue
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records

NOW = datetime(2026, 10, 9, 14, 0, tzinfo=UTC)
TOKEN = "test-token-value"
NOTE = "The printer says proof copies will ship on the fifth."


def _price(cfg, per_million: float | None) -> None:
    use = cfg.ai.tiers["routine"].use
    if per_million is None:
        cfg.ai.prices.pop(use, None)
    else:
        cfg.ai.prices[use] = Price(input_per_million=per_million, output_per_million=per_million)


def _answer(asked: list | None = None) -> None:
    def responder(task):
        if asked is not None:
            asked.append(task)
        return json.dumps({"summary": "Nothing to do.", "ops": []})

    set_responder(responder)


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    cfg.ai.budgets.first_go = True
    _price(cfg, 2.0)  # a price that keeps an ordinary run well under the confirm amount as the packet grows
    store = Store(ws.db_path)
    yield ws, cfg, store
    store.close()
    set_responder(None)


def _hand_in(env, text: str = NOTE) -> str:
    ws, _, store = env
    return hand_in(ws, store, note="", pasted=text, now=NOW).request


def _process(env, request: str):
    ws, cfg, store = env
    return process(ws, store, cfg, Router(cfg, store, env={}), request, now=NOW)


def _data(env, request: str) -> dict:
    return env[2].read().get("request", request).data


def _first_go_lines(env) -> list:
    ws, cfg, store = env
    return [line for line in queue(ws, store, cfg, NOW) if line.kind == "first_go"]


def test_the_first_request_holds_with_its_estimate(env):
    asked: list = []
    _answer(asked)
    request = _hand_in(env)
    assert _process(env, request) is None
    held = _data(env, request)
    assert asked == []
    assert (held["state"], held["approval"], held["waiting"]) == ("needs_you", "required", FIRST_GO)
    assert 0 < held["estimate_usd"] <= env[1].ai.budgets.confirm_above_usd


def test_three_held_requests_make_one_today_line_with_the_summed_estimate(env):
    _answer()
    requests = [_hand_in(env, f"{NOTE} Batch {n}.") for n in range(3)]
    for request in requests:
        _process(env, request)
    (line,) = _first_go_lines(env)
    estimates = [_data(env, r)["estimate_usd"] for r in requests]
    assert line.count == 3 and line.unpriced == 0 and line.estimate_usd == pytest.approx(sum(estimates), abs=1e-3)
    assert line.group == "decide"


def test_no_go_is_asked_for_while_no_ai_account_is_set_up(env):
    _answer()
    request = _hand_in(env)
    _process(env, request)
    assert len(_first_go_lines(env)) == 1
    ws, cfg, store = env
    # The accounts are taken away: the go would start nothing, so no line asks for it (the line that says to choose an
    # account is a line of its own, and stays).
    cfg.ai.providers.clear()
    assert "first_go" not in [line.kind for line in queue(ws, store, cfg, NOW)]


def test_a_line_with_no_price_says_how_many_and_has_no_total(env):
    _price(env[1], None)
    _answer()
    requests = [_hand_in(env, f"{NOTE} Batch {n}.") for n in range(2)]
    for request in requests:
        _process(env, request)
    (line,) = _first_go_lines(env)
    assert (line.count, line.estimate_usd, line.unpriced) == (2, None, 2)
    assert _data(env, requests[0])["estimate_usd"] is None


def test_go_starts_them_all_and_nothing_waits_for_it_again(env):
    _answer()
    requests = [_hand_in(env, f"{NOTE} Batch {n}.") for n in range(3)]
    for request in requests:
        _process(env, request)
    assert grant_first_go(env[2]) == 3
    assert grant_first_go(env[2]) == 0
    for request in requests:
        assert _data(env, request)["state"] == "queued" and _data(env, request)["approval"] == "granted"
        assert _process(env, request) is not None
        assert _data(env, request)["state"] == "review"
    assert _first_go_lines(env) == []


def test_after_the_go_a_cheap_request_runs_at_once(env):
    _answer()
    first = _hand_in(env)
    _process(env, first)
    give_first_go(env[0])
    grant_first_go(env[2])
    assert _process(env, first) is not None
    later = _hand_in(env, "The proofs arrive on the fifth. A different message.")
    assert _process(env, later) is not None
    assert _data(env, later)["state"] == "review"


def test_a_workspace_with_the_setting_off_does_not_hold(env):
    env[1].ai.budgets.first_go = False
    _answer()
    request = _hand_in(env)
    assert _process(env, request) is not None
    assert _data(env, request)["state"] == "review"


def test_an_account_that_costs_nothing_waits_for_the_go_too(env):
    _price(env[1], 0.0)
    asked = []
    _answer(asked)
    request = _hand_in(env)
    assert _process(env, request) is None
    assert _data(env, request)["waiting"] == FIRST_GO and asked == []


def _run(store, **fields) -> None:
    data = {"provider": "made-up", "model": "m", "tier": "routine", "outcome": "ok", "started_at": NOW.isoformat()}
    with store.transaction() as tx:
        tx.create("run", {**data, **fields}, WriteContext(actor="engine", trust="trusted", op="test"))


def test_a_checked_account_doesnt_start_the_work_before_the_go(env):
    """Saving an account checks it with small calls, which are counted as runs: nothing the person handed in is sent."""
    _run(env[2], task=CHECK_TASK, tier=CHECK_TASK, request=None)
    asked = []
    _answer(asked)
    request = _hand_in(env)
    assert _process(env, request) is None
    assert _data(env, request)["waiting"] == FIRST_GO and asked == []


def test_one_item_started_alone_doesnt_start_the_rest(env):
    _answer()
    first, second = _hand_in(env), _hand_in(env, "The proofs arrive on the fifth. A different message.")
    _process(env, first)
    ctx = WriteContext(actor="pm", trust="trusted", op="test")
    with env[2].transaction() as tx:
        held = tx.get("request", first)
        tx.update("request", first, {"approval": "granted", "state": "queued"}, ctx, read_version=held.version)
    assert _process(env, first) is not None
    assert _process(env, second) is None and _data(env, second)["waiting"] == FIRST_GO
    assert not keep_earlier_go(env[0], env[2], env[1])  # nor at the next start of the app


def test_a_workspace_the_assistant_already_worked_in_goes_on_working(env):
    ws, cfg, store = env
    request = _hand_in(env)
    _run(store, task=CHECK_TASK, tier=CHECK_TASK, request=None)
    _run(store, task="notes", request=request, outcome="error")
    assert not keep_earlier_go(ws, store, cfg)
    _run(store, task="notes", request=request)
    assert keep_earlier_go(ws, store, cfg) and first_go_given(ws, cfg)
    _answer()
    assert _process(env, _hand_in(env, "The proofs arrive on the fifth. A different message.")) is not None


def test_the_per_run_limit_still_wins_over_the_first_go(env):
    _price(env[1], 5000.0)
    _answer()
    request = _hand_in(env)
    assert _process(env, request) is None
    held = _data(env, request)
    assert "per-run limit" in held["waiting"] and held["waiting"] != FIRST_GO
    assert held.get("approval") != "required"


def test_a_request_no_account_can_take_says_so_instead_of_waiting_for_a_go(tmp_path):
    ws = init_workspace(tmp_path / "fresh", git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path)
    request = hand_in(ws, store, note="file this", now=NOW).request
    assert process(ws, store, cfg, Router(cfg, store, env={}), request, now=NOW) is None
    waiting = store.read().get("request", request).data["waiting"]
    store.close()
    assert cfg.ai.budgets.first_go is True and waiting != FIRST_GO


@pytest.fixture
def api(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/", "storage.backups.automatic": False})
    cfg.ai.budgets.first_go = True
    _price(cfg, 2.0)  # a price that keeps a run under the per-run limit as the packet grows
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui")
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client, app.state.worker
    set_responder(None)


def test_the_go_route_starts_every_held_run_and_the_changes_say_which_wait(api):
    client, worker = api
    _answer()
    pasted = fixture_records(DEMO_B, "project")[0]["name"]
    for n in range(3):
        assert client.post("/api/handin", json={"note": "", "pasted": f"{NOTE} {pasted} {n}"}).status_code == 200
    worker.run_pending()
    changes = client.get("/api/changes").json()
    assert [c["first_go"] for c in changes] == [True, True, True]
    line = [x for x in client.get("/api/today/queue").json() if x["kind"] == "first_go"]
    assert len(line) == 1 and line[0]["count"] == 3 and line[0]["estimate_usd"] > 0
    started = client.post("/api/runs/first-go")
    assert started.status_code == 200 and started.json() == {"started": 3}
    worker.run_pending()
    after = client.get("/api/changes").json()
    assert {c["state"] for c in after} == {"review"} and not any(c["first_go"] for c in after)
    assert all(x["kind"] != "first_go" for x in client.get("/api/today/queue").json())
    assert client.post("/api/runs/first-go").json() == {"started": 0}


def test_work_held_for_the_first_go_says_it_waits_for_an_ai_account_while_only_the_stand_in_answers(env):
    from engine.ai.smoke import stand_in
    from engine.dispatcher import NO_ACCOUNT_WAITING, shown_waiting

    _answer()
    request = _hand_in(env)
    _process(env, request)
    held = _data(env, request)
    cfg = env[1]
    # The fixture's accounts are all the built-in stand-in: the row never says it waits for a Start that isn't offered.
    assert stand_in(cfg) and held["waiting"] == FIRST_GO
    assert shown_waiting(held, cfg) == NO_ACCOUNT_WAITING
    # With an account of the person's own the row says it waits for the Start.
    for provider in cfg.ai.providers.values():
        provider.adapter = "own-account"
    assert not stand_in(cfg)
    assert shown_waiting(held, cfg) == FIRST_GO
    # Work waiting on anything else keeps its own words.
    assert shown_waiting({**held, "waiting": "Waiting for the budget"}, cfg) == "Waiting for the budget"
