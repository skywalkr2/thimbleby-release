"""What changed lists each change as its row, and a change's details are read when it is opened (S-1181): the list names
every change's items by their title and state and nothing more, `GET /api/changes/{id}` gives the change as the list
once gave it, and the narrow reads behind the list give what the wide ones gave. Names and ids come from the records
the tests make."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import change_rows, titles
from engine.names import People
from engine.workspace import init_workspace
from tests.e2e_just_me import the_person
from tests.test_changes_history_rule import _CTX, _changeset, _request, _rows
from tests.test_knowledge_records import source

TOKEN = "details-token"


@pytest.fixture
def served(tmp_path):
    ws = init_workspace(tmp_path / "ws", git=False, you=the_person())
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client, app.state.store, cfg


def _held_change(store) -> str:
    request = _request(store, task="extract", origin="input", source=source(store))
    _changeset(store, request, [("action.add", "applied"), ("action.drop", "held")], state="done")
    return request


def test_a_row_names_each_item_and_the_details_come_with_the_change_opened(served):
    client, store, _cfg = served
    request = _held_change(store)
    row = _rows(client)[request]["changeset"]
    full = client.get(f"/api/changes/{request}").json()["changeset"]
    assert row["partial"] is True and full["partial"] is False
    assert [o["index"] for o in row["ops"]] == [o["index"] for o in full["ops"]]
    for slim, whole in zip(row["ops"], full["ops"], strict=True):
        for field in ("op", "status", "group", "answer_group", "title", "record", "ask"):
            assert slim[field] == whole[field], field
    assert row["summary"] == full["summary"] and row["status"] == full["status"]
    assert row["trust"] == full["trust"] and row["reviewed"] == full["reviewed"]


def test_a_row_holds_none_of_what_is_read_when_a_change_is_opened(served):
    client, store, _cfg = served
    request = _held_change(store)
    row = _rows(client)[request]["changeset"]
    for op in row["ops"]:
        assert op["held"] is None and op["read_back"] is None and op["evidence"] is None and op["reason"] is None
        assert not any(v not in (None, [], False) for v in op["meta"].values()), op["meta"]
    assert row["groups"] == [] and row["applied"] == [] and row["omitted"] == []


def test_the_row_of_a_change_is_the_same_in_the_list_and_in_its_details(served):
    client, store, _cfg = served
    request = _held_change(store)
    listed = _rows(client)[request]
    opened = client.get(f"/api/changes/{request}").json()
    assert {k: v for k, v in listed.items() if k != "changeset"} == {
        k: v for k, v in opened.items() if k != "changeset"
    }


def test_a_change_older_than_the_window_still_opens(served):
    client, store, cfg = served
    old = (datetime.now(UTC) - timedelta(days=cfg.ui.changes_recent_days + 30)).isoformat()
    request = _request(store, task="extract", origin="input", source=source(store), created_at=old)
    _changeset(store, request, [("action.add", "applied")], state="done")
    assert request not in _rows(client)
    opened = client.get(f"/api/changes/{request}")
    assert opened.status_code == 200 and opened.json()["changeset"]["partial"] is False


def test_a_change_that_is_not_there_says_so(served):
    client, _store, _cfg = served
    assert client.get("/api/changes/REQ-999999").status_code == 404


def test_the_list_leaves_out_the_work_in_progress_without_reading_it(served):
    client, store, cfg = served
    queued = _request(store, task="extract", origin="input", state="queued", source=source(store))
    dismissed = _request(store, task="extract", origin="input", state="queued", dismissed=True, source=source(store))
    running = _request(store, task="extract", origin="input", state="running", source=source(store))
    stopped = _request(store, task="extract", origin="input", state="needs_you", source=source(store))
    reader = store.read()
    since = (datetime.now(UTC) - timedelta(days=cfg.ui.changes_recent_days)).date().isoformat()
    ids = {r.id for r in reader.requests_listed(since)}
    assert ids >= {dismissed, stopped} and not ids & {queued, running}
    # What the list shows is what the two wide reads gave it, with the work in progress left out.
    wide = {r.id for r in reader.requests_unfinished()} | {
        r.id for r in reader.shared_since("request", "created_at", since)
    }
    assert {i for i in wide if not change_rows.in_progress(reader.get("request", i).data)} == ids


def test_the_marks_of_a_snapshot_are_what_the_whole_snapshot_gives(served):
    _client, store, _cfg = served
    source_id = source(store)
    shapes = [
        {"message": {"sender": "a@example.com"}, "link": "example.com/m/1"},
        {"message": {}, "event": {"start": "2026-10-09T10:00:00Z"}},
        {"deleted": True},
        {"message": {"unread": False}, "gone": True},
        {"event": {"start": "2026-10-09", "all_day": True}},
        {},
    ]
    with store.transaction() as tx:
        for n, extra in enumerate(shapes):
            tx.create(
                "snapshot",
                {
                    "source": source_id,
                    "key": f"k{n}",
                    "title": f"Item {n}",
                    "seen_at": "2026-10-09T10:00:00Z",
                    "content_hash": "0" * 64,
                    **extra,
                },
                _CTX,
            )
    pairs = [(source_id, f"k{n}") for n in range(len(shapes))]
    reader = store.read()
    whole = reader.snapshots_by_key(pairs)
    marks = reader.snapshot_marks_by_key(pairs)
    assert set(marks) == set(whole)
    for pair, snapshots in whole.items():
        assert [s.id for s in marks[pair]] == [s.id for s in snapshots]
        for light, full in zip(marks[pair], snapshots, strict=True):
            for field in ("message", "event", "deleted", "gone"):
                assert light.data[field] == bool(full.data.get(field)), (pair, field)
            assert light.data["link"] == full.data.get("link")


def test_a_title_reads_the_input_only_when_its_words_come_from_it(served):
    _client, store, cfg = served
    people = People(store, cfg)
    reads: list[int] = []

    def head() -> str:
        reads.append(1)
        return "From: Pat Example <pat@example.com>\nSubject: The plan\n\nBody"

    watched = {"watched": {"author": "pat@example.com"}, "title": "Re: The plan"}
    titled = titles.title_for({}, watched, None, people=people, skip=[], head=head)
    assert titled.topic == "The plan" and not reads, "a watched item's subject is its title: the input is never read"
    pasted = titles.title_for({}, {"trust": "untrusted"}, None, people=people, skip=[], head=head)
    assert reads and pasted == titles.title_for({}, {"trust": "untrusted"}, None, people=people, skip=[], head=head())


# ---- the header's yes or no (S-1181): the same answer as `length > 0` of the list, without the list ------------------


def _any(client) -> bool:
    return client.get("/api/changes/any").json()["any"]


def test_the_yes_or_no_is_what_the_list_says_on_an_empty_workspace(served):
    client, store, _cfg = served
    assert client.get("/api/changes").json() == [] and _any(client) is False


def test_the_yes_or_no_follows_the_list_as_changes_come_and_are_left_out(served):
    client, store, _cfg = served
    # Work still in progress is no row: the list is empty and so is the answer.
    _request(store, state="running", task="extract", origin="input", source=source(store))
    assert client.get("/api/changes").json() == [] and _any(client) is False
    _held_change(store)
    assert len(client.get("/api/changes").json()) == 1 and _any(client) is True


def test_the_yes_or_no_is_what_the_list_says_on_both_fictional_workspaces(workspace, tmp_path):
    cfg = workspace.config(env={}, flags={"storage.backups.automatic": False})
    app = create_app(workspace, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        listed = client.get("/api/changes").json()
        assert _any(client) is (len(listed) > 0)
        _held_change(app.state.store)
        assert _any(client) is True and len(client.get("/api/changes").json()) > 0


def test_the_change_that_holds_a_question_opens_by_the_question(served):
    client, store, _cfg = served
    request = _held_change(store)
    cs_id = store.read().get("request", request).data["changeset"]
    with store.transaction() as tx:
        q = tx.create(
            "question",
            {"to": "P-1", "title": "Who owns it?", "resolves": {"kind": "owner", "action": "A-1", "changeset": cs_id}},
            _CTX,
        ).id
    opened = client.get(f"/api/changes/asking/{q}").json()
    assert opened["id"] == request and opened["changeset"]["partial"] is False
    assert client.get("/api/changes/asking/Q-999").status_code == 404
