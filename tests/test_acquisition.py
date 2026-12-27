"""One acquisition and learning progress for the header, the learning notice and Came in (S-0894, S-0895): the snapshot
is worked out in one place, history is kept apart from new mail, and the last check is kept across a restart. Names and
days come from the config the tests write; no reading is done by a real service."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import yaml
from fastapi.testclient import TestClient

from api.app import create_app
from engine import acquisition, watch
from engine.config import load_config
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

NOW = datetime(2030, 3, 4, 9, 0, tzinfo=UTC)
_CTX = WriteContext(actor="engine", trust="trusted", op="test.acquisition")
TOKEN = "test-token-value"
LIMIT_UNTIL = NOW + timedelta(hours=5)


def _make(tmp_path, sources):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    (ws.config_dir / "watch.yaml").write_text(
        yaml.safe_dump({"version": 1, "sources": sources, "sorting": "rules"}), encoding="utf-8"
    )
    cfg = load_config(ws.config_dir, env={})
    return ws, cfg, Store(ws.db_path, cfg=cfg)


def _source(source_id, label, **settings):
    return {
        "id": source_id,
        "connector": "fake",
        "label": label,
        "first_run": "all",
        "settings": {"items": [], **settings},
    }


def _run(tx, source, *, older=None, reach=None, finished=None):
    auth = {"first_window": {"days": 7, "max_items": 50, "granted_at": NOW.isoformat(), "by": "connect"}}
    if reach:
        auth["reach"] = {"days": reach, "max_items": 500, "granted_at": NOW.isoformat(), "by": "p"}
    tx.create(
        "watch_run",
        {
            "source": source,
            "started_at": NOW.isoformat(),
            "outcome": "baseline",
            "looked_back_to": (NOW - timedelta(days=reach or 7)).date().isoformat(),
            "authorization": auth,
            "older_read": older,
            **({"older_finished_at": finished} if finished else {}),
        },
        _CTX,
    )


def _request(tx, state, *, source=None, scope=None, **extra):
    data = {"task": "notes", "origin": "input", "state": state, "created_at": NOW.isoformat(), **extra}
    if source:
        data.update(intake=source, **({"scope": scope} if scope else {}))
    tx.create("request", data, _CTX)


def _seed(store, *, finding_kind="reading"):
    """Source `a`: history held by a spending limit. Source `b`: older mail still being found. New mail queued."""
    limit = {"kind": "budget", "period": "day", "until": LIMIT_UNTIL.isoformat()}
    with store.transaction() as tx:
        _run(tx, "a", reach=90)
        _run(
            tx,
            "b",
            reach=60,
            older={
                "since": "2030-01-01",
                "before": "2030-02-01",
                "left": 10,
                "kind": finding_kind,
                "stopped_at": NOW.isoformat(),
                "at": NOW.isoformat() if finding_kind == "reading" else LIMIT_UNTIL.isoformat(),
                "tries": 0,
                "gave_up": False,
                "taken": 3,
                "reach": 60,
            },
        )
        for _ in range(2):
            _request(tx, "done", source="a", scope="reach")
        for _ in range(3):
            _request(tx, "queued", source="a", scope="reach", cause=limit, waiting="Paused until tomorrow")
        for _ in range(3):
            _request(tx, "done", source="b", scope="reach")
        for _ in range(2):
            _request(tx, "queued")
        _request(tx, "running")


@pytest.fixture
def seeded(tmp_path):
    ws, cfg, store = _make(tmp_path, [_source("a", "Work inbox"), _source("b", "Home inbox")])
    _seed(store)
    yield ws, cfg, store
    store.close()


def test_the_snapshot_counts_messages_by_source_and_keeps_history_apart_from_new_mail(seeded):
    _ws, cfg, store = seeded
    found = acquisition.snapshot(store, cfg, NOW)
    a, b = found.sources
    assert (a.reading, a.days, a.discovery) == ("reach", 90, "finished")
    assert (a.history.found, a.history.done, a.history.held) == (5, 2, 3)
    assert (a.held_reason, a.held_until) == ("limit", LIMIT_UNTIL.isoformat())
    assert (b.reading, b.days, b.discovery, b.history.done) == ("reach", 60, "finding", 3)
    assert found.history.finding and found.history.active and not found.history.complete
    assert (found.history.counts.found, found.history.counts.done, found.history.counts.held) == (8, 5, 3)
    # Mail that arrived from now on is counted on its own, never as history.
    assert (found.new_mail.waiting, found.new_mail.running) == (2, 1)
    # Discovery between slices still moves, so nothing is said to be stopped.
    assert found.history.stopped_reason is None


def test_the_store_counts_what_find_matches(seeded):
    _ws, _cfg, store = seeded
    view = store.read()
    for state in ("done", "queued", "running"):
        for scope in ("reach", None):
            where = {"intake": "a", "scope": scope, "state": state}
            assert view.count("request", where) == len(view.find("request", where))


def test_finished_requests_are_counted_by_scope_in_one_grouped_count_with_older_ones_kept_apart(tmp_path):
    # Requests from before scopes were kept count as older mail when they say so, else as the first window; a request
    # not finished, or another source's, is never counted; the grouped count gives what one count per scope gave.
    ws, cfg, store = _make(tmp_path, [_source("a", "Work inbox"), _source("b", "Home inbox")])
    with store.transaction() as tx:
        for state in ("done", "review", "queued"):
            for scope in ("first_window", "reach", "look_back", None):
                _request(tx, state, source="a", scope=scope)
            _request(tx, state, source="a", intake_older=True)
        _request(tx, "done", source="b", scope="reach")
    view = store.read()
    one_by_one = {"first_window": 0, "reach": 0, "look_back": 0}
    for state in acquisition._DONE:
        for scope in one_by_one:
            one_by_one[scope] += view.count("request", {"intake": "a", "scope": scope, "state": state})
        older = view.count("request", {"intake": "a", "scope": None, "intake_older": True, "state": state})
        one_by_one["reach"] += older
        one_by_one["first_window"] += view.count("request", {"intake": "a", "scope": None, "state": state}) - older
    assert acquisition._finished(view, "a") == one_by_one == {"first_window": 4, "reach": 4, "look_back": 2}
    tally = view.tally("request", {"intake": "a"}, ("state", "scope"))
    assert tally[("done", None)] == 2 and tally[("queued", "reach")] == 1 and ("failed", None) not in tally
    assert view.tally("request", {"intake": "a"}, ("intake_older",)) == {(0,): 12, (1,): 3}
    store.close()


def _client(ws, cfg):
    app = create_app(ws, cfg, TOKEN, ui_dist=ws.root / "no-ui", start_worker=False)
    client = TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})
    return client, app


def test_the_header_the_notice_and_came_in_show_the_snapshots_numbers(seeded):
    ws, cfg, store = seeded
    store.close()
    client, _app = _client(ws, cfg)
    snap = client.get("/api/today/acquisition").json()
    notice = client.get("/api/today/learning").json()
    status = client.get("/api/status").json()["assistant"]
    check = client.post("/api/today/arrived/check").json()
    snap_after = client.get("/api/today/acquisition").json()

    counts = snap["history"]["counts"]
    assert (counts["found"], counts["done"], counts["held"]) == (8, 5, 3)
    # The notice: read so far, and no total while discovery is still finding.
    assert (notice["state"], notice["read"], notice["of"]) == ("finding", counts["done"], 0)
    # The header: new mail and older mail waiting are counted apart, from the same snapshot.
    assert status["new_waiting"] == snap["new_mail"]["waiting"] == 2
    assert status["older_waiting"] == snap["first_window"]["waiting"] + counts["waiting"]
    assert status["older_held"] == snap["first_window"]["held"] + counts["held"]
    # Came in: what the check says is what the snapshot keeps as the last check.
    last = snap_after["last_check"]
    assert last is not None and snap["last_check"] is None
    assert (check["new_items"], check["changed_items"], check["removed_items"], check["older_found"]) == (
        last["new"],
        last["changed"],
        last["removed"],
        last["older_found"],
    )
    assert check["sources_read"] == last["read"] and check["problems"] == last["problems"]
    assert check["checked_at"].startswith(last["at"][:19])


def test_the_header_names_older_mail_never_new(seeded):
    ws, cfg, store = seeded
    with store.transaction() as tx:
        _request(tx, "running", source="a", scope="reach", created_at=(NOW - timedelta(hours=1)).isoformat())
    store.close()
    client, _app = _client(ws, cfg)
    status = client.get("/api/status").json()["assistant"]
    # The oldest running request is older mail, so the header does not say it is reading new items.
    assert (status["working_on"], status["working_count"]) == ("older", 1)
    snap = client.get("/api/today/acquisition").json()
    assert snap["history"]["counts"]["running"] == 1 and snap["new_mail"]["running"] == 1


def _watch_cfg(tmp_path, sources):
    ws, cfg, store = _make(tmp_path, sources)
    store.close()
    return ws, cfg


def test_a_check_keeps_each_kind_apart_and_a_restart_keeps_the_last_check(tmp_path, monkeypatch):
    sources = [
        _source("ok", "Fine inbox"),
        _source("bad", "Broken inbox", error="auth"),
        _source("off", "Offline inbox"),
        _source("slow", "Slow inbox"),
        _source("busy", "Busy inbox"),
    ]
    ws, cfg = _watch_cfg(tmp_path, sources)
    real = watch.refresh

    def refresh(ws_, store_, cfg_, source_id, *args, **kwargs):
        if source_id == "off":
            return watch.Result(source_id, "offline")
        if source_id == "slow":
            return watch.Result(source_id, "throttled")
        if source_id == "busy":
            return watch.Result(source_id, "busy")
        return real(ws_, store_, cfg_, source_id, *args, **kwargs)

    monkeypatch.setattr(watch, "refresh", refresh)
    client, app = _client(ws, cfg)
    body = client.post("/api/today/arrived/check").json()
    assert (body["sources_read"], body["sources_failed"], body["sources_offline"]) == (1, 1, 1)
    assert (body["sources_throttled"], body["sources_busy"]) == (1, 1)  # a throttled source is not a failed one
    kinds = {p["source"]: p["kind"] for p in body["problems"]}
    assert kinds == {"Broken inbox": "failed", "Offline inbox": "offline", "Slow inbox": "throttled"}
    assert "Sign in to it again" in next(p["why"] for p in body["problems"] if p["kind"] == "failed")

    # A restart: a new app on the same workspace still holds the last check.
    app.state.store.close()
    again, _ = _client(ws, load_config(ws.config_dir, env={}))
    last = again.get("/api/today/acquisition").json()["last_check"]
    assert (last["read"], last["failed"], last["offline"], last["throttled"], last["busy"]) == (1, 1, 1, 1, 1)
    assert {p["kind"] for p in last["problems"]} == {"failed", "offline", "throttled"}


def test_a_check_that_reads_nothing_says_when_each_held_source_is_tried_again_and_last_read(tmp_path):
    ws, cfg, store = _make(
        tmp_path,
        [_source("slow", "Slow inbox", error="throttled"), _source("late", "Late calendar", error="throttled")],
    )
    good = NOW - timedelta(hours=2)
    with store.transaction() as tx:
        tx.create("watch_run", {"source": "slow", "started_at": good.isoformat(), "outcome": "ok"}, _CTX)
    store.close()
    client, app = _client(ws, cfg)
    body = client.post("/api/today/arrived/check").json()
    assert (body["sources_read"], body["sources_throttled"]) == (0, 2)
    held = {p["source"]: p for p in body["problems"]}
    # The retry time is the one the source itself holds, and the last good read is the one it was last actually read at.
    assert all(held[name]["until"] for name in held)
    assert datetime.fromisoformat(held["Slow inbox"]["last_read"]) == good
    assert held["Late calendar"]["last_read"] is None

    # The kept line carries the same, and a restart keeps it.
    app.state.store.close()
    again, _ = _client(ws, load_config(ws.config_dir, env={}))
    kept = {p["source"]: p for p in again.get("/api/today/acquisition").json()["last_check"]["problems"]}
    assert kept == held


def test_a_source_that_fails_partway_never_stops_the_others(tmp_path, monkeypatch):
    ws, cfg = _watch_cfg(tmp_path, [_source("first", "First inbox"), _source("second", "Second inbox")])
    real = watch.refresh

    def refresh(ws_, store_, cfg_, source_id, *args, **kwargs):
        if source_id == "first":
            raise RuntimeError("the connection dropped partway")
        return real(ws_, store_, cfg_, source_id, *args, **kwargs)

    monkeypatch.setattr(watch, "refresh", refresh)
    client, _app = _client(ws, cfg)
    body = client.post("/api/today/arrived/check").json()
    assert (body["sources_read"], body["sources_failed"]) == (1, 1)
    assert body["problems"] == [
        {"kind": "failed", "source": "First inbox", "why": None, "until": None, "last_read": None}
    ]


def test_a_source_that_cannot_be_read_is_told_apart_from_a_quiet_one(tmp_path):
    ws, cfg, store = _make(tmp_path, [_source("quiet", "Quiet inbox"), _source("lost", "Lost inbox")])
    try:
        with store.transaction() as tx:
            tx.create("watch_run", {"source": "quiet", "started_at": NOW.isoformat(), "outcome": "ok"}, _CTX)
            old = NOW - timedelta(days=30)
            tx.create("watch_run", {"source": "lost", "started_at": old.isoformat(), "outcome": "ok"}, _CTX)
        states = {p.source: p.read_state for p in acquisition.snapshot(store, cfg, NOW).sources}
        assert states == {"quiet": "ok", "lost": "stale"}
    finally:
        store.close()


def test_a_read_blocked_on_a_request_names_that_request_so_the_screen_can_open_it(tmp_path):
    ws, cfg, store = _make(tmp_path, [_source("a", "Work inbox"), _source("b", "Home inbox")])
    with store.transaction() as tx:
        _run(tx, "a", reach=90)
        _run(tx, "b", reach=90)
        _request(tx, "needs_you", source="a", scope="reach")
        _request(tx, "queued", source="b", scope="reach", cause={"kind": "budget", "period": "day"})
    found = acquisition.snapshot(store, cfg, NOW)
    a, b = found.sources
    blocking = store.read().find("request", {"intake": "a", "state": "needs_you"})[0]
    assert (a.phase, a.why, a.item) == ("held", "blocked", blocking.id)
    # A hold that is not blocked names no request, and the standing carries each source's item.
    assert (b.why, b.item) == ("limit", None)
    assert {(h.source, h.item) for h in found.standing.held} == {("a", blocking.id), ("b", None)}
    store.close()


def test_a_go_hold_says_whether_it_is_the_sources_own_go_or_the_workspaces_first_go(tmp_path):
    from engine import source_intake
    from engine.dispatcher import FIRST_GO

    ws, cfg, store = _make(tmp_path, [_source("a", "Work inbox"), _source("b", "Home inbox")])
    with store.transaction() as tx:
        _run(tx, "a", reach=90)
        _run(tx, "b", reach=90)
        _request(tx, "needs_you", source="a", scope="reach", approval="required", waiting=source_intake.WAITING)
        _request(tx, "needs_you", source="b", scope="reach", approval="required", waiting=FIRST_GO)
    a, b = acquisition.snapshot(store, cfg, NOW).sources
    # The source's own go names nothing more. A read held by the workspace's first go says so, so no screen offers one
    # for the other.
    assert (a.why, a.item) == ("go", None)
    assert (b.why, b.item) == ("go", acquisition.FIRST_GO_ITEM)
    store.close()


def test_a_read_held_for_a_paused_account_names_that_account_so_the_screen_opens_its_row(tmp_path):
    ws, cfg, store = _make(tmp_path, [_source("a", "Work inbox"), _source("b", "Home inbox")])
    until = (NOW + timedelta(hours=2)).isoformat()
    with store.transaction() as tx:
        _run(tx, "a", reach=90)
        _run(tx, "b", reach=90)
        _request(tx, "queued", source="a", scope="reach", cause={"kind": "paused", "account": "first", "until": until})
        _request(tx, "queued", source="b", scope="reach", cause={"kind": "paused", "account": "second", "until": until})
    found = acquisition.snapshot(store, cfg, NOW)
    a, b = found.sources
    # Each source names the account its own read waits for, not the first account that is paused.
    assert (a.phase, a.why, a.item) == ("held", "pause", "first")
    assert (b.phase, b.why, b.item) == ("held", "pause", "second")
    assert {(h.source, h.item) for h in found.standing.held} == {("a", "first"), ("b", "second")}
    store.close()


def _mailbox(source_id: str, label: str) -> dict:
    settings = {"host": "mail.example.com", "user": f"{source_id}@example.com", "password_ref": "mail"}
    return {**_source(source_id, label), "connector": "mailbox", "settings": settings}


def _read_by_itself(store, source: str, at: datetime, new: int = 0) -> None:
    with store.transaction() as tx:
        tx.create("watch_run", {"source": source, "started_at": at.isoformat(), "outcome": "ok", "new": new}, _CTX)


def test_the_last_check_is_the_latest_reading_whether_asked_for_or_not(tmp_path):
    """S-2789: the line under Came in never tells of an older check while newer mail stands above it."""
    ws, cfg, store = _make(tmp_path, [_mailbox("one", "First inbox"), _mailbox("two", "Second inbox")])
    asked = acquisition.LastCheck(at=(NOW - timedelta(hours=10)).isoformat(), read=2)
    acquisition.keep_last_check(store, asked)
    _read_by_itself(store, "one", NOW - timedelta(hours=11))
    assert acquisition.current(store, cfg, NOW).last_check == asked  # nothing was read after it

    _read_by_itself(store, "one", NOW - timedelta(minutes=5), new=2)
    _read_by_itself(store, "two", NOW - timedelta(minutes=9), new=1)
    last = acquisition.current(store, cfg, NOW).last_check
    assert datetime.fromisoformat(last.at) == NOW - timedelta(minutes=5)
    assert (last.new, last.read, last.problems) == (3, 2, [])

    _read_by_itself(store, "one", NOW)  # the next one finds nothing: only then is there nothing new
    _read_by_itself(store, "two", NOW)
    assert (acquisition.current(store, cfg, NOW).last_check.new) == 0


def test_a_mailbox_left_behind_is_not_covered_by_the_latest_reading(tmp_path):
    ws, cfg, store = _make(tmp_path, [_mailbox("one", "First inbox"), _mailbox("two", "Second inbox")])
    _read_by_itself(store, "one", NOW)
    _read_by_itself(store, "two", NOW - timedelta(hours=9), new=4)
    last = acquisition.current(store, cfg, NOW).last_check
    assert (last.read, last.new) == (1, 0)
    (behind,) = last.problems
    assert (behind.kind, behind.source) == ("behind", "Second inbox")
    assert datetime.fromisoformat(behind.last_read) == NOW - timedelta(hours=9)
