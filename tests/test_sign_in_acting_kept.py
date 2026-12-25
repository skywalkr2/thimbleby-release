"""Signing in again keeps "send for me" (S-1807), a narrower grant keeps renewing what was granted (S-1808), and only
an answer that says the grant is gone ends a sign-in (S-1809)."""

from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

import engine.net
from engine import sign_in as flow
from engine.connectors import ConnectorError
from engine.net import WebClient
from tests.test_plugin_api_0336 import N
from tests.test_sign_in import landing
from tests.test_stop_acting import ACCOUNT, ID, asked_scopes, flow_keys, flow_sign_in, set_acting, sign_in, world


def finish(c, api, url, code):
    state = parse_qs(urlsplit(url).query)["state"][0]
    assert "sign_in=done" in landing(c.get(f"{api}/sign-ins/callback", params={"state": state, "code": code}))


def again(c, api, account=ACCOUNT):
    """The start a "Sign in again" button makes: with the address, as every button that acts on one account does."""
    started = c.post(f"{api}/sign-ins/p18/service/start", params={"account": account} if account else {})
    assert started.status_code == 200, started.text
    return started.json()["url"]


def tokens_of(ws):
    (account,) = flow.list_accounts(flow_keys(ws), flow_sign_in())
    return account.tokens


def row_of(c, api):
    return c.get(f"{api}/sign-ins").json()[0]["accounts"][0]


# ---- S-1807: Sign in again asks the acting access whenever acting is on for the named account -----------------------


def test_scenario_a_after_a_sign_in_again_that_named_no_account_the_row_button_brings_sending_back(
    tmp_path, monkeypatch
):
    ws, c, api, _ = world(tmp_path, monkeypatch, revoke="ok")
    sign_in(c, api, "wide", True)
    set_acting(c, api, [ID])
    # An older start with no account asks reading only, and the kept tokens lose the acting flag.
    finish(c, api, again(c, api, account=None), "narrow")
    assert not tokens_of(ws).get("acting")
    assert row_of(c, api)["acting_missing"] == ["send"]
    # The row's button names the account: it asks for sending again, and finishing it brings sending back.
    url = again(c, api)
    assert asked_scopes(url) == {"read", "send"}
    finish(c, api, url, "wide")
    assert tokens_of(ws).get("acting") is True and row_of(c, api)["acting_missing"] == []


def test_scenario_b_after_a_withdrawn_sign_in_signing_in_again_asks_for_sending_too(tmp_path, monkeypatch):
    ws, c, api, _ = world(tmp_path, monkeypatch, revoke="ok")
    sign_in(c, api, "wide", True)
    set_acting(c, api, [ID])
    flow.keep(flow_keys(ws), flow_sign_in(), {**tokens_of(ws), "expires_at": 0})
    web = WebClient([N["auth_host"]])
    try:
        with pytest.raises(flow.SignInError) as withdrawn:
            flow.access_token(flow_keys(ws), flow_sign_in(), web, "app-123", None, account=ACCOUNT)
    finally:
        web.close()
    assert withdrawn.value.refused
    assert asked_scopes(again(c, api)) == {"read", "send"}
    # The same when the withdrawn account's tokens are gone altogether.
    flow.forget(flow_keys(ws), flow_sign_in())
    assert asked_scopes(again(c, api)) == {"read", "send"}


def test_scenario_c_acting_switched_on_and_its_consent_left_unfinished_signing_in_again_asks_for_sending(
    tmp_path, monkeypatch
):
    ws, c, api, _ = world(tmp_path, monkeypatch, revoke="ok")
    sign_in(c, api, "narrow", False)
    set_acting(c, api, [ID])
    # The switch's own sign-in was started and its window closed, unfinished.
    c.post(f"{api}/sign-ins/p18/service/start", params={"acting": True, "account": ACCOUNT})
    assert row_of(c, api)["acting"] is True and row_of(c, api)["acting_missing"] == ["send"]
    url = again(c, api)
    assert asked_scopes(url) == {"read", "send"}
    finish(c, api, url, "wide")
    assert row_of(c, api)["acting_missing"] == []


