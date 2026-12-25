"""Files and pictures in a conversation (design 6.25, S-0978): they are saved and read only when the message is sent,
bound to the conversation's side, and enter the message's packet as outside text. One that can't be used is named under
the message, and the message still goes. The AI is the stub; names and ids come from the fixtures."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
import yaml
from fastapi.testclient import TestClient

from api.app import create_app
from engine import worker
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.config import load_config
from engine.dispatcher import process
from engine.extract import DOCUMENT, fixtures
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records

NOW = datetime(2030, 3, 4, 9, 0, tzinfo=UTC)
PICTURE = b"\x89PNG\r\n\x1a\nrecorded fixture image bytes"
PROJECT = fixture_records(DEMO_B, "project")[0]
SAID = "What does the attached material say?"
DOCUMENT_WORDS = "A fictional route goes east."


def app_with(tmp_path, *, readers=True):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    path = ws.config_dir / "ai.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["budgets"] = {"first_go": False, "confirm_unpriced": False}
    data["providers"]["stub"]["image_models"] = ["default"] if readers else ["a-different-model"]
    data["prices"] = {"stub/default": {"input_per_million": 0.5, "output_per_million": 0.5}}
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC"})
    Store(ws.db_path, cfg=cfg).close()
    application = create_app(ws, cfg, "t", ui_dist=tmp_path / "no-ui", start_worker=False)
    return application, ws, cfg


@pytest.fixture(autouse=True)
def _no_responder():
    yield
    set_responder(None)


def attach(client, name, data, media_type):
    return client.post(
        f"/api/records/project/{PROJECT['id']}/conversation/attach?name={name}",
        content=data,
        headers={"Content-Type": media_type},
    )


def run(ws, cfg, store, request_id):
    return process(ws, store, cfg, Router(cfg, store, env={}), request_id, now=NOW)


def answering(seen: list):
    def respond(task):
        seen.append(task)
        return json.dumps(
            {
                "summary": "Answered.",
                "ops": [{"op": "answer", "text": "Read it.", "cites": [{"quote": PROJECT["name"]}]}],
            }
        )

    set_responder(respond)


def test_an_attached_image_is_read_only_after_the_message_is_sent_and_enters_the_packet_as_outside_text(tmp_path):
    application, ws, cfg = app_with(tmp_path)
    store = application.state.store
    with TestClient(application, headers={"Authorization": "Bearer t"}) as client:
        staged = attach(client, "diagram.png", PICTURE, "image/png")
        assert staged.status_code == 200 and staged.json()["status"] == "picture"
        file = staged.json()["file"]
        # Adding it only kept it: nothing is read, queued or run until the message is sent.
        assert not [r for r in store.read().list("request") if r.data["task"] == "read-image"]
        assert not store.read().list("run") and not store.read().list("source")
        sent = client.post(
            f"/api/records/project/{PROJECT['id']}/conversation", json={"message": SAID, "pictures": [file]}
        )
        assert sent.status_code == 200, sent.text
        message = store.read().get("request", sent.json()["id"])
        (reading,) = [r for r in store.read().list("request") if r.data["task"] == "read-image"]
        assert reading.data["for_message"] == message.id
        assert worker.waits_for_its_pictures(store.read(), message), "the message waits for the picture's reading"
        shown = client.get(f"/api/records/project/{PROJECT['id']}/conversation").json()["turns"][0]
        assert [(a["name"], a["state"]) for a in shown["attachments"]] == [("diagram.png", "reading")]
        assert run(ws, cfg, store, reading.id) is None
        assert store.read().get("request", reading.id).data["state"] == "done"
        assert not [r for r in store.read().list("request") if r.data["task"] == "notes"], "the reading makes no note"
        assert not worker.waits_for_its_pictures(store.read(), store.read().get("request", message.id))
        kept = store.read().get("request", message.id).data["attached"]
        assert len(kept) == 1
        source = store.read().get("source", kept[0])
        assert source.data["trust"] == "untrusted" and source.data["title"] == "diagram.png"
        seen: list = []
        answering(seen)
        run(ws, cfg, store, message.id)
        (task,) = seen
        assert "Stand-in reading" in task.request and "<untrusted" in task.request
        assert "Stand-in reading" not in task.stable
        shown = client.get(f"/api/records/project/{PROJECT['id']}/conversation").json()["turns"][0]
        assert [(a["name"], a["state"]) for a in shown["attachments"]] == [("diagram.png", "used")]


def test_an_unreadable_attachment_is_named_and_the_message_still_goes(tmp_path):
    application, ws, cfg = app_with(tmp_path, readers=False)
    store = application.state.store
    with TestClient(application, headers={"Authorization": "Bearer t"}) as client:
        read = attach(client, "route.docx", fixtures.document(body=DOCUMENT_WORDS), DOCUMENT)
        assert read.json()["status"] == "read" and read.json()["source"]
        broken = attach(client, "mystery.bin", b"\x00\x01\x02 not a document", "application/octet-stream")
        picture = attach(client, "diagram.png", PICTURE, "image/png")
        assert broken.json()["status"] == "kept" and broken.json()["reason"]
        assert picture.json()["status"] == "kept" and "pictures" in picture.json()["reason"]
        unused = [{"name": a.json()["name"], "reason": a.json()["reason"]} for a in (broken, picture)]
        sent = client.post(
            f"/api/records/project/{PROJECT['id']}/conversation",
            json={"message": SAID, "attached": [read.json()["source"]], "unused": unused},
        )
        assert sent.status_code == 200, sent.text
        message = sent.json()["id"]
        assert not worker.waits_for_its_pictures(store.read(), store.read().get("request", message))
        shown = client.get(f"/api/records/project/{PROJECT['id']}/conversation").json()["turns"][0]
        states = {a["name"]: a["state"] for a in shown["attachments"]}
        assert states == {"route.docx": "used", "mystery.bin": "not_used", "diagram.png": "not_used"}
        seen: list = []
        answering(seen)
        run(ws, cfg, store, message)
        (task,) = seen
        assert DOCUMENT_WORDS in task.request, "the message went with what could be used"
        assert store.read().get("request", message).data["state"] in ("review", "done")
        # Naming a saved input that isn't there, or sending a picture that was never kept, is refused.
        bad = client.post(
            f"/api/records/project/{PROJECT['id']}/conversation", json={"message": SAID, "attached": ["SRC-9999"]}
        )
        assert bad.status_code == 409


def test_an_attachment_is_saved_on_the_conversations_side_and_another_sides_input_is_refused(tmp_path):
    from engine import provenance, sides
    from tests.conftest import DEMO_A

    ws = init_workspace(tmp_path / "two", template=DEMO_A, git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    application = create_app(ws, cfg, "t", ui_dist=tmp_path / "no-ui", start_worker=False)
    store = application.state.store
    here, there = sides.side_ids(store.read(), cfg)[:2]
    with TestClient(application, headers={"Authorization": "Bearer t"}) as client:
        made = client.post(
            f"/api/records/project/{here}/conversation/attach?name=route.docx",
            content=fixtures.document(body=DOCUMENT_WORDS),
            headers={"Content-Type": DOCUMENT},
        ).json()
        assert provenance.sides_of_source(store.read(), cfg, made["source"]) == frozenset({here})
        elsewhere = client.post(
            f"/api/records/project/{there}/conversation/attach?name=route.docx",
            content=fixtures.document(body="A different fictional route goes west."),
            headers={"Content-Type": DOCUMENT},
        ).json()
        assert provenance.sides_of_source(store.read(), cfg, elsewhere["source"]) == frozenset({there})
        before = len(store.read().list("request"))
        refused = client.post(
            f"/api/records/project/{here}/conversation",
            json={"message": SAID, "attached": [elsewhere["source"]]},
        )
        assert refused.status_code == 409 and len(store.read().list("request")) == before


def test_the_conversation_lists_its_sources_with_where_each_came_from_and_its_side(tmp_path):
    from engine import sides
    from tests.conftest import DEMO_A

    ws = init_workspace(tmp_path / "two", template=DEMO_A, git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    application = create_app(ws, cfg, "t", ui_dist=tmp_path / "no-ui", start_worker=False)
    store = application.state.store
    here = sides.side_ids(store.read(), cfg)[0]
    with TestClient(application, headers={"Authorization": "Bearer t"}) as client:
        base = f"/api/records/project/{here}/conversation"
        assert client.get(f"{base}/sources").json() == {"sources": []}
        made = client.post(
            f"{base}/attach?name=route.docx",
            content=fixtures.document(body=DOCUMENT_WORDS),
            headers={"Content-Type": DOCUMENT},
        ).json()
        client.post(base, json={"message": SAID, "attached": [made["source"]]})
        (listed,) = client.get(f"{base}/sources").json()["sources"]
        assert (listed["source"], listed["title"], listed["origin"]) == (made["source"], "route.docx", "file")
        assert listed["side"] == here and listed["side_name"] == sides.side_names(store.read(), cfg)[here]
        assert listed["outside"] is True


def test_a_picture_kept_for_another_sides_conversation_is_refused_and_nothing_is_read(tmp_path, monkeypatch):
    from engine import files, read_image, sides
    from tests.conftest import DEMO_A

    ws = init_workspace(tmp_path / "two", template=DEMO_A, git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    application = create_app(ws, cfg, "t", ui_dist=tmp_path / "no-ui", start_worker=False)
    store = application.state.store
    here, there = sides.side_ids(store.read(), cfg)[:2]
    with TestClient(application, headers={"Authorization": "Bearer t"}) as client:
        elsewhere = client.post(
            f"/api/records/project/{there}/conversation/attach?name=diagram.png",
            content=PICTURE,
            headers={"Content-Type": "image/png"},
        ).json()
        assert elsewhere["file"], elsewhere
        before = len(store.read().list("request"))
        # From here on, reading the picture's bytes or calling the model would fail the test.
        opened: list[str] = []

        def no_read(_store, file_id):
            opened.append(file_id)
            raise AssertionError("the picture was read")

        monkeypatch.setattr(files, "read_bytes", no_read)
        monkeypatch.setattr(read_image, "read_bytes", no_read)
        seen: list = []
        answering(seen)
        refused = client.post(
            f"/api/records/project/{here}/conversation", json={"message": SAID, "pictures": [elsewhere["file"]]}
        )
        assert refused.status_code == 409, refused.text
        assert len(store.read().list("request")) == before, "no message and no reading are made"
        for queued in [r for r in store.read().list("request") if r.data["state"] == "queued"]:
            process(ws, store, cfg, Router(cfg, store, env={}), queued.id, now=NOW)
        assert opened == [] and seen == [], "the picture's bytes were never read and the model was never called"


def test_a_file_sent_on_the_page_of_someone_on_two_sides_is_read_with_the_message(tmp_path):
    """It is saved on neither side, and the message it came with still reads it; another message on that page that only
    names it as carried on doesn't."""
    from engine import pointed_parts, provenance, sides
    from engine.storage import WriteContext
    from tests.conftest import DEMO_A

    ws = init_workspace(tmp_path / "two", template=DEMO_A, git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    application = create_app(ws, cfg, "t", ui_dist=tmp_path / "no-ui", start_worker=False)
    store = application.state.store
    both = sides.side_ids(store.read(), cfg)[:2]
    with store.transaction() as tx:
        pat = tx.create(
            "person", {"full_name": "Pat Twosides", "sides": both}, WriteContext(actor="pm", trust="trusted", op="test")
        ).id
    with TestClient(application, headers={"Authorization": "Bearer t"}) as client:
        page = f"/api/records/person/{pat}/conversation"
        made = client.post(
            f"{page}/attach?name=route.docx",
            content=fixtures.document(body=DOCUMENT_WORDS),
            headers={"Content-Type": DOCUMENT},
        ).json()["source"]
        assert provenance.sides_of_source(store.read(), cfg, made) is None
        sent = client.post(page, json={"message": SAID, "attached": [made]})
        assert sent.status_code == 200, sent.text
        request = store.read().get("request", sent.json()["id"]).data
        assert [r.source for r in pointed_parts.carried(ws, store, cfg, request, [made]).read] == [made]
        assert not pointed_parts.carried(ws, store, cfg, {**request, "attached": []}, [made]).read
