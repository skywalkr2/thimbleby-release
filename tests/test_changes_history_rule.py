"""What changed is the history of the assistant's work (design 7.3): queued or running work is never a row, whatever it
waits for; the list, the menu badge and the "not yet checked" count leave rows out through one function, the age window
included; a retired attempt is not listed; a change whose every item was refused reads "Not done" and offers no Looks
good; the row's Looks good is learned from like Keep all; and nothing waiting is silent once it leaves the history."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import change_rows, review_batches, sides
from engine.storage import WriteContext
from engine.workspace import init_workspace
from tests.e2e_just_me import the_person
from tests.test_knowledge_records import source

TOKEN = "history-rule-token"
_CTX = WriteContext(actor="engine", trust="trusted", op="test.history_rule")
NOW = datetime.now(UTC)
SIDE_NAME = "Second Side Example"


@pytest.fixture
def served(tmp_path):
    ws = init_workspace(tmp_path / "ws", git=False, you=the_person())
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client, app.state.store, ws


def _request(store, **fields) -> str:
    with store.transaction() as tx:
        return tx.create("request", {"created_at": NOW.isoformat(), "state": "done", **fields}, _CTX).id


def _changeset(store, request_id: str, ops: list[tuple[str, str]], *, state: str = "review", reviewed=False) -> str:
    """Give a request the changeset the assistant made: its ops with their outcomes."""
    with store.transaction() as tx:
        cs = tx.create(
            "changeset",
            {
                "request": request_id,
                "summary": "Did things.",
                "ops": [
                    {"index": i, "op": {"op": name}, "status": status, "label": f"{name} {i}", "group": f"g{i}"}
                    for i, (name, status) in enumerate(ops)
                ],
                "status": "held" if any(s == "held" for _n, s in ops) else "applied",
                "trust": "untrusted",
                "reviewed": reviewed,
                "created_at": NOW.isoformat(),
            },
            _CTX,
        )
        req = tx.get("request", request_id)
        tx.update("request", request_id, {"state": state, "changeset": cs.id}, _CTX, read_version=req.version)
    return cs.id


def _rows(client) -> dict[str, dict]:
    return {row["id"]: row for row in client.get("/api/changes").json()}


def _counted(client) -> int:
    return client.get("/api/waiting").json()["changed"]["total"]


# ---- B1.1: queued or running work is never a row, whatever it waits for -------------------------------------------

CAUSES = [
    {"kind": "paused", "account": "main", "until": "2026-11-02T14:00:00+00:00", "tier": "routine"},
    {"kind": "budget", "period": "day", "until": "2026-11-03T00:00:00+00:00"},
    {"kind": "offline", "since": "2026-11-02T11:00:00+00:00", "until": "2026-11-02T12:05:00+00:00"},
    {"kind": "retry", "until": "2026-11-02T12:05:00+00:00", "idle": False},
    {"kind": "identity", "account": "main", "why": "changed", "level": None},
    {"kind": "no_account"},
]


@pytest.mark.parametrize("cause", CAUSES, ids=[c["kind"] for c in CAUSES])
def test_queued_or_running_work_is_never_a_row_whatever_it_waits_for(served, cause):
    client, store, _ws = served
    queued = _request(store, task="extract", origin="input", state="queued", cause=cause, source=source(store))
    running = _request(store, task="extract", origin="input", state="running", cause=cause, source=source(store))
    shown = _rows(client)
    assert queued not in shown and running not in shown


@pytest.mark.parametrize("state", ["needs_you", "failed"])
def test_work_that_needs_the_person_stays_a_row_with_its_cause(served, state):
    client, store, _ws = served
    stopped = _request(
        store,
        task="extract",
        origin="input",
        state=state,
        cause={"kind": "data_level", "level": "restricted", "accounts": ["main/x"]},
        source=source(store),
    )
    assert stopped in _rows(client)


# ---- B1.2: one function decides what is left out, for the list and the count --------------------------------------


def _unchecked_ops() -> list[tuple[str, str]]:
    return [("action.add", "applied")]


def test_a_change_older_than_the_window_is_neither_listed_nor_counted(served):
    client, store, ws = served
    cfg = ws.config(env={})
    old = (NOW - timedelta(days=cfg.ui.changes_recent_days + 5)).isoformat()
    recent = _request(store, task="extract", origin="input", source=source(store))
    stale = _request(store, task="extract", origin="input", source=source(store), created_at=old)
    _changeset(store, recent, _unchecked_ops())
    _changeset(store, stale, _unchecked_ops(), state="done")
    assert recent in _rows(client) and stale not in _rows(client)
    assert _counted(client) == 1, "the count follows the list: the old change is not counted"


def test_one_function_leaves_a_request_out_for_each_reason():
    cfg = type("Cfg", (), {})()  # only without_subject reads the config, and a bare change has no title words
    base = {"state": "done", "origin": "input", "created_at": "2026-11-02T12:00:00+00:00"}
    applied = {"status": "applied", "ops": [{"op": {"op": "action.add"}, "status": "applied"}]}
    since = "2026-08-04"
    assert not change_rows.hidden(base, applied, cfg, since)
    assert change_rows.hidden({**base, "state": "queued", "cause": {"kind": "retry"}}, None, cfg, since)
    assert change_rows.hidden({**base, "state": "running"}, None, cfg, since)
    assert not change_rows.hidden({**base, "state": "needs_you", "cause": {"kind": "retry"}}, None, cfg, since)
    assert change_rows.hidden({**base, "superseded_by": "REQ-9"}, applied, cfg, since)
    assert change_rows.hidden({**base, "created_at": "2026-01-01T00:00:00+00:00"}, applied, cfg, since)
    assert not change_rows.hidden(
        {**base, "state": "review", "created_at": "2026-01-01T00:00:00+00:00"}, applied, cfg, since
    )
    assert change_rows.hidden({**base, "set_aside": True}, applied, cfg, since)
    read = {**base, "changeset": "CS-1"}
    assert change_rows.hidden(read, {"status": "applied", "ops": []}, cfg, since), "a read that recorded nothing"
    assert not change_rows.hidden({**base, "created_at": "2026-01-01T00:00:00+00:00"}, applied, cfg, None)


# ---- B1.3: a retired attempt is not listed ------------------------------------------------------------------------


def test_an_attempt_retired_by_a_later_one_is_not_listed_or_counted(served):
    client, store, _ws = served
    first = _request(store, task="extract", origin="input", source=source(store))
    later = _request(store, task="extract", origin="input", source=source(store), previous=first)
    _changeset(store, first, _unchecked_ops(), state="done")
    _changeset(store, later, _unchecked_ops())
    with store.transaction() as tx:
        cur = tx.get("request", first)
        tx.update("request", first, {"superseded_by": later}, _CTX, read_version=cur.version)
    shown = _rows(client)
    assert first not in shown and later in shown
    assert _counted(client) == 1


# ---- B1.5: a change whose every item was refused reads "Not done" ----------------------------------------------


def test_an_all_refused_change_is_not_done_and_not_counted_and_a_mixed_one_still_is(served):
    client, store, _ws = served
    refused = _request(store, task="extract", origin="input", source=source(store))
    mixed = _request(store, task="extract", origin="input", source=source(store))
    _changeset(store, refused, [("action.add", "refused"), ("question.add", "refused")])
    _changeset(store, mixed, [("action.add", "applied"), ("question.add", "refused")])
    shown = _rows(client)
    assert shown[refused]["review"] == "not_done" and shown[mixed]["review"] == "unchecked"
    assert _counted(client) == 1, "only the mixed change waits for a Looks good"


def test_review_of_and_waits_for_looks_good_agree_on_all_refused():
    refused = {"status": "applied", "ops": [{"op": {"op": "action.add"}, "status": "refused"}]}
    assert review_batches.review_of(refused) == "not_done"
    assert not review_batches.waits_for_looks_good({"state": "review"}, refused)
    mixed = {"status": "applied", "ops": [*refused["ops"], {"op": {"op": "action.add"}, "status": "applied"}]}
    assert review_batches.review_of(mixed) == "unchecked"
    assert review_batches.waits_for_looks_good({"state": "review"}, mixed)


# ---- B1.6: the row's Looks good records the same signal Keep all records, and its Undo takes it back ----------------


def _confirmed(store) -> list[dict]:
    return [s.data for s in store.read().list("signal") if s.data["kind"] == "confirmed"]


def test_looks_good_on_a_row_records_a_confirmed_signal_and_its_undo_takes_it_back(served):
    client, store, _ws = served
    request = _request(store, task="extract", origin="input", source=source(store))
    cs = _changeset(store, request, _unchecked_ops())
    assert client.post(f"/api/changesets/{cs}/looks-good").status_code == 200
    (signal,) = _confirmed(store)
    assert signal["changeset"] == cs and signal["refs"] == [request] and signal.get("note") != review_batches.TAKEN_BACK
    client.post(f"/api/changesets/{cs}/looks-good")
    assert len(_confirmed(store)) == 1, "pressing it twice records nothing the second time"
    assert client.post(f"/api/changesets/{cs}/reopen").status_code == 200
    (taken,) = _confirmed(store)
    assert taken["note"] == review_batches.TAKEN_BACK
    assert store.read().get("changeset", cs).data["reviewed"] is False


def test_keep_all_and_the_rows_looks_good_record_the_same_signal(served):
    client, store, _ws = served
    one = _changeset(store, _request(store, task="extract", origin="input", source=source(store)), _unchecked_ops())
    two = _changeset(store, _request(store, task="extract", origin="input", source=source(store)), _unchecked_ops())
    client.post(f"/api/changesets/{one}/looks-good")
    client.post("/api/changesets/confirm", json={"changesets": [two]})
    first, second = _confirmed(store)
    assert {k: v for k, v in first.items() if k not in ("id", "refs", "changeset", "run", "at")} == {
        k: v for k, v in second.items() if k not in ("id", "refs", "changeset", "run", "at")
    }


# ---- B1.9: every state, on each of two sides: the rows, the badge and the count agree ---------------------------


def test_the_rows_the_badge_and_the_count_agree_for_every_state_on_each_of_two_sides(served):
    client, store, ws = served
    made = client.post("/api/setup/business", json={"name": SIDE_NAME}).json()
    cfg = ws.config(env={})
    personal = sides.personal_project(store.read(), cfg)
    business = made["project"]
    old = (NOW - timedelta(days=cfg.ui.changes_recent_days + 5)).isoformat()
    before = set(_rows(client))  # what the setup itself made
    expected_rows: set[str] = set()
    expected_looks: dict[str, str] = {}  # request id to its side, for each row that carries Looks good
    for project in (personal, business):
        mine = {"task": "extract", "origin": "input", "source": source(store), "project": project}
        settled = _request(store, **mine)
        _changeset(store, settled, _unchecked_ops(), state="done", reviewed=True)
        asks = _request(store, **mine)
        _changeset(store, asks, _unchecked_ops())
        mixed = _request(store, **mine)
        _changeset(store, mixed, [("action.add", "applied"), ("question.add", "refused")])
        needs = _request(store, **mine, state="needs_you", cause={"kind": "data_level", "level": "restricted"})
        failed = _request(store, **mine, state="failed")
        refused = _request(store, **mine)
        _changeset(store, refused, [("action.add", "refused")])
        expected_rows |= {settled, asks, mixed, needs, failed, refused}
        expected_looks |= {asks: project, mixed: project}
        # Left out: work in progress (with and without a cause), a retired attempt, an old change.
        _request(store, **mine, state="queued")
        _request(store, **mine, state="queued", cause={"kind": "retry", "until": NOW.isoformat()})
        _request(store, **mine, state="running")
        retired = _request(store, **mine, superseded_by="REQ-0")
        _changeset(store, retired, _unchecked_ops(), state="done")
        stale = _request(store, **mine, created_at=old)
        _changeset(store, stale, _unchecked_ops(), state="done")
    shown = {i: row for i, row in _rows(client).items() if i not in before}
    assert set(shown) == expected_rows
    carries = {i for i, row in shown.items() if row["state"] == "review" and row["review"] != "not_done"}
    carries |= {i for i, row in shown.items() if row["state"] == "done" and row["review"] == "unchecked"}
    assert carries == set(expected_looks)
    counted = client.get("/api/waiting").json()["changed"]
    assert counted["total"] == len(carries)
    by_side = {entry["side"]: entry["count"] for entry in counted["sides"]}
    for side in (personal, business):
        assert by_side[side] == sum(1 for s in expected_looks.values() if s == side)