def test_with_acting_off_signing_in_again_asks_for_reading_only(tmp_path, monkeypatch):
    ws, c, api, _ = world(tmp_path, monkeypatch, revoke="ok")
    sign_in(c, api, "wide", True)
    assert asked_scopes(again(c, api)) == {"read"}


# ---- S-1808: a narrower grant keeps renewing what was granted ------------------------------------------------------


def narrowing_service(monkeypatch, asked):
    """A token endpoint that grants "read" to any sign-in and, as RFC 6749 section 6 allows, refuses a renewal that asks
    wider than what was granted."""

    def service(request):
        form = parse_qs(request.content.decode()) if request.method == "POST" else {}
        route = urlsplit(str(request.url)).path
        if route == "/me":
            return httpx.Response(200, json={"name": ACCOUNT})
        if form.get("grant_type") == ["authorization_code"]:
            return httpx.Response(
                200, json={"access_token": "first", "expires_in": 3600, "refresh_token": "r1", "scope": "read"}
            )
        if form.get("grant_type") == ["refresh_token"]:
            asked.append(form["scope"][0])
            if set(form["scope"][0].split()) - {"read"}:
                return httpx.Response(400, json={"error": "invalid_scope"})
            return httpx.Response(200, json={"access_token": "renewed", "expires_in": 3600, "scope": "read"})
        return httpx.Response(404)

    monkeypatch.setattr(engine.net, "TRANSPORT", httpx.MockTransport(service))


def renew(ws):
    flow.keep(flow_keys(ws), flow_sign_in(), {**tokens_of(ws), "expires_at": 0})
    web = WebClient([N["auth_host"]])
    try:
        return flow.access_token(flow_keys(ws), flow_sign_in(), web, "app-123", None, account=ACCOUNT)
    finally:
        web.close()


def test_a_grant_narrowed_to_reading_keeps_renewing_reading_and_the_row_says_sending_needs_a_sign_in(
    tmp_path, monkeypatch
):
    ws, c, api, _ = world(tmp_path, monkeypatch, revoke="ok")
    renewals = []
    narrowing_service(monkeypatch, renewals)
    sign_in(c, api, "wide", True)
    set_acting(c, api, [ID])
    url = again(c, api)
    assert asked_scopes(url) == {"read", "send"}
    finish(c, api, url, "any")  # the service grants reading only
    assert tokens_of(ws)["scope"] == "read" and tokens_of(ws).get("acting") is True
    for _ in range(3):
        assert renew(ws) == "renewed"
    assert renewals == ["read", "read", "read"]
    assert not tokens_of(ws).get("refused") and c.get(f"{api}/sign-ins").json()[0]["status"] == "signed_in"
    assert row_of(c, api)["acting_missing"] == ["send"]


def test_a_renewal_of_a_full_grant_still_asks_for_sending():
    sign_in_ = flow_sign_in()
    assert flow.renewal_scopes(sign_in_, {"acting": True, "scope": "read send"}) == ["read", "send"]
    assert flow.renewal_scopes(sign_in_, {"acting": True}) == ["read", "send"]  # the service never said: all asked
    assert flow.renewal_scopes(sign_in_, {"acting": True, "scope": "https" + "://svc.example.com/read"}) == ["read"]
    assert flow.renewal_scopes(sign_in_, {"scope": "read send"}) == ["read"]


# ---- S-1809: only a grant that is gone ends a sign-in ----------------------------------------------------------------


