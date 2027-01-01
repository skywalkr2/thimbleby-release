"""An Archive refused for want of a folder: the refusal is marked, the person picks one of the mailbox's folders where
it was refused, and that pick is kept for the mailbox and files the message. Nothing is filed before the pick."""

from __future__ import annotations

import imaplib

import pytest
import yaml
from fastapi.testclient import TestClient

from api.app import create_app
from engine.config.current import load_config_now
from engine.workspace import init_workspace
from tests.test_act_draft_api import ACCOUNT, MAILBOX, message
from tests.test_mailbox_channel import LISTING, ME, servers, uid_commands  # noqa: F401  (the stand-in servers)
from tests.test_marked_passwords import keep

TOKEN = "t" * 43
NO_ARCHIVE = [line for line in LISTING if b"\\Archive" not in line]


@pytest.fixture
def client(tmp_path, demo, servers):  # noqa: F811
    ws = init_workspace(tmp_path / "ws", template=demo, git=False)
    path = ws.config_dir / "watch.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    settings = {"host": "imap.example.com", "user": ME, "password": "env:MAIL_PASSWORD"}
    data["sources"].append({"id": MAILBOX, "connector": "mailbox", "label": "Work mail", "settings": settings})
    data["acting"] = [ACCOUNT]
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    cfg = ws.config(env={}, flags={"server.base_path": "/", "storage.backups.automatic": False})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui")
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as c:
        c.ws, c.store, c.mail = ws, app.state.store, servers[1]
        c.mail.listing = NO_ARCHIVE
        yield c


def refused(client, key: str = "thread") -> dict:
    """An Archive of one message, said yes to and refused; the act as the screen reads it then."""
    client.mail.put("INBOX", f"<{key}@example.com>")
    drafted = client.post("/api/acts", json={"kind": "mailbox", "action": "archive", "about": [message(client, key)]})
    assert drafted.status_code == 200, drafted.text
    act = drafted.json()
    body = {"fingerprint": act["fingerprint"], "acknowledged": []}
    assert client.post(f"/api/acts/{act['id']}/send", json=body).json()["status"] == "failed"
    return client.get(f"/api/acts/{act['id']}").json()


def pick(client, act: dict, folder: str):
    body = {"folder": folder, "fingerprint": act["fingerprint"]}
    return client.post(f"/api/acts/{act['id']}/archive-folder", json=body)


def kept(client) -> str | None:
    sources = load_config_now(client.ws.config_dir, env={}).watch.sources
    return next(s for s in sources if s.id == MAILBOX).settings.get("archive_folder")


def unfiled(client, *keys: str) -> bool:
    return client.mail.ids("INBOX") == [f"<{k}@example.com>" for k in keys] and not uid_commands(client.mail, "MOVE")


def test_the_refusal_is_marked_and_says_where_the_folder_is_picked_and_nothing_is_filed(client):
    act = refused(client)
    assert act["failure"]["kind"] == "no_folder"
    assert act["pick_folder"] == {"source": MAILBOX, "reading": "INBOX", "chosen": None}
    assert unfiled(client, "thread") and kept(client) is None


def test_the_pick_is_kept_for_the_mailbox_and_files_the_message_and_the_next_archive_goes_there_too(client):
    act = refused(client)
    done = pick(client, act, "Projects")
    assert done.status_code == 200 and done.json()["status"] == "sent", done.text
    assert client.mail.ids("Projects") == ["<thread@example.com>"] and client.mail.ids("INBOX") == []
    assert kept(client) == "Projects"
    assert client.get(f"/api/acts/{act['id']}").json()["pick_folder"] is None

    client.mail.put("INBOX", "<next@example.com>")
    about = [message(client, "next")]
    following = client.post("/api/acts", json={"kind": "mailbox", "action": "archive", "about": about}).json()
    body = {"fingerprint": following["fingerprint"], "acknowledged": []}
    assert client.post(f"/api/acts/{following['id']}/send", json=body).json()["status"] == "sent"
    assert client.mail.ids("Projects") == ["<thread@example.com>", "<next@example.com>"]


def test_a_second_press_files_nothing_twice(client):
    act = refused(client)
    pick(client, act, "Projects")
    again = pick(client, act, "Projects")
    assert again.status_code == 409 and len(uid_commands(client.mail, "MOVE")) == 1


@pytest.mark.parametrize("folder", ["Gone since", "INBOX"])
def test_a_folder_the_mailbox_doesnt_have_now_or_the_one_it_is_in_changes_nothing(client, folder):
    act = refused(client)
    assert pick(client, act, folder).status_code == 409
    assert unfiled(client, "thread") and kept(client) is None
    assert client.get(f"/api/acts/{act['id']}").json()["pick_folder"] is not None  # another can still be picked


def test_a_password_in_the_mailboxs_own_name_waits_for_its_tick_and_the_pick_changes_nothing_without_it(client):
    act = refused(client)
    keep(client, "the wifi password", MAILBOX)
    (code,) = client.get(f"/api/acts/{act['id']}").json()["codes"]
    got = pick(client, act, "Projects")
    assert got.status_code == 409 and code["name"] in got.json()["detail"]
    assert unfiled(client, "thread") and kept(client) is None
    body = {"folder": "Projects", "fingerprint": act["fingerprint"], "acknowledged": [code["key"]]}
    done = client.post(f"/api/acts/{act['id']}/archive-folder", json=body)
    assert done.status_code == 200 and done.json()["status"] == "sent", done.text
    assert client.mail.ids("Projects") == ["<thread@example.com>"]


def test_with_the_mailbox_offline_the_pick_changes_nothing_and_says_why(client, monkeypatch):
    act = refused(client)

    def offline(*_args, **_more):
        raise ConnectionRefusedError

    monkeypatch.setattr(imaplib, "IMAP4_SSL", offline)
    got = pick(client, act, "Projects")
    assert got.status_code == 409 and got.json()["detail"]
    assert unfiled(client, "thread") and kept(client) is None


def test_an_act_that_changed_since_it_was_shown_is_refused(client):
    act = refused(client)
    assert pick(client, {**act, "fingerprint": "another"}, "Projects").status_code == 409
    assert unfiled(client, "thread") and kept(client) is None


def test_a_set_folder_that_is_gone_is_marked_too_and_another_can_be_picked(client):
    pick(client, refused(client), "Projects")
    del client.mail.folders["Projects"]
    client.mail.listing = [line for line in NO_ARCHIVE if b"Projects" not in line]
    act = refused(client, "next")
    assert act["failure"]["kind"] == "no_folder" and "Projects" in act["failure"]["reason"]
    assert act["pick_folder"]["chosen"] == "Projects" and client.mail.ids("INBOX") == ["<next@example.com>"]
    assert pick(client, act, "Sent Items").json()["status"] == "sent" and kept(client) == "Sent Items"
