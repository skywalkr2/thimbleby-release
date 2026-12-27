"""A command-line agent is asked once whether it is on a subscription or a pay-per-use key (design 6.16, S-1124):
until the person answers, its runs count as money toward the spending limits."""

from engine.ai import spending
from engine.ai.pricing import is_flat
from engine.ai.router import _SYSTEM
from tests.test_ai import NOW, cfg, store  # noqa: F401
from tests.test_spending_boundary import limits

RUN = {
    "provider": "main",
    "cost_usd": 0.5,
    "cost_basis": "estimated",
    "started_at": NOW.isoformat(),
    "task": "notes",
    "model": "m",
    "tier": "fast",
    "outcome": "ok",
}


def as_agent(cfg, flat_rate=None):  # noqa: F811
    cfg.ai.providers["main"].adapter = "cli-agent"
    cfg.ai.providers["main"].flat_rate = flat_rate
    return cfg


def test_an_unanswered_command_line_agents_run_counts_toward_the_limits(cfg, store):  # noqa: F811
    cfg = limits(as_agent(cfg))
    assert not is_flat(cfg, "main")
    spending.settle(store, None, spending.flat_apart(cfg, dict(RUN)), _SYSTEM)
    assert spending.totals(store, cfg, NOW)[0] == 0.5


def test_an_agent_on_a_subscription_counts_nothing_and_one_on_a_key_counts_money(cfg, store):  # noqa: F811
    assert is_flat(as_agent(cfg, True), "main")
    assert spending.flat_apart(cfg, dict(RUN))["cost_usd"] is None
    assert not is_flat(as_agent(cfg, False), "main")
    assert spending.flat_apart(cfg, dict(RUN))["cost_usd"] == 0.5


def test_a_server_on_this_computer_and_the_stand_in_stay_flat(cfg):  # noqa: F811
    cfg.ai.providers["main"].adapter = "stub"
    assert is_flat(cfg, "main")


def test_adding_an_agent_keeps_the_answer_and_its_row_says_what_it_is(tmp_path):
    from fastapi.testclient import TestClient

    from api.app import create_app
    from engine.config.loader import load_config
    from engine.setup import known_endpoints
    from engine.storage.store import Store
    from engine.workspace import init_workspace
    from tests.conftest import DEMO_B

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    loaded = load_config(ws.config_dir, env={})
    Store(ws.db_path, cfg=loaded).close()
    c = TestClient(create_app(ws, loaded, "t", start_worker=False), base_url=f"http://127.0.0.1:{loaded.server.port}")
    c.headers["Authorization"] = "Bearer t"
    api = loaded.server.base_path.rstrip("/") + "/api"
    kind = next(e for e in known_endpoints() if e["adapter"] == "cli-agent" and e["program"])
    for name, answer in (("on-plan", True), ("on-key", False), ("unanswered", None)):
        models = {} if kind["model_optional"] else {"m": kind["model_examples"][0]}
        body = {"name": name, "adapter": kind["adapter"], "endpoint": kind["id"], "models": models}
        if answer is not None:
            body["flat_rate"] = answer
        body["fingerprint"] = c.get(f"{api}/settings").json()["fingerprint"]
        assert c.post(f"{api}/ai/accounts", json=body).status_code == 200
    rows = {r["name"]: r for r in c.get(f"{api}/ai/accounts").json()}
    assert [rows[n]["flat_rate"] for n in ("on-plan", "on-key", "unanswered")] == [True, False, None]
    assert rows["on-plan"]["price"]["kind"] == "included"
    assert rows["on-key"]["price"]["kind"] != "included" and rows["unanswered"]["price"]["kind"] != "included"
