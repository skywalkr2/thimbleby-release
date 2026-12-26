"""An add-on that offers two services: each source reads through the sign-in that declares it, so an account that ran
out is signed in again at its own service (S-1430)."""

import pytest
import yaml
from fastapi.testclient import TestClient

from engine import sign_in as flow
from engine import sign_in_sources
from tests.test_plugin_api_0329 import reopen
from tests.test_sign_in_accounts import ALICE, AUTH, BOB, CODE, KEYS, N
from tests.test_today_panels_jobs import workspace

FIRST, SECOND = "p18/service", "p18/second"


def two_services(second_connector: str) -> str:
    more = (
        "    registrar.sign_in(\n"
        f'        "{SECOND}", label="The second service", authorize_url="{AUTH}/authorize", token_url="{AUTH}/token",\n'
        '        scopes=["read"], account=who,\n'
        f'        sources=[{{"connector": "{second_connector}", "label": "Your other inbox", "settings": {{}}}}],\n'
        "    )\n"
    )
    if second_connector != "p18/inbox":
        more += (
            f"    registrar.connector('{second_connector}', label='Other', settings=InboxSettings, poll=poll_inbox,"
            " reads='mail')\n"
        )
    return CODE.replace("    registrar.job(", more + "    registrar.job(")


@pytest.fixture
def open_app(tmp_path, monkeypatch):
    def make(second_connector: str):
        ws, cfg, store = workspace(tmp_path, two_services(second_connector))
        store.close()
        path = ws.root / "plugins" / "p18" / "plugin.yaml"
        manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
        connectors = sorted({"p18/inbox", second_connector})
        manifest["provides"]["sign_ins"] = [FIRST, SECOND]
        manifest["provides"]["connectors"] = connectors
        manifest["provides"]["connector_reads"] = dict.fromkeys(connectors, "mail")
        manifest["requires"] = {"network": [N["auth_host"]], "secrets": ["client-id"]}
        path.write_text(yaml.safe_dump(manifest), encoding="utf-8")
        watched = yaml.safe_load((ws.config_dir / "watch.yaml").read_text(encoding="utf-8")) or {"version": 1}
        watched["sources"] = [
            {"id": "one", "connector": "p18/inbox", "label": "One", "account": ALICE, "settings": {}},
            {"id": "two", "connector": second_connector, "label": "Two", "account": BOB, "settings": {}},
        ]
        (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump(watched), encoding="utf-8")
        cfg, store = reopen(ws, cfg)
        sign_ins = store.plugins.sign_ins()
        flow.keep(KEYS(ws), sign_ins[FIRST], {"access_token": "a", "expires_at": 9e12}, ALICE)
        flow.keep(KEYS(ws), sign_ins[SECOND], {"access_token": "b", "expires_at": 0}, BOB)
        return ws, cfg, store

    return make


@pytest.mark.parametrize("second_connector", ["p18/other", "p18/inbox"])
def test_the_second_services_account_that_ran_out_names_the_second_sign_in(open_app, second_connector):
    from api.app import create_app

    ws, cfg, store = open_app(second_connector)
    one, two = cfg.watch.sources
    assert sign_in_sources.account_state(ws, store, one) == "signed_in"
    assert sign_in_sources.account_state(ws, store, two) == "expired"
    store.close()
    c = TestClient(create_app(ws, cfg, "t", start_worker=False), follow_redirects=False)
    c.headers["Authorization"] = "Bearer t"
    api = cfg.server.base_path.rstrip("/") + "/api"
    for listed in ("watch", "watch/account-health"):
        rows = {r["id"]: r for r in c.get(f"{api}/{listed}").json()}
        assert (rows["one"]["sign_in"], rows["two"]["sign_in"]) == (FIRST, SECOND)
        assert rows["two"]["account_state"] == "expired"


def test_an_account_the_second_service_refused_is_not_said_to_be_refused_by_the_first(open_app, monkeypatch):
    """The same address at both services: a refusal at one says nothing about the other."""
    from api import sign_in_routes
    from api.app import create_app

    ws, cfg, store = open_app("p18/other")
    sign_ins = store.plugins.sign_ins()
    for name in (FIRST, SECOND):
        flow.keep(KEYS(ws), sign_ins[name], {"access_token": name, "expires_at": 9e12}, BOB)
    store.close()
    monkeypatch.setattr(sign_in_routes, "refused_accounts", lambda *_: {"two"})
    c = TestClient(create_app(ws, cfg, "t", start_worker=False), follow_redirects=False)
    c.headers["Authorization"] = "Bearer t"
    rows = c.get(cfg.server.base_path.rstrip("/") + "/api/sign-ins").json()
    states = {r["name"]: next(a["status"] for a in r["accounts"] if a["address"] == BOB) for r in rows}
    assert states == {FIRST: "signed_in", SECOND: "expired"}
