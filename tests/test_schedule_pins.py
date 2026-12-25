"""A schedule change is made on purpose: the default of every interval the app schedules by, and the steps of the
background jobs pass in their order, are pinned here, so a change to either fails this file until the pin is moved
with it (design 6.14: a schedule is checked before and after a change, and its frequencies kept)."""

from __future__ import annotations

import pytest

from engine import watch
from engine.ai import model_watch
from engine.config import schema
from engine.worker import Worker
from tests.test_silent_stops import env, worker_of  # noqa: F401  (the fixture and the builder of a worker)


def default_of(model, field):
    return model.model_fields[field].default


#: (what, where it is read, the default now)
INTERVALS = [
    (
        "how long a failed or offline plugin job waits before it is tried again (minutes)",
        ("PluginSettings", "job_retry_minutes"),
        10,
    ),
    ("failures in a row before a plugin is turned off", ("PluginSettings", "failures_before_off"), 3),
    ("mail source read interval (minutes)", ("WatchFile", "mail_read_minutes"), 10),
    ("calendar source read interval (minutes)", ("WatchFile", "calendar_read_minutes"), 10),
    ("a source's own interval, unset: from the kind above", ("WatchSource", "every_minutes"), None),
    ("older mail read retry (minutes)", ("WatchFile", "older_read_retry_minutes"), 10),
    ("full backup interval (hours)", ("BackupSettings", "every_hours"), 24),
    ("backup retry after a failed try (minutes)", ("BackupSettings", "retry_minutes"), 60),
    ("readable export interval (minutes)", ("ExportSettings", "every_minutes"), 60),
    ("export git call limit (seconds)", ("ExportSettings", "git_timeout_seconds"), 60),
    ("update look interval (hours)", ("UpdatesFile", "check_every_hours"), 24),
    ("update look retry (minutes)", ("UpdatesFile", "retry_minutes"), 60),
    ("model watch interval (days)", ("ModelSettings", "check_every_days"), 7),
    ("cost report hours: off until set", ("ProviderSettings", "cost_report_hours"), 0),
]


@pytest.mark.parametrize(("what", "where", "expected"), INTERVALS)
def test_the_default_of_every_scheduled_interval_is_what_it_was(what, where, expected):
    cls, field = where
    assert default_of(getattr(schema, cls), field) == expected, what


def test_the_fixed_rests_and_retries_in_code_are_what_they_were():
    assert Worker.JOBS_WAIT_SECONDS == 60  # the jobs loop's rest between passes
    assert model_watch.RETRY_MINUTES == 60  # the model watch's retry after a look that failed
    assert Worker.SYNC_CHECK_SECONDS == 10
    assert Worker.HEARTBEAT_SECONDS == 60


#: The steps of one background jobs pass, in the order they run.
JOBS_PASS_STEPS = [
    "note_running",
    "run_due_jobs",
    "read_accounts_now",
    "run_due_watches",
    "watch_models_if_due",
    "read_costs_if_due",
    "look_for_update_if_due",
    "export_if_due",
    "settle_learned_if_due",
    "settle_questions_if_due",
    "sweep_kept_secrets_if_due",
    "roll_series_if_due",
    "look_at_the_person_if_due",
    "read_the_week_if_due",
    "offer_goals_if_due",
    "read_areas_if_due",
    "read_arrivals_if_due",
    "ask_about_meetings",
    "notify_if_due",
]


def test_the_jobs_pass_runs_these_steps_in_this_order(env):  # noqa: F811
    worker = worker_of(env)
    ran: list[str] = []
    for name in JOBS_PASS_STEPS:
        setattr(worker, name, lambda *a, _n=name, **k: ran.append(_n))
    worker._jobs_pass()
    # The pass starts the acts' own thread, which reads the store: it ends before the store is closed.
    worker.act_run.stop()
    worker.act_run.wait(10)
    assert ran == JOBS_PASS_STEPS


# ---- a failed or offline read, and a day of missed slots ------------------------------------------------------------


def _as_source(ws, store, settings, every=30):
    """Rewrite the one watched source's settings and reopen the store, as the app does after a settings save."""
    import yaml

    from engine.config import load_config
    from engine.storage import Store

    store.close()
    (ws.config_dir / "watch.yaml").write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "sources": [
                    {"id": "s", "connector": "fake", "label": "Board", "every_minutes": every, "settings": settings}
                ],
            }
        ),
        encoding="utf-8",
    )
    cfg = load_config(ws.config_dir, env={})
    return cfg, Store(ws.db_path, cfg=cfg)


