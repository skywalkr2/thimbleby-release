"""The command-line agent presets start with a limit that fits the program's own start-up (S-0816): an account made
from each of the four presets the way the Add account screen makes it holds exactly 240 seconds, and an account whose
saved limit differs keeps it when the settings are read again."""

from __future__ import annotations

import pytest
import yaml
from starlette.testclient import TestClient

from api.app import create_app
from engine.config import load_config
from engine.setup import known_endpoints
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

PRESET_LIMIT = 240


def agent_ids() -> list[str]:
    """The ids of the catalog's command-line agent presets: the entries that run a named program."""
    return [e["id"] for e in known_endpoints() if e["adapter"] == "cli-agent" and e["program"]]


@pytest.fixture
def workspace(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = load_config(ws.config_dir, env={})
    Store(ws.db_path, cfg=cfg).close()
    c = TestClient(create_app(ws, cfg, "t", start_worker=False), base_url=f"http://127.0.0.1:{cfg.server.port}")
    c.headers["Authorization"] = "Bearer t"
    return ws, c, cfg.server.base_path.rstrip("/") + "/api"


def add_account(c, api, name, kind_id):
    kind = next(e for e in known_endpoints() if e["id"] == kind_id)
    models = {} if kind["model_optional"] else {"m": kind["model_examples"][0]}
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    return c.post(
        f"{api}/ai/accounts",
        json={
            "name": name,
            "adapter": kind["adapter"],
            "endpoint": kind_id,
            "models": models,
            "fingerprint": fingerprint,
        },
    )


def test_an_account_made_from_each_of_the_four_agent_presets_holds_a_240_second_limit(workspace):
    ids = agent_ids()
    assert len(ids) == 4, ids  # a missing or an extra preset fails here, not by passing on the ones left
    ws, c, api = workspace
    for n, kind_id in enumerate(ids):
        name = f"agent-{n}"
        done = add_account(c, api, name, kind_id)
        assert done.status_code == 200, (kind_id, done.text)
        saved = load_config(ws.config_dir, env={}).ai.providers[name]
        assert saved.timeout_seconds == PRESET_LIMIT, kind_id


def test_an_account_with_its_own_saved_limit_keeps_it_when_the_settings_are_read_again(workspace):
    ws, c, api = workspace
    first, second = agent_ids()[:2]
    for name, kind_id in (("kept-a", first), ("kept-b", second)):
        assert add_account(c, api, name, kind_id).status_code == 200
    path = ws.config_dir / "ai.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["providers"]["kept-a"]["timeout_seconds"] = 90
    data["providers"]["kept-b"]["timeout_seconds"] = 600
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    providers = load_config(ws.config_dir, env={}).ai.providers
    assert (providers["kept-a"].timeout_seconds, providers["kept-b"].timeout_seconds) == (90, 600)
