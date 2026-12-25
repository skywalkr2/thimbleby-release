"""A save changes what the person changed and nothing else, and a save that was refused is not in What changed
(design 7.3, 7.14). Each case goes through the route the screen uses. Names are invented here."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import applier, change_rows
from engine.storage import WriteContext
from engine.workspace import init_workspace
from tests.e2e_just_me import the_person

TOKEN = "refused-saves-token"
_TEST = WriteContext(actor="engine", trust="trusted", op="test.refused_saves")
NAME = "Greenway House"


@pytest.fixture
def served(tmp_path):
    ws = init_workspace(tmp_path / "ws", git=False, you=the_person())
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client, app.state.store, cfg


def _add(client, what: str, **fields) -> str:
    made = client.post(f"/api/{what}", json=fields)
    assert made.status_code == 200, made.text
    return made.json()["id"]


def _view(client, what: str, record_id: str) -> dict:
    return next(r for r in client.get(f"/api/{what}").json() if r["id"] == record_id)


def _edit(client, kind: str, record_id: str, version: int, **fields):
    body = {"kind": kind, "id": record_id, "fields": fields, "read_version": version}
    return client.post("/api/records/edit", json=body)


def _home(client) -> str:
    return next(p["id"] for p in client.get("/api/projects").json() if p["side"])


# ---- a project's and an organization's form -------------------------------------------------------------------------


def test_a_nickname_saved_from_an_open_project_form_keeps_the_day_and_status_set_meanwhile(served):
    client, _store, _cfg = served
    prj = _add(client, "projects", name=NAME, parent=_home(client), target="2027-01-10")
    opened = _view(client, "projects", prj)
    moved = _edit(client, "project", prj, opened["version"], target="2027-03-01", summary="Two floors")
    assert moved.status_code == 200, moved.text
    saved = client.post(f"/api/projects/{prj}", json={"aliases": ["GW"], "read_version": opened["version"]})
    assert saved.status_code == 200, saved.text
    now = _view(client, "projects", prj)
    assert (now["aliases"], now["target"], now["summary"]) == (["GW"], "2027-03-01", "Two floors")
    # Undo takes back that change alone.
    assert client.post(f"/api/changesets/{saved.json()['changeset']}/undo", json={}).status_code == 200
    now = _view(client, "projects", prj)
    assert (now["aliases"], now["target"], now["summary"]) == ([], "2027-03-01", "Two floors")


@pytest.mark.parametrize(
    ("first", "then"),
    [({"target": "2027-03-01"}, {"target": "2027-02-02"}), ({"budget_usd": 0.0}, {"budget_usd": 20.0})],
    ids=["day", "a limit of nothing"],
)
def test_a_project_save_that_clashes_with_a_newer_one_is_refused_and_writes_nothing(served, first, then):
    client, _store, _cfg = served
    prj = _add(client, "projects", name=NAME, parent=_home(client))
    opened = _view(client, "projects", prj)
    assert client.post(f"/api/projects/{prj}", json={**first, "read_version": opened["version"]}).status_code == 200
    late = client.post(f"/api/projects/{prj}", json={**then, "aliases": ["GW"], "read_version": opened["version"]})
    assert late.status_code == 409 and late.headers["X-Cockpit-Needs"] == "look-again"
    now = _view(client, "projects", prj)
    assert now["aliases"] == [] and {k: now[k] for k in first} == first


def test_an_organization_save_that_clashes_is_refused_and_one_that_does_not_keeps_the_rest(served):
    client, _store, _cfg = served
    org = _add(client, "organizations", name="Harbour Books")
    opened = _view(client, "organizations", org)
    noted = client.post(f"/api/organizations/{org}", json={"notes": "By the quay", "read_version": opened["version"]})
    assert noted.status_code == 200, noted.text
    named = client.post(f"/api/organizations/{org}", json={"name": "Quay Books", "read_version": opened["version"]})
    assert named.status_code == 200, named.text
    now = _view(client, "organizations", org)
    assert (now["name"], now["notes"]) == ("Quay Books", "By the quay")
    late = client.post(f"/api/organizations/{org}", json={"name": "Pier Books", "read_version": opened["version"]})
    assert late.status_code == 409 and late.headers["X-Cockpit-Needs"] == "look-again"
    assert client.post(f"/api/changesets/{named.json()['changeset']}/undo", json={}).status_code == 200
    now = _view(client, "organizations", org)
    assert (now["name"], now["notes"]) == ("Harbour Books", "By the quay")


# ---- What changed ---------------------------------------------------------------------------------------------------


def _todo(client, store) -> str:
    made = client.post("/api/actions/add", json={"text": "Order the chairs"})
    if made.status_code == 200:
        return store.read().list("action")[-1].id
    with store.transaction() as tx:
        person = tx.list("person")[0].id
        return tx.create("action", {"text": "Order the chairs", "owners": [{"person": person}]}, _TEST).id


def test_a_refused_save_adds_no_row_to_what_changed(served):
    client, store, _cfg = served
    todo = _todo(client, store)
    version = store.read().get("action", todo).version
    assert _edit(client, "action", todo, version, text="Order the tables").status_code == 200
    before = client.get("/api/changes").json()
    counted = client.get("/api/waiting").json()["changed"]
    refused = [
        _edit(client, "action", todo, version, text="Order the lamps"),  # made from an old version
        _edit(client, "action", todo, version + 1, text=""),
        _edit(client, "action", todo, version + 1, no_such_field="x"),
        client.post("/api/lists/project-status/rename", json={"value": "Never on it", "to": "Still not"}),
    ]
    assert [r.status_code for r in refused] == [409] * len(refused), [r.text for r in refused]
    assert client.get("/api/changes").json() == before
    assert client.get("/api/waiting").json()["changed"] == counted
    assert store.read().get("action", todo).data["text"] == "Order the tables"


def test_a_save_that_ends_before_its_change_is_recorded_adds_no_row(served, monkeypatch):
    client, store, cfg = served
    before = client.get("/api/changes").json()

    def stops(*_args, **_kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(applier, "apply_changeset", stops)
    op = {"op": "project.add", "name": NAME}
    with pytest.raises(KeyboardInterrupt):
        applier.apply_as_person(store, cfg, [op], "Added a project")
    assert client.get("/api/changes").json() == before
    assert client.get("/api/changes/any").json() == {"any": bool(before)}


def test_what_the_person_handed_in_and_what_the_assistant_was_refused_keep_their_rows():
    cfg = type("Cfg", (), {})()
    at = datetime(2026, 11, 2, 12, tzinfo=UTC).isoformat()
    refused = {"status": "rejected", "ops": [{"op": {"op": "action.add"}, "status": "refused"}], "reviewed_by": None}
    screen = {"state": "done", "origin": "pm", "note": "Changed on screen", "created_at": at}
    assert change_rows.never_done(screen, None)
    assert change_rows.never_done({**screen, "changeset": "CS-1"}, {**refused, "reviewed_by": "person"})
    note = {**screen, "changeset": "CS-1", "source": "SRC-1"}
    assert not change_rows.never_done(note, refused), "a note whose every item was refused reads Not done"
    assert not change_rows.never_done({**screen, "changeset": "CS-1"}, refused)
    assert not change_rows.never_done({**screen, "state": "failed"}, None)
    assert not change_rows.hidden({**note, "origin": "input"}, refused, cfg)