@pytest.mark.parametrize("error", ["offline", "auth", "outage"])
def test_a_failed_or_offline_read_changes_no_state_and_is_due_one_interval_later(tmp_path, error):
    from datetime import timedelta

    from engine import watch
    from tests.test_watch import NOW, make

    items = [{"key": "a", "title": "Plan", "text": "Lunch at noon."}]
    ws, cfg, store = make(tmp_path, [])
    try:
        cfg, store = _as_source(ws, store, {"items": items})
        watch.refresh(ws, store, cfg, "s", NOW)
        good = watch.last_read(store, "s")
        records = {kind: len(store.read().list(kind)) for kind in ("source", "request", "snapshot")}
        cfg, store = _as_source(ws, store, {"error": error})
        later = NOW + timedelta(minutes=30)
        assert watch.refresh(ws, store, cfg, "s", later).outcome in ("offline", "failed")
        assert watch.last_read(store, "s").id == good.id, "no state is carried from a read that failed"
        assert watch.last_read(store, "s").data["state"] == good.data["state"]
        assert {kind: len(store.read().list(kind)) for kind in records} == records
        assert watch.due(store, cfg, later + timedelta(minutes=29)) == []
        assert watch.due(store, cfg, later + timedelta(minutes=30)) == ["s"]
    finally:
        store.close()


def test_after_a_day_of_missed_slots_each_due_source_is_read_once(env):  # noqa: F811
    import yaml

    from engine.config import load_config
    from engine.storage import Store

    ws, _, store, clock = env
    store.close()
    items = [{"key": "a", "title": "Plan", "text": "Lunch at noon."}]
    sources = [
        {"id": name, "connector": "fake", "label": name, "every_minutes": 30, "settings": {"items": items}}
        for name in ("one", "two")
    ]
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump({"version": 1, "sources": sources}), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    store = Store(ws.db_path, cfg=cfg)
    try:
        worker = worker_of((ws, cfg, store, clock))
        assert worker.run_due_watches() == 2
        clock.move(hours=24)  # the computer slept through a day of passes
        assert worker.run_due_watches() == 2, "each source is read once, not once for each missed slot"
        assert worker.run_due_watches() == 0, "and not again until its next interval"
        for name in ("one", "two"):
            assert watch.last_read(store, name).data["state"]["reads"] == 2
    finally:
        store.close()


def test_after_a_day_of_missed_slots_each_due_job_runs_once(tmp_path):
    from datetime import UTC, datetime, timedelta

    from tests.test_today_panels_jobs import workspace

    ws, cfg, store = workspace(tmp_path)
    try:
        start = datetime.now(UTC)
        assert store.plugins.due_jobs(start) == ["p18/tidy"]
        store.plugins.run_job("p18/tidy", start)
        woke = start + timedelta(hours=24)  # a computer waking after a day of missed 60-minute slots
        assert store.plugins.due_jobs(woke) == ["p18/tidy"]
        store.plugins.run_job("p18/tidy", woke)
        assert store.plugins.due_jobs(woke) == [] and store.plugins.due_jobs(woke + timedelta(minutes=59)) == []
        assert len(store.read().find("job_run", {"job": "p18/tidy"})) == 2
    finally:
        store.close()


def test_changing_a_sources_interval_from_30_to_60_minutes_skips_no_read_and_doubles_none(env):  # noqa: F811
    """The next read comes at the new interval, once (S-1089): through the settings route, the worker takes the change
    in as the app does, with the clock moved by the test."""
    import yaml
    from fastapi.testclient import TestClient

    from api.app import create_app
    from engine.config import load_config

    ws, _, store, clock = env
    store.close()
    items = [{"key": "a", "title": "Plan", "text": "Lunch at noon."}]
    source = {"id": "s", "connector": "fake", "label": "Board", "every_minutes": 30, "settings": {"items": items}}
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump({"version": 1, "sources": [source]}), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    app = create_app(ws, cfg, "t", start_worker=False)
    worker = app.state.worker
    worker.now = clock
    client = TestClient(app)
    client.headers["Authorization"] = "Bearer t"
    api = cfg.server.base_path.rstrip("/") + "/api"
    try:
        assert worker.run_due_watches() == 1  # the saved successful read, at the start
        clock.move(minutes=10)
        fingerprint = client.get(f"{api}/settings").json()["fingerprint"]
        done = client.post(f"{api}/watch/sources/s", json={"every_minutes": 60, "fingerprint": fingerprint})
        assert done.status_code == 200, done.text

        def reads() -> int:
            return watch.last_read(worker.store, "s").data["state"]["reads"]

        clock.move(minutes=20)  # 30 minutes after the read: the old interval's boundary
        assert worker.run_due_watches() == 0 and reads() == 1, "nothing is read at the old 30-minute boundary"
        clock.move(minutes=29)
        assert worker.run_due_watches() == 0 and reads() == 1
        clock.move(minutes=1)  # 60 minutes after the read
        assert worker.run_due_watches() == 1 and reads() == 2, "one read at the new interval"
        assert worker.run_due_watches() == 0 and reads() == 2, "and none on an immediate second pass"
    finally:
        app.state.worker.store.close()
