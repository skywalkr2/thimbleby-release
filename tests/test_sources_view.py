"""Opening a saved input (`GET /api/sources/{id}`): it names the one side it is on, so a screen whose side filter
hides it can offer that side; one whose content was forgotten or removed stays closed with the reason and nothing
of its title, text or name (S-0972, S-0974). Names, ids and text come from the fixtures. Opening reads only: no
request is made."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import sides
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_A

NOW = datetime(2026, 10, 9, 14, 0, tzinfo=UTC)
TOKEN = "sources-view-token"
_PM = WriteContext("pm", "trusted", "test")
BODY = "The venue is booked for the second Thursday; please confirm the headcount by Friday."
TITLE = "Venue booking confirmation"


def make_source(ws, store, *, projects=(), body=BODY, title=TITLE, write_text=True) -> str:
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    if write_text:
        ws.sources_dir.mkdir(parents=True, exist_ok=True)
        (ws.sources_dir / f"{digest}.txt").write_text(body, encoding="utf-8")
    with store.transaction() as tx:
        return tx.create(
            "source",
            {
                "received_at": NOW.isoformat(),
                "kind": "pasted",
                "title": title,
                "content_hash": digest,
                "trust": "untrusted",
                "projects": list(projects),
            },
            _PM,
        ).id


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_A, git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/", "storage.backups.automatic": False})
    store = Store(ws.db_path)
    yield ws, cfg, store
    store.close()


@pytest.fixture
def client(env, tmp_path):
    ws, cfg, _ = env
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui")
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as c:
        yield c


def test_a_source_view_names_its_side_and_a_placed_one_is_never_shown_as_unplaced(env, client):
    ws, cfg, store = env
    view = store.read()
    side_ids = sides.side_ids(view, cfg)
    assert len(side_ids) >= 2, "the fixture workspace has Personal and one more side"
    other = next(i for i in side_ids if i != sides.personal_project(view, cfg))
    other_name = sides.side_names(view, cfg)[other]
    placed = make_source(ws, store, projects=[other])
    shown = client.get(f"/api/sources/{placed}").json()
    assert shown["side"] == other and shown["side_name"] == other_name
    assert shown["text"] == BODY
    # A source that names no project and came from no watched source is on no side: none is offered for it.
    loose = make_source(ws, store, body=BODY + " Second copy.", title=TITLE + " (loose)")
    unplaced = client.get(f"/api/sources/{loose}").json()
    assert unplaced["side"] is None and unplaced["side_name"] is None


def test_a_forgotten_or_removed_source_is_refused_with_its_reason_and_none_of_its_title_or_text(env, client):
    ws, cfg, store = env
    # Forgotten: the forget reach blanks the title and the saved text's hash, as `engine/forget_reach.py` does.
    forgotten = make_source(ws, store)
    held = store.read().get("source", forgotten)
    with store.transaction() as tx:
        tx.update(
            "source",
            forgotten,
            {"title": "", "content_hash": "", "url": None, "author": None},
            _PM,
            read_version=held.version,
        )
    answer = client.get(f"/api/sources/{forgotten}")
    assert answer.status_code == 410 and answer.json()["detail"] == "forgotten"
    assert TITLE not in answer.text and BODY not in answer.text
    # Removed: the record stays and its saved text was deleted by a purge or a retention sweep.
    removed = make_source(
        ws, store, body="A second input whose text was removed.", title="A title that must stay hidden"
    )
    digest = store.read().get("source", removed).data["content_hash"]
    (ws.sources_dir / f"{digest}.txt").unlink()
    gone = client.get(f"/api/sources/{removed}")
    assert gone.status_code == 410 and gone.json()["detail"] == "removed"
    assert "A title that must stay hidden" not in gone.text
    # One that was never there is the ordinary "doesn't exist".
    assert client.get("/api/sources/SRC-999999").status_code == 404
