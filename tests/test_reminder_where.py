"""What `GET /api/reminders/where` says is missing (design 6.12): each form has its own reason, and the accounts a
switch would help are only those that could carry it. Names, ids and addresses are made up."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import act_accounts, reminder_content
from engine.act_accounts import MAILBOX, AccountInfo
from engine.config.schema import WatchSource
from engine.workspace import init_workspace

TOKEN = "t"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def app_env(tmp_path):
    ws = init_workspace(tmp_path / "ws", git=False, you="Sam Fictional")
    cfg = ws.config(env={"TZ": "UTC"})
    with TestClient(create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)) as client:

        def where() -> dict:
            answer = client.get("/api/reminders/where", headers=AUTH)
            assert answer.status_code == 200, answer.text
            return answer.json()

        yield cfg, where


def signed_in(monkeypatch, acting: dict[str, bool], carries: dict[str, set[str]]) -> None:
    """Stands in for signed-in accounts: which are switched on to act, and the forms each one's add-on carries."""
    monkeypatch.setattr(act_accounts, "known", lambda store, cfg: [AccountInfo(a, a, on) for a, on in acting.items()])
    monkeypatch.setattr(
        reminder_content, "channel_for", lambda plugins, a, form: "x" if form in carries.get(a, set()) else None
    )


def test_with_nothing_connected_each_form_says_no_account(app_env):
    _, where = app_env
    found = where()
    assert found["missing"] == {"mail": "no_account", "calendar": "no_account"}
    assert found["switch_on"] == []


def test_a_mailbox_that_may_not_act_is_a_switch_for_mail_and_never_for_the_calendar(app_env):
    cfg, where = app_env
    cfg.watch.sources.append(WatchSource(id="inbox", connector=MAILBOX, label="Work mail"))
    found = where()
    assert found["missing"] == {"mail": "acting_off", "calendar": "no_account"}
    assert [(a["label"], a["mail"], a["calendar"]) for a in found["switch_on"]] == [("Work mail", True, False)]
    # Switched on, the mail form is carried and the calendar's reason stays its own.
    cfg.watch.acting.append(found["switch_on"][0]["id"])
    found = where()
    assert found["missing"] == {"calendar": "no_account"}
    assert found["switch_on"] == [] and [a["label"] for a in found["accounts"]] == ["Work mail"]


def test_an_account_that_could_make_an_entry_is_offered_though_another_already_acts(app_env, monkeypatch):
    _, where = app_env
    signed_in(
        monkeypatch, {"mailbox:a": True, "mail:b": False}, {"mailbox:a": {"mail"}, "mail:b": {"mail", "calendar"}}
    )
    found = where()
    assert found["missing"] == {"calendar": "acting_off"}
    assert [a["id"] for a in found["switch_on"]] == ["mail:b"]


def test_accounts_whose_add_on_carries_neither_form_are_never_offered_a_switch(app_env, monkeypatch):
    _, where = app_env
    signed_in(monkeypatch, {"mail:b": False}, {})
    found = where()
    assert found["missing"] == {"mail": "no_channel", "calendar": "no_channel"}
    assert found["switch_on"] == [] and found["accounts"] == []