def one_answer(tmp_path, monkeypatch, answer):
    """A kept, expired sign-in, renewed once against a service that gives `answer`, then once against one that works.
    Returns what the first renewal raised and the tokens kept after it."""
    keys = tmp_path / "keys"
    sign_in_ = flow_sign_in()
    flow.keep(
        keys,
        sign_in_,
        {"access_token": "old", "expires_at": 0, "refresh_token": "r1", "scope": "read", "client_id": "app-123"},
        ACCOUNT,
    )
    replies = [answer, httpx.Response(200, json={"access_token": "renewed", "expires_in": 3600})]
    calls = []

    def service(request):
        calls.append(request)
        return replies.pop(0) if replies else httpx.Response(200, json={"access_token": "renewed"})

    monkeypatch.setattr(engine.net, "TRANSPORT", httpx.MockTransport(service))

    def renew_once():
        web = WebClient([N["auth_host"]])
        try:
            return flow.access_token(keys, sign_in_, web, "app-123", None, account=ACCOUNT)
        finally:
            web.close()

    with pytest.raises((ConnectorError, flow.SignInError)) as raised:
        renew_once()
    kept = flow.kept(keys, sign_in_, ACCOUNT)
    later = None if kept.get("refused") else renew_once()
    return raised.value, kept, later, len(calls)


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(400, json={"error": "temporarily_unavailable"}),
        httpx.Response(400, json={"error": "invalid_scope"}),
        httpx.Response(400, json={}),
        httpx.Response(403, json={"error": "access_denied"}),
        httpx.Response(401, json={"error": "invalid_token"}),
        httpx.Response(200, text="<html>not a token</html>"),
        httpx.Response(200, json={"token_type": "bearer"}),
        httpx.Response(500),
    ],
    ids=[
        "400-temporarily-unavailable",
        "400-invalid-scope",
        "400-no-code",
        "403",
        "401-other",
        "200-page",
        "200-empty",
        "500",
    ],
)
def test_any_other_failed_renewal_is_an_outage_and_the_next_read_renews(tmp_path, monkeypatch, answer):
    raised, kept, later, calls = one_answer(tmp_path, monkeypatch, answer)
    assert isinstance(raised, ConnectorError) and raised.kind == "outage", raised
    assert not kept.get("refused") and kept["refresh_token"] == "r1"
    assert later == "renewed" and calls == 2


def test_a_throttled_renewal_waits_and_the_next_read_renews(tmp_path, monkeypatch):
    raised, kept, later, _ = one_answer(tmp_path, monkeypatch, httpx.Response(429, headers={"Retry-After": "5"}))
    assert isinstance(raised, ConnectorError) and raised.kind == "throttled"
    assert not kept.get("refused") and later == "renewed"


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(400, json={"error": "invalid_grant"}),
        httpx.Response(400, json={"error": "invalid_client"}),
        httpx.Response(401, json={"error": "invalid_client"}),
        httpx.Response(400, json={"error": "unauthorized_client"}),
        httpx.Response(400, json={"error": "interaction_required"}),
        httpx.Response(400, json={"error": "consent_required"}),
        httpx.Response(400, json={"error": "login_required"}),
    ],
    ids=[
        "invalid-grant",
        "invalid-client",
        "401-invalid-client",
        "unauthorized-client",
        "interaction-required",
        "consent-required",
        "login-required",
    ],
)
def test_a_grant_the_service_says_is_gone_ends_the_sign_in_and_it_is_not_asked_again(tmp_path, monkeypatch, answer):
    raised, kept, later, calls = one_answer(tmp_path, monkeypatch, answer)
    assert isinstance(raised, flow.SignInError) and raised.refused and "Sign in again" in str(raised)
    assert kept.get("refused") is True and later is None and calls == 1
    assert flow.account_status(flow.Account("k", ACCOUNT, kept)) == "expired"


# ---- S-1963: a renewal refused for long is put to the person --------------------------------------------------------


