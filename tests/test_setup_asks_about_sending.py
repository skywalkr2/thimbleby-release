"""The setup's box "send mail and change calendar entries here, each time after your yes" (S-2735): the choice is kept
only once the account is known and the access was given, an account already signed in keeps the choice it has, and what
the person didn't allow on the service's page is named."""

from urllib.parse import parse_qs, urlsplit

import pytest

from engine.config import load_config
from tests.test_sign_in import landing
from tests.test_stop_acting import ACCOUNT, ID, asked_scopes, set_acting, sign_in, world

SERVICE = "p18/service"


@pytest.fixture
def app(tmp_path, monkeypatch):
    return world(tmp_path, monkeypatch, revoke="ok")


def start(c, api, **params):
    started = c.post(f"{api}/sign-ins/{SERVICE}/start", params=params)
    assert started.status_code == 200, started.text
    return started.json()


def come_back(c, api, url, **answer):
    state = parse_qs(urlsplit(url).query)["state"][0]
    back = landing(c.get(f"{api}/sign-ins/callback", params={"state": state, **answer}))
    return {k: v[0] for k, v in parse_qs(urlsplit(back).query).items()}


def kept(ws):
    return list(load_config(ws.config_dir, env={}).watch.acting)


def test_ticked_and_allowed_the_account_is_switched_on_with_one_sign_in(app):
    ws, c, api, _ = app
    url = start(c, api, acting=True, turn_on=True)["url"]
    assert asked_scopes(url) == {"read", "send"}
    assert kept(ws) == []  # nothing is kept before the account is known
    back = come_back(c, api, url, code="wide")
    assert back["sign_in"] == "done" and back["acting"] == "on" and "lacks" not in back
    assert kept(ws) == [ID]
    # Settings, You shows the box ticked at once, with nothing more to approve.
    account = next(a for a in c.get(f"{api}/acts/accounts").json()["accounts"] if a["id"] == ID)
    assert account["acting"] is True
    row = c.get(f"{api}/sign-ins").json()[0]["accounts"][0]
    assert row["acting"] is True and row["acting_missing"] == []


def test_left_off_it_asks_for_reading_only_and_keeps_no_choice(app):
    ws, c, api, _ = app
    url = start(c, api)["url"]
    assert asked_scopes(url) == {"read"}
    back = come_back(c, api, url, code="narrow")
    assert back["sign_in"] == "done" and "acting" not in back
    assert kept(ws) == []


def test_ticked_but_not_allowed_on_the_services_page_stays_off_and_names_what_is_missing(app):
    ws, c, api, _ = app
    back = come_back(c, api, start(c, api, acting=True, turn_on=True)["url"], code="narrow")
    assert back["sign_in"] == "done" and back["acting"] == "off" and back["lacks"] == "send"
    assert kept(ws) == []


def test_refusing_there_or_never_coming_back_leaves_it_off(app):
    ws, c, api, _ = app
    start(c, api, acting=True, turn_on=True)  # the service's page was closed
    back = come_back(c, api, start(c, api, acting=True, turn_on=True)["url"], error="access_denied")
    assert back["sign_in"] == "refused"
    assert kept(ws) == []


@pytest.mark.parametrize("choice", [[], [ID]])
def test_an_account_already_signed_in_keeps_the_choice_it_has(app, choice):
    ws, c, api, _ = app
    sign_in(c, api, "wide", True)
    set_acting(c, api, choice)
    back = come_back(c, api, start(c, api, acting=True, turn_on=True)["url"], code="wide")
    assert back["again"] == ACCOUNT and back["acting"] == "as_before"
    assert kept(ws) == choice


def test_a_sign_in_from_the_apps_window_gives_the_same_answer(app):
    ws, c, api, _ = app
    started = start(c, api, acting=True, turn_on=True, away_from_app=True)
    state = parse_qs(urlsplit(started["url"]).query)["state"][0]
    assert c.get(f"{api}/sign-ins/callback", params={"state": state, "code": "narrow"}).status_code == 200
    outcome = c.get(f"{api}/sign-ins/outcome/{started['ticket']}").json()
    assert outcome["outcome"] == "done" and outcome["acting"] == "off" and outcome["lacks"] == ["send"]


def test_the_switch_is_turned_on_only_by_the_setups_own_box(app):
    ws, c, api, _ = app
    back = come_back(c, api, start(c, api, acting=True)["url"], code="wide")
    assert "acting" not in back and kept(ws) == []


def test_signing_out_switches_sending_off_so_a_later_sign_in_only_reads_until_the_box_is_ticked(app):
    ws, c, api, _ = app
    come_back(c, api, start(c, api, acting=True, turn_on=True)["url"], code="wide")
    assert kept(ws) == [ID]
    assert c.delete(f"{api}/sign-ins/{SERVICE}").status_code == 200
    assert kept(ws) == []
    back = come_back(c, api, start(c, api)["url"], code="wide")
    assert back["sign_in"] == "done" and "acting" not in back and kept(ws) == []


def test_a_renewable_sign_in_the_service_does_not_name_is_never_said_to_be_missing():
    from types import SimpleNamespace

    from engine import sign_in as flow

    asked = SimpleNamespace(scopes=["Mail.Read", "offline_access"], acting_scopes=("Mail.Send", "offline_access"))
    assert flow.missing(asked, {"Mail.Read"}) == []
    assert flow.missing(asked, set()) == ["Mail.Read"]
    assert flow.missing_acting(asked, {"Mail.Read"}) == ["Mail.Send"]
