"""Bringing in mail from the Set aside folder (design 7.20): the message leaves the folder only together with its
hand-in, also when its mailbox isn't set up any more, and it stays with the reason when it can't be read."""

import pytest
import yaml
from fastapi.testclient import TestClient

from engine.config import load_config
from tests.test_set_aside import LISTS, NOW, WORK, folder, mail, make, read, requests_in

NOTE = "They pay us every month"


@pytest.fixture
def app(tmp_path):
    from api.app import create_app

    items = [mail("old", f"a@{LISTS}", bulk=True, hours=500), mail("work", WORK)]
    ws, cfg, store = make(tmp_path, items, first_run="recent")
    store.close()
    created = create_app(ws, cfg, "t", start_worker=False)
    client = TestClient(created)
    client.headers["Authorization"] = "Bearer t"
    base = cfg.server.base_path.rstrip("/") + "/api"
    yield ws, created.state.store, client, base
    created.state.store.close()


def set_aside_mail(ws, store, client, base):
    """The one message in the folder: a rule set it aside on the first read, before it was ever handed in."""
    read(ws, store)
    (item,) = folder(client, base)["items"]
    return item


def remove_the_mailbox(client, base):
    fingerprint = client.get(f"{base}/settings").json()["fingerprint"]
    done = client.post(f"{base}/watch/sources/m/remove", json={"fingerprint": fingerprint})
    assert done.status_code == 200, done.text


def brought_in(store):
    """The waiting requests for the set-aside message, each with its saved input."""
    view = store.read()
    pairs = [(r, view.get("source", r.data["source"])) for r in requests_in(store, "queued")]
    return [(r, s) for r, s in pairs if s.data["watched"]["key"] == "old"]


@pytest.mark.parametrize("path", ["handled/{id}/work", "set-aside/{id}/work"])
def test_mail_from_a_removed_mailbox_is_handed_in_from_the_copy_kept_here(app, path):
    ws, store, client, base = app
    item = set_aside_mail(ws, store, client, base)
    remove_the_mailbox(client, base)
    body = {"read_version": item["version"], **({"note": NOTE} if path.startswith("handled") else {})}
    done = client.post(f"{base}/{path.format(id=item['id'])}", json=body)
    assert done.status_code == 200, done.text
    ((request, source),) = brought_in(store)
    assert "Subject of old" in (ws.sources_dir / f"{source.data['content_hash']}.txt").read_text(encoding="utf-8")
    assert source.data["trust"] == "untrusted" and source.data["watched"]["source"] == "m"
    if path.startswith("handled"):
        assert done.json()["request"] == request.id and request.data["person_note"] == NOTE
    assert folder(client, base)["items"] == []


@pytest.mark.parametrize("earlier", ["open", "internal", "restricted", None])
def test_mail_from_a_removed_mailbox_is_as_private_as_what_the_mailbox_handed_in(app, earlier):
    """Its mailbox's own level went with it: the most private thing it handed in says it, and with nothing to go by
    the message is restricted."""
    ws, store, client, base = app
    file = ws.config_dir / "watch.yaml"
    watch = yaml.safe_load(file.read_text(encoding="utf-8"))
    watch["sources"][0]["data_level"] = earlier or "open"
    if earlier is None:
        watch["sources"][0]["settings"]["items"] = watch["sources"][0]["settings"]["items"][:1]
    file.write_text(yaml.safe_dump(watch), encoding="utf-8")
    client.post(f"{base}/settings/reload")
    item = set_aside_mail(ws, store, client, base)
    remove_the_mailbox(client, base)
    client.post(f"{base}/handled/{item['id']}/work", json={"read_version": item["version"]})
    ((_, source),) = brought_in(store)
    assert source.data["sensitivity"] == (earlier or "restricted")