def refused_day(tmp_path, monkeypatch, answers, minutes=15):
    """Renews one kept sign-in every `minutes`, the service giving `answers` in turn. Returns what each try raised (or
    the token it got) and the tokens kept at the end."""
    keys, sign_in_, replies = tmp_path / "keys", flow_sign_in(), list(answers)
    first = {"access_token": "old", "expires_at": 0, "refresh_token": "r1", "scope": "read", "client_id": "app-123"}
    flow.keep(keys, sign_in_, first, ACCOUNT)
    monkeypatch.setattr(engine.net, "TRANSPORT", httpx.MockTransport(lambda request: replies.pop(0)))
    web, seen = WebClient([N["auth_host"]]), []
    try:
        for turn in range(len(answers)):
            flow.keep(keys, sign_in_, {**flow.kept(keys, sign_in_, ACCOUNT), "expires_at": 0}, ACCOUNT)
            at = 1_800_000_000 + turn * minutes * 60
            try:
                seen.append(flow.access_token(keys, sign_in_, web, "app-123", None, now=at, account=ACCOUNT))
            except (ConnectorError, flow.SignInError) as err:
                seen.append(err)
            if isinstance(seen[-1], flow.SignInError):
                break
    finally:
        web.close()
    return seen, flow.kept(keys, sign_in_, ACCOUNT)


def refusal(code="admin_policy_enforced"):
    return httpx.Response(400, json={"error": code})


def test_a_renewal_refused_by_name_for_most_of_an_hour_asks_the_person_to_sign_in_again(tmp_path, monkeypatch):
    seen, kept = refused_day(tmp_path, monkeypatch, [refusal() for _ in range(10)])
    assert [type(s) for s in seen] == [ConnectorError] * 3 + [flow.SignInError]
    assert seen[-1].refused and "Sign in again" in str(seen[-1])
    assert flow.account_status(flow.Account("k", ACCOUNT, kept)) == "expired"


def test_refusals_close_together_or_broken_by_a_renewal_never_end_a_sign_in(tmp_path, monkeypatch):
    seen, kept = refused_day(tmp_path, monkeypatch, [refusal() for _ in range(10)], minutes=1)
    assert all(isinstance(s, ConnectorError) for s in seen) and not kept.get("refused")
    works = httpx.Response(200, json={"access_token": "renewed", "refresh_token": "r2", "expires_in": 3600})
    turns = [refusal(), refusal(), refusal(), works, refusal(), refusal(), refusal()]
    seen, kept = refused_day(tmp_path / "2", monkeypatch, turns)
    assert seen[3] == "renewed" and not kept.get("refused")


@pytest.mark.parametrize(
    "answer",
    [
        lambda: httpx.Response(400, json={"error": "temporarily_unavailable"}),
        lambda: httpx.Response(403, text="<html>Sign in to this network</html>"),
        lambda: httpx.Response(503, json={"error": "invalid_request"}),
    ],
    ids=["busy", "a-page-in-the-way", "failing"],
)
def test_a_service_that_fails_all_day_never_ends_a_sign_in(tmp_path, monkeypatch, answer):
    seen, kept = refused_day(tmp_path, monkeypatch, [answer() for _ in range(40)])
    assert all(isinstance(s, ConnectorError) for s in seen) and not kept.get("refused")


# ---- S-1964: a granted scope is known however the service writes it --------------------------------------------------


@pytest.mark.parametrize("scope", ["READ SEND", "Read,Send", "read, send", ["read", "send"], "something else"])
def test_a_renewal_keeps_asking_for_sending_however_the_service_writes_the_scopes(scope):
    assert flow.renewal_scopes(flow_sign_in(), {"acting": True, "scope": scope}) == ["read", "send"]


def test_a_short_scope_name_counts_for_the_full_address_the_add_on_declares_and_another_resource_doesnt():
    base = "https" + "://svc.example.com/"
    sign_in_ = replace(flow_sign_in(), scopes=(f"{base}Mail.Read",), acting_scopes=(f"{base}Mail.Send",))
    assert flow.missing_acting(sign_in_, {"mail.read", "mail.send"}) == []
    assert flow.missing_acting(sign_in_, {"mail.read"}) == [f"{base}Mail.Send"]
    other = "https" + "://other.example.com/Mail.Send"
    assert flow.missing_acting(sign_in_, {f"{base}Mail.Read", other}) == [f"{base}Mail.Send"]
