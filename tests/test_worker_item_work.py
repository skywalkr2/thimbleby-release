"""A worker item does only the work that item needs (S-1173): what it reads grows with what it uses, never with the size
of the workspace, and the answers are the ones reading everything gave. The counts are JSON texts parsed and records
asked for, never times, so a small machine cannot fail them and a read of every record would."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from engine import intake, learn, packet, refusals, sides
from engine.config.schema import KnowledgeSettings
from engine.names import People
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_refusals import NOW as RUN_NOW
from tests.test_refusals import TODAY as RUN_TODAY
from tests.test_refusals import a_run
from tests.test_standing_yes import FORMS, build

NOW = datetime(2026, 6, 1, 9, 0, tzinfo=UTC)
TODAY = date(2026, 6, 1)
TASK = "notes"
_TEST = WriteContext(actor="engine", trust="trusted", op="test.worker-item-work")


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()


class _Parses:
    """The JSON texts parsed while it is on."""

    def __init__(self, monkeypatch):
        self.count = 0
        real = json.loads

        def loads(*args, **kwargs):
            self.count += 1
            return real(*args, **kwargs)

        monkeypatch.setattr(json, "loads", loads)

    def reset(self) -> int:
        found, self.count = self.count, 0
        return found


class _RequestsParsed:
    """The stored requests made from their rows while it is on: a batched read parses one text per batch as well, so the
    JSON texts are not the count."""

    def __init__(self, monkeypatch):
        import engine.storage.store as store_module

        self.count = 0
        real = store_module._stored

        def stored(row):
            made = real(row)
            if made.kind == "request":
                self.count += 1
            return made

        monkeypatch.setattr(store_module, "_stored", stored)

    def reset(self) -> int:
        found, self.count = self.count, 0
        return found


# ---- the versions a run's packet is held against -----------------------------------------------------------------


def test_a_snapshot_of_versions_holds_its_moment_and_reads_only_the_record_asked_for(env, monkeypatch):
    _, cfg, store = env
    with store.transaction() as tx:
        kept = tx.create("action", {"text": "Keep", "owners": [{"person": cfg.workspace.user.person}]}, _TEST)
        gone = tx.create("action", {"text": "Gone", "owners": [{"person": cfg.workspace.user.person}]}, _TEST)
        tx.delete("action", gone.id, _TEST, read_version=gone.version)
    parses = _Parses(monkeypatch)
    snapshot = store.version_snapshot()
    try:
        with store.transaction() as tx:  # an edit after the moment: the snapshot still says what it was
            tx.update("action", kept.id, {"text": "Changed"}, _TEST, read_version=kept.version)
        parses.reset()
        assert snapshot[("action", kept.id)] == kept.version
        assert ("action", gone.id) not in snapshot  # only live records, as `versions()` gave
        assert ("action", "ACT-99999") not in snapshot and (None, kept.id) not in snapshot
        with pytest.raises(KeyError):
            snapshot[("action", gone.id)]
        assert parses.reset() == 0
        assert store.read().get("action", kept.id).version == kept.version + 1
    finally:
        snapshot.close()


# ---- the runs a task kind has had --------------------------------------------------------------------------------


def _old_runs(view, task_kind):
    """The runs as they were found before: every request with a change parsed, each with its change."""
    return [
        (r.id, c.id)
        for r in view.shared_having("request", ("changeset",))
        if r.data.get("task") == task_kind
        and r.data.get("changeset")
        and (c := view.get("changeset", r.data["changeset"])) is not None
        and c.data.get("run")
    ]


def test_the_runs_found_are_the_ones_reading_every_request_found(env):
    _, _, store = env
    for _ in range(3):
        a_run(store, TASK, ["evidence"])
    other = a_run(store, "ask", ["evidence"])
    no_run = a_run(store, TASK, [])
    deleted = a_run(store, TASK, [])
    empty = a_run(store, TASK, [])
    with store.transaction() as tx:
        request = tx.get("request", no_run)
        no_run_set = tx.get("changeset", request.data["changeset"])
        tx.update("changeset", no_run_set.id, {"run": None}, _TEST, read_version=no_run_set.version)
        request = tx.get("request", deleted)
        changeset = tx.get("changeset", request.data["changeset"])
        tx.delete("changeset", changeset.id, _TEST, read_version=changeset.version)
        request = tx.get("request", empty)
        tx.update("request", empty, {"changeset": ""}, _TEST, read_version=request.version)
    view = store.read()
    found = [(r, c) for r, c, _ in refusals._runs(view, TASK)]
    assert found == _old_runs(view, TASK) and len(found) == 3
    assert other not in [r for r, _ in found]
    assert [r.id for r, _ in refusals.recent_runs(view, TASK, 2)] == [r for r, _ in found[-2:]]


def test_counting_the_last_runs_parses_those_runs_and_not_every_run_there_was(tmp_path, monkeypatch):
    old = RUN_NOW - timedelta(days=400)
    parses = {}
    for kept in (10, 80):
        ws = init_workspace(tmp_path / f"w{kept}", template=DEMO_B, git=False)
        store = Store(ws.db_path, cfg=ws.config(env={}, flags={}))
        try:
            for _ in range(kept):
                a_run(store, TASK, ["evidence"], at=old)
            a_run(store, TASK, ["targets"])
            counter = _Parses(monkeypatch)
            with store.read_scope():
                counts, runs = refusals.counted(store.read(), TASK, 1)
                floor = refusals.floor_counts(store.read(), TASK, KnowledgeSettings(), RUN_TODAY, ZoneInfo("UTC"))
            parses[kept] = counter.reset()
            monkeypatch.undo()
            assert counts == {"targets": 1} and runs == 1 and floor == {"targets": 1}
        finally:
            store.close()
    # Eight times the old runs cost nothing more: only the last run and the runs inside the floor's days are parsed.
    assert parses[80] <= parses[10] + 8, parses


# ---- what a to-do's calendar entry needs ---------------------------------------------------------------------


@pytest.mark.parametrize("form", FORMS[:1])
def test_keeping_the_calendar_parses_the_to_dos_with_a_reminder_not_every_to_do(tmp_path, demo, monkeypatch, form):
    rem = build(tmp_path, demo, form)
    try:
        rem.todo(minutes=90)
        with rem.env.store.transaction() as tx:
            for n in range(120):
                tx.create(
                    "action", {"text": f"Finished {n}", "owners": [{"person": rem.env.pm}], "status": "done"}, _TEST
                )
        parses = _Parses(monkeypatch)
        assert rem.sweeper.keep_calendar() is False
        assert parses.count < 40, parses.count  # 121 to-dos, one with a reminder time
    finally:
        monkeypatch.undo()
        rem.env.close()


# ---- the open actions a packet lists -------------------------------------------------------------------------


def test_the_open_actions_are_listed_without_reading_the_finished_ones(env, monkeypatch):
    ws, cfg, store = env
    with store.transaction() as tx:
        for n in range(150):
            tx.create(
                "action",
                {"text": f"Finished {n}", "owners": [{"person": cfg.workspace.user.person}], "status": "done"},
                _TEST,
            )
        tx.create(
            "action",
            {"text": "Dropped one", "owners": [{"person": cfg.workspace.user.person}], "status": "dropped"},
            _TEST,
        )
        opened = [
            tx.create("action", {"text": f"Open {n}", "owners": [{"person": cfg.workspace.user.person}]}, _TEST).id
            for n in range(2)
        ]
    people = People(store, cfg)
    parses = _Parses(monkeypatch)
    text = packet._open_actions(store, people, today=TODAY)
    assert parses.count < 60, parses.count
    monkeypatch.undo()
    assert [line.split()[1] for line in text.splitlines()][-2:] == opened
    assert "Finished" not in text and "Dropped" not in text


def test_a_record_without_the_field_is_one_of_those_that_are_not_left_out(env):
    _, cfg, store = env
    with store.transaction() as tx:
        a = tx.create("action", {"text": "Open", "owners": [{"person": cfg.workspace.user.person}]}, _TEST)
        tx.create(
            "action", {"text": "Done", "owners": [{"person": cfg.workspace.user.person}], "status": "done"}, _TEST
        )
    ids = [r.id for r in store.read().shared_except("action", "status", ("done", "dropped"))]
    assert a.id in ids and all(store.read().get("action", i).data.get("status") not in ("done", "dropped") for i in ids)


# ---- the queue the worker reads at every step --------------------------------------------------------------------


def test_the_queue_is_parsed_again_only_for_the_requests_that_changed(env, monkeypatch):
    ws, cfg, store = env
    for n in range(12):
        intake.hand_in(ws, store, pasted=f"Message {n}.", now=NOW)
    held: dict = {}
    first = store.read().requests_unfinished_reusing(held)
    assert [r.id for r in first] == [r.id for r in store.read().requests_unfinished()]
    parses = _RequestsParsed(monkeypatch)
    again = store.read().requests_unfinished_reusing(held)
    assert parses.reset() == 0 and [r.id for r in again] == [r.id for r in first]
    with store.transaction() as tx:
        one = tx.get("request", first[3].id)
        tx.update("request", one.id, {"waiting": "Changed meanwhile"}, _TEST, read_version=one.version)
    parses.reset()
    changed = store.read().requests_unfinished_reusing(held)
    assert parses.reset() == 1
    assert {r.id: (r.version, r.data) for r in changed} == {
        r.id: (r.version, r.data) for r in store.read().requests_unfinished()
    }
    assert next(r for r in changed if r.id == one.id).data["waiting"] == "Changed meanwhile"


# ---- learning from a correction ----------------------------------------------------------------------------


def test_the_inputs_that_came_after_are_found_among_the_changes_made_since_not_all_of_them(env, monkeypatch):
    ws, cfg, store = env
    touched = {("action", "ACT-1")}
    since = NOW

    def changed(at: datetime, set_aside: bool = False) -> str:
        handed = intake.hand_in(ws, store, pasted=f"Input made {at.isoformat()}", now=at)
        with store.transaction() as tx:
            request = tx.get("request", handed.request)
            mark = {"set_aside": {"section": "notices", "by": "rule", "reason": "x"}} if set_aside else {}
            made = tx.create(
                "changeset",
                {
                    "request": request.id,
                    "run": None,
                    "status": "applied",
                    "trust": "trusted",
                    "created_at": at.isoformat(),
                    "ops": [{"index": 0, "status": "applied", "records": [{"kind": "action", "id": "ACT-1"}]}],
                },
                _TEST,
            )
            tx.update("request", request.id, {"changeset": made.id, **mark}, _TEST, read_version=request.version)
        return request.id

    for n in range(40):
        changed(since - timedelta(days=30 + n))
    after = [changed(since + timedelta(hours=n + 1)) for n in range(3)]
    changed(since + timedelta(hours=9), set_aside=True)  # mail set aside as not work is never taught from
    found = learn._later(store, cfg, since, touched, None)
    assert [r.id for _, r in found] == after
    store.close()
    store = Store(ws.db_path, cfg=cfg)
    parses = _Parses(monkeypatch)
    learn._later(store, cfg, since, touched, None)
    assert parses.count < 40, parses.count  # the 40 old changes are never read
    monkeypatch.undo()
    store.close()


# ---- who the people are, and the settings -------------------------------------------------------------------


def test_each_persons_sides_are_read_from_sides_worked_out_once(env, monkeypatch):
    _, cfg, store = env
    with store.transaction() as tx:
        for n in range(40):
            tx.create("person", {"full_name": f"Person Number{n}"}, _TEST)
    built = {"n": 0}
    real = sides._side_list

    def counting(view, config):
        built["n"] += 1
        return real(view, config)

    monkeypatch.setattr(sides, "_side_list", counting)
    People.for_input(store, cfg, "REQ-1", "")
    assert built["n"] <= 4, built


def test_the_settings_are_read_again_only_when_a_file_or_the_environment_changed(tmp_path, monkeypatch):
    from engine.worker import Events, Worker

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={})
    store = Store(ws.db_path, cfg=cfg)
    try:
        counted = {"n": 0}
        from engine.config import load_config as real

        def counting(*args, **kwargs):
            counted["n"] += 1
            return real(*args, **kwargs)

        monkeypatch.setattr("engine.config.load_config", counting)
        worker = Worker(ws, store, cfg, Events(), now=lambda: NOW)
        first = worker._settings_now()
        assert worker._settings_now() is first and counted["n"] == 1
        target = ws.config_dir / "server.yaml"
        target.write_text(target.read_text(encoding="utf-8") + "\n# a change\n", encoding="utf-8")
        assert worker._settings_now() is not first and counted["n"] == 2
        monkeypatch.setenv("THIMBLEBY__UI__THEME", "dark")
        worker._settings_now()
        assert counted["n"] == 3
    finally:
        store.close()