@pytest.mark.parametrize("path", ["handled/{id}/work", "set-aside/{id}/work", "set-aside/{id}/personal"])
def test_a_message_whose_copy_is_gone_stays_in_the_folder_and_says_why(app, path):
    ws, store, client, base = app
    item = set_aside_mail(ws, store, client, base)
    snap = store.read().get("snapshot", item["id"])
    (ws.sources_dir / f"{snap.data['content_hash']}.txt").unlink()
    refused = client.post(f"{base}/{path.format(id=item['id'])}", json={"read_version": item["version"]})
    assert refused.status_code == 409 and "isn't kept here any more" in refused.json()["detail"]
    assert [i["id"] for i in folder(client, base)["items"]] == [item["id"]], "still in the folder"
    assert brought_in(store) == []
    assert not [s for s in store.read().list("signal") if s.data["kind"] == "pulled_back"], "nothing is learned"


def test_a_hand_in_that_fails_takes_nothing_out_of_the_folder(app, monkeypatch):
    from engine import watch
    from engine.storage import StoreError

    ws, store, client, base = app
    item = set_aside_mail(ws, store, client, base)

    def fails(*args, **kwargs):
        raise StoreError("It couldn't be saved.")

    monkeypatch.setattr(watch, "_hand_in", fails)
    refused = client.post(f"{base}/handled/{item['id']}/work", json={"read_version": item["version"], "note": NOTE})
    assert refused.status_code == 409
    after = store.read().get("snapshot", item["id"])
    assert after.data["set_aside"] and after.version == item["version"]


def test_a_note_on_mail_that_was_read_before_reaches_the_assistant(app):
    """The person set aside a message that had been read with something recorded. Brought in with a note, it is read
    again with the note; brought in without one, what was recorded stands."""
    from engine.set_aside import set_aside_item
    from engine.storage import WriteContext

    ws, store, client, base = app
    read(ws, store)
    snap = next(s for s in store.read().list("snapshot") if s.data["key"] == "work")
    context = WriteContext("engine", "trusted", "test")
    (request,) = requests_in(store, "queued")
    with store.transaction() as tx:
        made = tx.create(
            "changeset",
            {
                "request": request.id,
                "trust": "untrusted",
                "summary": "A to-do",
                "status": "applied",
                "created_at": NOW.isoformat(),
                "ops": [{"op": "note"}],
            },
            context,
        )
        tx.update("request", request.id, {"state": "done", "changeset": made.id}, context, read_version=request.version)

    def bring_in(**body):
        set_aside_item(store, snap.id, "sales", NOW)
        version = store.read().get("snapshot", snap.id).version
        done = client.post(f"{base}/handled/{snap.id}/work", json={"read_version": version, **body})
        assert done.status_code == 200, done.text
        return done.json()["request"]

    assert bring_in() is None and requests_in(store, "queued") == []
    again = bring_in(note=NOTE)
    assert store.read().get("request", again).data["person_note"] == NOTE


def test_a_message_read_before_from_a_removed_mailbox_keeps_its_result_when_its_copy_is_gone(app):
    """Treat as asks first whether the message can be read again: what was done with it is taken back only then."""
    from engine.storage import WriteContext

    ws, store, client, base = app
    read(ws, store)
    snap = next(s for s in store.read().list("snapshot") if s.data["key"] == "work")
    context = WriteContext("engine", "trusted", "test")
    (request,) = requests_in(store, "queued")
    with store.transaction() as tx:
        made = tx.create(
            "changeset",
            {
                "request": request.id,
                "trust": "untrusted",
                "summary": "A to-do",
                "status": "applied",
                "created_at": NOW.isoformat(),
                "ops": [{"op": "note"}],
            },
            context,
        )
        tx.update("request", request.id, {"state": "done", "changeset": made.id}, context, read_version=request.version)
    remove_the_mailbox(client, base)
    (ws.sources_dir / f"{snap.data['content_hash']}.txt").unlink()
    refused = client.post(f"{base}/handled/{snap.id}/treat-as", json={"read_version": snap.version})
    assert refused.status_code == 409 and "isn't kept here any more" in refused.json()["detail"]
    assert store.read().get("changeset", made.id).data["status"] == "applied"
    assert load_config(ws.config_dir, env={}).watch.sources == []
