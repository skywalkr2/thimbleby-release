"""Turning acting off for a signed-in account (S-0176): the service is asked to drop the wider access, the account's
tokens are forgotten so its sources wait with the usual line to sign in again, and a sign-in that asks only for the
reading access is started. A service with no way to be asked, or one that fails, is said so, never silent."""

from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

import engine.net
from engine import act_accounts
from engine import sign_in as flow
from tests.test_plugin_api_0329 import reopen
from tests.test_plugin_api_0336 import AUTH, N
from tests.test_sign_in import landing
from tests.test_today_panels_jobs import FIXTURE, workspace

ACCOUNT = "Pat at example"


def code_for(revoke_url: str | None) -> str:
    return FIXTURE.replace(
        "def register(registrar):\n",
        "def who(context):\n"
        f'    me = "{AUTH}/me"\n'
        '    answer = context.web.get(me, headers={"Authorization": "Bearer " + context.access_token("p18/service")})\n'
        '    return answer.json()["name"]\n\n'
        "def register(registrar):\n",
    ).replace(
        "    registrar.job(",
        "    registrar.sign_in(\n"
        f'        "p18/service", label="The service", authorize_url="{AUTH}/authorize", token_url="{AUTH}/token",\n'
        '        scopes=["read"], acting_scopes=["send"], account=who,\n'
        + (f'        revoke_url="{revoke_url}",\n' if revoke_url else "")
        + "    )\n"
        "    registrar.job(",
    )


