"""What changed's views and detail (design 7.3, Phase 3B build B5b): each view is read from records by the same rules as
the counts, the previous value of a changed field comes from the ledger, and a retry stays one row with the same id."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import change_rows
from engine.storage import WriteContext
from engine.workspace import init_workspace
from tests.e2e_just_me import the_person
from tests.test_changes_history_rule import _changeset, _rows
from tests.test_changes_history_rule import _request as _plain_request
from tests.test_knowledge_records import apply, source

TOKEN = "outcomes-token"
_CTX = WriteContext(actor="engine", trust="trusted", op="test.outcomes")


def _request(store, **fields) -> str:
    return _plain_request(store, task="extract", origin="input", **fields)


def _listed(store, cs_id: str) -> str:
    """Hand the request of an applied changeset the changeset, so What changed lists it; returns the request id."""
    request_id = store.read().get("changeset", cs_id).data["request"]
    with store.transaction() as tx:
        req = tx.get("request", request_id)
        tx.update("request", request_id, {"changeset": cs_id}, _CTX, read_version=req.version)
    return request_id


@pytest.fixture
def served(tmp_path):
    ws = init_workspace(tmp_path / "ws", git=False, you=the_person())
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client, app.state.store, cfg


def test_each_view_is_read_from_the_records_and_agrees_with_the_count(served):
    client, store, _cfg = served
    new = _request(store)
    _changeset(store, new, [("action.add", "applied")], state="review")
    shown = _request(store)
    _changeset(store, shown, [("action.add", "applied")], state="done", reviewed=True)
    filed = _request(store)
    _changeset(store, filed, [("note", "applied")], state="done")
    held = _request(store)
    _changeset(store, held, [("action.drop", "held")], state="done")
    stopped = _request(store, state="needs_you")
    rows = _rows(client)
    assert rows[new]["views"] == ["new"]
    assert rows[shown]["views"] == [], "what was shown is under All only"
    assert rows[filed]["views"] == [], "what needed no look shows under All only"
    assert "decision" in rows[held]["views"]
    assert rows[stopped]["views"] == ["decision"]
    counted = client.get("/api/waiting").json()["changed"]["total"]
    assert counted == len([r for r in rows.values() if "new" in r["views"]])


def test_views_of_leaves_a_dismissed_hold_out_of_decisions():
    cs = {"status": "held", "ops": [{"status": "held"}], "reviewed": False}
    assert "decision" in change_rows.views_of({"state": "done"}, cs)
    assert "decision" not in change_rows.views_of({"state": "done", "dismissed": True}, cs)


def test_before_comes_from_the_ledger_not_the_browser(served):
    client, store, cfg = served
    who = client.post("/api/people", json={"full_name": "Dana Lark"}).json()["id"]
    assert client.post(f"/api/people/{who}", json={"role": "Designer"}).status_code == 200
    sid = source(store)
    # A mail that sets a contact's role quotes its own words for it, and the person kept the change to a contact they
    # made.
    said = "Dana is the Editor now."
    op = {
        "op": "record.set",
        "kind": "person",
        "id": who,
        "field": "role",
        "value": "Editor",
        "evidence": {"quote": said},
    }
    cs_id, statuses = apply(
        store, cfg, [op], origin="input", trust="untrusted", source_id=sid, raw=said, confirmed=True
    )
    assert statuses == ["applied"]
    rid = _listed(store, cs_id)
    row = client.get(f"/api/changes/{rid}").json()
    (view,) = row["changeset"]["ops"]
    assert view["meta"]["field"] == "role"
    assert view["meta"]["value"] == "Editor"
    assert view["meta"]["before"] == "Designer"
    assert view["meta"]["after"] == "Editor"


@pytest.mark.usefixtures("in_november")
def test_a_field_that_held_nothing_has_no_before(served):
    client, store, cfg = served
    who = client.post("/api/people", json={"full_name": "Dana Lark"}).json()["id"]
    sid = source(store)
    op = {"op": "record.set", "kind": "person", "id": who, "field": "role", "value": "Editor"}
    cs_id, _ = apply(store, cfg, [op], origin="input", trust="untrusted", source_id=sid, raw="x")
    rid = _listed(store, cs_id)
    row = _rows(client)[rid]
    assert row["changeset"]["ops"]
    assert all(o["meta"]["before"] is None for o in row["changeset"]["ops"])


def test_a_retry_replaces_its_stopped_outcome_in_place_as_one_row_with_the_same_id(served):
    client, store, _cfg = served
    stopped = _request(store, state="needs_you")
    assert list(_rows(client)) == [stopped]
    assert client.post(f"/api/requests/{stopped}/retry").status_code == 200
    assert stopped not in _rows(client), "work in progress is not a row until it settles"
    _changeset(store, stopped, [("action.add", "applied")], state="review")
    rows = _rows(client)
    assert list(rows) == [stopped], "one row, the same id, now holding its result"
    assert rows[stopped]["changeset"] is not None


def test_a_change_with_several_ops_reads_the_ledger_once_and_each_op_has_its_own_before(served, monkeypatch):
    client, store, cfg = served
    first = client.post("/api/people", json={"full_name": "Dana Lark"}).json()["id"]
    second = client.post("/api/people", json={"full_name": "Sam Reed"}).json()["id"]
    assert client.post(f"/api/people/{first}", json={"role": "Designer"}).status_code == 200
    assert client.post(f"/api/people/{second}", json={"role": "Printer"}).status_code == 200
    said = "Dana is the Editor and Sam the Publisher."
    quote = {"quote": said}
    ops = [
        {"op": "record.set", "kind": "person", "id": first, "field": "role", "value": "Editor", "evidence": quote},
        {"op": "record.set", "kind": "person", "id": second, "field": "role", "value": "Publisher", "evidence": quote},
    ]
    cs_id, statuses = apply(
        store, cfg, ops, origin="input", trust="untrusted", source_id=source(store), raw=said, confirmed=True
    )
    assert statuses == ["applied", "applied"]
    rid = _listed(store, cs_id)
    from engine.storage.store import Tx

    reads: list[str] = []
    real = Tx.changes_of

    def counted(self, changeset):
        reads.append(changeset)
        return real(self, changeset)

    monkeypatch.setattr(Tx, "changes_of", counted)
    row = client.get(f"/api/changes/{rid}").json()
    assert reads.count(cs_id) == 1, "the ledger is read once for the change, not once for each op"
    assert [o["meta"]["before"] for o in row["changeset"]["ops"]] == ["Designer", "Printer"]