def world(tmp_path, monkeypatch, *, revoke: str | None):
    """A workspace whose add-on signs in to a fake service. `revoke` is how it answers a request to withdraw access:
    `ok`, `down` (an outage) or `none` (the sign-in declares no revoke address)."""
    ws, cfg, store = workspace(tmp_path, code_for(f"{AUTH}/revoke" if revoke != "none" else None))
    store.close()
    path = ws.root / "plugins" / "p18" / "plugin.yaml"
    manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
    manifest["provides"]["sign_ins"] = ["p18/service"]
    manifest["requires"] = {"network": [N["auth_host"]], "secrets": ["client-id"]}
    path.write_text(yaml.safe_dump(manifest), encoding="utf-8")
    settings = yaml.safe_load((ws.config_dir / "workspace.yaml").read_text(encoding="utf-8"))
    settings["plugins"]["secrets"] = {"p18": {"client-id": "env:P18_CLIENT_ID"}}
    (ws.config_dir / "workspace.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    monkeypatch.setenv("P18_CLIENT_ID", "app-123")
    asked = []

    def service(request):
        route = urlsplit(str(request.url)).path
        form = parse_qs(request.content.decode()) if request.method == "POST" else {}
        asked.append((route, form))
        if route == "/me":
            return httpx.Response(200, json={"name": ACCOUNT})
        if route == "/revoke":
            return httpx.Response(503) if revoke == "down" else httpx.Response(200)
        if form.get("grant_type") == ["authorization_code"]:
            scope = "read send" if form["code"] == ["wide"] else "read"
            return httpx.Response(
                200, json={"access_token": "first", "expires_in": 3600, "refresh_token": "r1", "scope": scope}
            )
        return httpx.Response(400, json={"error": "invalid_grant"})

    monkeypatch.setattr(engine.net, "TRANSPORT", httpx.MockTransport(service))
    cfg, store = reopen(ws, cfg)
    from api.app import create_app

    c = TestClient(create_app(ws, cfg, "t", start_worker=False), follow_redirects=False)
    c.headers["Authorization"] = "Bearer t"
    store.close()
    return ws, c, cfg.server.base_path.rstrip("/") + "/api", asked


def sign_in(c, api, code, acting):
    url = c.post(f"{api}/sign-ins/p18/service/start", params={"acting": acting}).json()["url"]
    state = parse_qs(urlsplit(url).query)["state"][0]
    assert "sign_in=done" in landing(c.get(f"{api}/sign-ins/callback", params={"state": state, "code": code}))


ID = act_accounts.account_id("p18/service", ACCOUNT)


def set_acting(c, api, accounts):
    """Change `watch.acting` the way the Settings screen does: read the settings, then save the new list."""
    held = c.get(f"{api}/settings").json()
    saved = c.post(
        f"{api}/settings", json={"changes": {"watch.acting": accounts}, "reset": [], "fingerprint": held["fingerprint"]}
    )
    assert saved.status_code == 200, saved.text


def acting_off(c, api):
    set_acting(c, api, [])


def asked_scopes(url: str) -> set[str]:
    return set(parse_qs(urlsplit(url).query)["scope"][0].split())


def test_turning_acting_off_revokes_the_token_and_starts_a_sign_in_for_reading_only(tmp_path, monkeypatch):
    ws, c, api, asked = world(tmp_path, monkeypatch, revoke="ok")
    sign_in(c, api, "wide", True)
    set_acting(c, api, [ID])
    acting_off(c, api)
    row = c.get(f"{api}/sign-ins").json()[0]
    assert row["can_act"] and row["accounts"][0]["address"] == ACCOUNT
    done = c.post(f"{api}/sign-ins/p18/service/stop-acting", params={"account": ID})
    assert done.status_code == 200, done.text
    body = done.json()
    revoked = next(form for route, form in asked if route == "/revoke")
    assert revoked["token"] == ["r1"] and revoked["token_type_hint"] == ["refresh_token"]
    assert body["revoke"] == "withdrawn"
    assert asked_scopes(body["url"]) == {"read"}  # the reading scopes only: not `send`
    assert c.get(f"{api}/sign-ins").json()[0]["status"] == "signed_out"  # the wider tokens are gone until the sign-in
    # Finishing the new sign-in leaves only the reading access, with nothing left to drop.
    state = parse_qs(urlsplit(body["url"]).query)["state"][0]
    assert "sign_in=done" in landing(c.get(f"{api}/sign-ins/callback", params={"state": state, "code": "narrow"}))
    again = c.post(f"{api}/sign-ins/p18/service/stop-acting", params={"account": ID}).json()
    assert again == {"revoke": "reading_only", "url": None, "ticket": None}


def test_the_account_waits_with_the_usual_line_until_the_new_sign_in_is_finished(tmp_path, monkeypatch):
    ws, c, api, _ = world(tmp_path, monkeypatch, revoke="ok")
    sign_in(c, api, "wide", True)
    set_acting(c, api, [ID])
    acting_off(c, api)
    c.post(f"{api}/sign-ins/p18/service/stop-acting", params={"account": ID})
    from engine.config import load_config
    from engine.storage import Store

    cfg = load_config(ws.config_dir, env={})
    store = Store(ws.db_path, cfg=cfg)
    try:
        with pytest.raises(flow.SignInError) as waiting:
            flow.choose(flow_keys(ws), store.plugins.sign_ins()["p18/service"], ACCOUNT)
        assert ACCOUNT in str(waiting.value) and "Sign in again" in str(waiting.value)
    finally:
        store.close()


def flow_keys(ws):
    from engine.legacy_names import private_dir

    return private_dir(ws.root) / "keys" / "p18"


def test_a_service_with_no_revoke_address_says_it_keeps_the_wider_access(tmp_path, monkeypatch):
    ws, c, api, asked = world(tmp_path, monkeypatch, revoke="none")
    sign_in(c, api, "wide", True)
    set_acting(c, api, [ID])
    acting_off(c, api)
    body = c.post(f"{api}/sign-ins/p18/service/stop-acting", params={"account": ID}).json()
    assert body["revoke"] == "unsupported" and asked_scopes(body["url"]) == {"read"}
    assert not any(route == "/revoke" for route, _ in asked)


def test_a_revoke_that_fails_is_said_and_the_account_still_signs_in_for_reading_only(tmp_path, monkeypatch):
    ws, c, api, _ = world(tmp_path, monkeypatch, revoke="down")
    sign_in(c, api, "wide", True)
    set_acting(c, api, [ID])
    acting_off(c, api)
    body = c.post(f"{api}/sign-ins/p18/service/stop-acting", params={"account": ID}).json()
    assert body["revoke"] == "failed" and asked_scopes(body["url"]) == {"read"}


def test_an_account_that_is_not_signed_in_or_is_another_sign_ins_is_refused(tmp_path, monkeypatch):
    ws, c, api, _ = world(tmp_path, monkeypatch, revoke="ok")
    sign_in(c, api, "wide", True)
    set_acting(c, api, [ID])
    acting_off(c, api)
    other = act_accounts.account_id("p18/service", "nobody@example.com")
    assert c.post(f"{api}/sign-ins/p18/service/stop-acting", params={"account": other}).status_code == 404
    mine = act_accounts.account_id("mailbox", "x")
    assert c.post(f"{api}/sign-ins/p18/service/stop-acting", params={"account": mine}).status_code == 409


def test_a_call_while_acting_is_still_on_is_refused_and_touches_nothing(tmp_path, monkeypatch):
    ws, c, api, asked = world(tmp_path, monkeypatch, revoke="ok")
    sign_in(c, api, "wide", True)
    set_acting(c, api, [ID])
    refused = c.post(f"{api}/sign-ins/p18/service/stop-acting", params={"account": ID})
    assert refused.status_code == 409 and "still on" in refused.json()["detail"]
    assert not any(route == "/revoke" for route, _ in asked)
    assert c.get(f"{api}/sign-ins").json()[0]["status"] == "signed_in"  # the tokens stay
    acting_off(c, api)
    assert c.post(f"{api}/sign-ins/p18/service/stop-acting", params={"account": ID}).status_code == 200


def test_the_sign_in_view_shows_acting_as_the_settings_say_now_with_no_restart(tmp_path, monkeypatch):
    ws, c, api, _ = world(tmp_path, monkeypatch, revoke="ok")
    sign_in(c, api, "wide", True)
    set_acting(c, api, [ID])
    assert c.get(f"{api}/sign-ins").json()[0]["accounts"][0]["acting"] is True
    acting_off(c, api)
    assert c.get(f"{api}/sign-ins").json()[0]["accounts"][0]["acting"] is False
    set_acting(c, api, [ID])
    assert c.get(f"{api}/sign-ins").json()[0]["accounts"][0]["acting"] is True


def test_the_sign_in_view_reads_the_saved_files_even_before_the_running_settings_take_them_in(tmp_path, monkeypatch):
    ws, c, api, _ = world(tmp_path, monkeypatch, revoke="ok")
    sign_in(c, api, "wide", True)
    path = ws.config_dir / "watch.yaml"
    held = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    held["acting"] = [ID]
    path.write_text(yaml.safe_dump(held), encoding="utf-8")
    assert c.get(f"{api}/sign-ins").json()[0]["accounts"][0]["acting"] is True
    held["acting"] = []
    path.write_text(yaml.safe_dump(held), encoding="utf-8")
    assert c.get(f"{api}/sign-ins").json()[0]["accounts"][0]["acting"] is False


def test_signing_an_acting_account_in_again_asks_for_the_acting_access_while_acting_is_on(tmp_path, monkeypatch):
    """Re-check 5, item 7: "Sign in again" starts with acting off and names the account; an account whose tokens carry
    acting, with acting still on for it, is asked for the acting scopes too, so approved sends keep working. With acting
    turned off, the same start asks for reading only."""
    ws, c, api, asked = world(tmp_path, monkeypatch, revoke="ok")
    sign_in(c, api, "wide", True)
    set_acting(c, api, [ID])
    again = c.post(f"{api}/sign-ins/p18/service/start", params={"account": ACCOUNT})
    assert again.status_code == 200, again.text
    assert asked_scopes(again.json()["url"]) == {"read", "send"}
    state = parse_qs(urlsplit(again.json()["url"]).query)["state"][0]
    assert "sign_in=done" in landing(c.get(f"{api}/sign-ins/callback", params={"state": state, "code": "wide"}))
    (account,) = flow.list_accounts(ws.root / ".thimbleby" / "keys" / "p18", flow_sign_in())
    assert account.tokens.get("acting") is True
    acting_off(c, api)
    reading = c.post(f"{api}/sign-ins/p18/service/start", params={"account": ACCOUNT})
    assert asked_scopes(reading.json()["url"]) == {"read"}


def flow_sign_in():
    return flow.SignIn(
        "p18",
        "p18/service",
        "The service",
        f"{AUTH}/authorize",
        f"{AUTH}/token",
        ("read",),
        "client-id",
        acting_scopes=("send",),
    )
