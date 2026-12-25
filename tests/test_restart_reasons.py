"""A restart prompt is the list of what it waits for (S-0949): it names every reason, drops a settings reason when the
saved setting is put back, keeps the other reasons, and releases the work it held only when no reason and no other wait
remains."""

from datetime import timedelta

import pytest

from engine.config import load_config
from engine.config.yaml_edit import set_key
from engine.storage import Store, WriteContext
from engine.worker import ADD_ONS, RESTART_NEEDED, RESTORE, Events, Worker
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

KEY = "storage.export.commit"
NEXT_IN_LINE = "With the assistant, next in line"


@pytest.fixture
def setup(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = load_config(ws.config_dir, env={})
    store = Store(ws.db_path, cfg=cfg)
    asked: list[bool] = []
    worker = Worker(ws, store, cfg, Events(), on_restart=lambda: asked.append(True))
    yield ws, cfg, store, worker, asked
    store.close()


def _flip(ws, cfg, to=None):
    """Save the restart-needing key as the opposite of the value in use (or `to`); returns the original value."""
    path = ws.config_dir / "storage.yaml"
    path.write_text(
        set_key(
            path.read_text(encoding="utf-8"),
            ["export", "commit"],
            (not cfg.storage.export.commit) if to is None else to,
        ),
        encoding="utf-8",
    )


def _queue(store, cause=None, waiting=None):
    with store.transaction() as tx:
        return tx.create(
            "request",
            {
                "task": "notes",
                "origin": "input",
                "state": "queued",
                "cause": cause,
                "waiting": waiting,
                "created_at": "2026-12-01T00:00:00+00:00",
            },
            WriteContext("engine", "trusted", "t"),
        ).id


def _waiting(store, request):
    return store.read().get("request", request).data["waiting"]


def test_a_changed_setting_that_needs_a_restart_names_its_key_and_holds_the_work(setup):
    ws, cfg, store, worker, asked = setup
    request = _queue(store)
    _flip(ws, cfg)
    assert worker.needs_restart() is True and worker.restart_for == [KEY]
    worker._hold_queued()
    assert _waiting(store, request) == RESTART_NEEDED and asked == []


def test_putting_the_setting_back_clears_the_prompt_and_releases_the_held_work(setup):
    ws, cfg, store, worker, asked = setup
    request = _queue(store)
    original = cfg.storage.export.commit
    _flip(ws, cfg)
    assert worker.needs_restart()
    worker.run_pending()  # held, not run
    assert _waiting(store, request) == RESTART_NEEDED
    _flip(ws, cfg, to=original)
    assert worker.needs_restart() is False
    assert worker.restart_needed is None and worker.restart_for == []
    assert _waiting(store, request) is None and asked == []


def test_a_change_that_needs_no_restart_never_sets_the_prompt_without_a_reason(setup):
    ws, cfg, store, worker, _ = setup
    path = ws.config_dir / "storage.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "\n# a note the person added\n", encoding="utf-8")
    assert worker.needs_restart() is False
    assert worker.restart_needed is None and worker.restart_for == []
    # a stale prompt with nothing to name is dropped, never kept
    worker.restart_needed = RESTART_NEEDED
    assert worker.needs_restart() is False and worker.restart_needed is None


def test_a_failed_read_after_a_valid_one_keeps_the_reasons_and_the_hold(setup):
    ws, cfg, store, worker, _ = setup
    request = _queue(store)
    original = cfg.storage.export.commit
    _flip(ws, cfg)
    assert worker.needs_restart()
    worker._hold_queued()
    good = (ws.config_dir / "storage.yaml").read_text(encoding="utf-8")
    (ws.config_dir / "storage.yaml").write_text("export: [this does not load\n", encoding="utf-8")
    assert worker.needs_restart() is True and worker.restart_for == [KEY]
    assert _waiting(store, request) == RESTART_NEEDED
    (ws.config_dir / "storage.yaml").write_text(good, encoding="utf-8")
    assert worker.needs_restart() is True and worker.restart_for == [KEY]
    _flip(ws, cfg, to=original)
    assert worker.needs_restart() is False and _waiting(store, request) is None


def test_a_failed_read_with_nothing_waiting_starts_no_hold(setup):
    ws, cfg, store, worker, _ = setup
    (ws.config_dir / "storage.yaml").write_text("export: [this does not load\n", encoding="utf-8")
    assert worker.needs_restart() is False and worker.restart_needed is None and worker.restart_for == []


def test_a_code_reason_survives_the_settings_reason_clearing(setup):
    ws, cfg, store, worker, _ = setup
    request = _queue(store)
    original = cfg.storage.export.commit
    worker._started_with = (worker._started_with[0], "an older program")
    _flip(ws, cfg)
    assert worker.needs_restart() and worker.restart_for == [KEY, "code"]
    worker._hold_queued()
    _flip(ws, cfg, to=original)
    assert worker.needs_restart() is True and worker.restart_for == ["code"]
    assert _waiting(store, request) == RESTART_NEEDED


def test_an_add_on_and_a_staged_restore_survive_the_settings_reason_clearing(setup):
    ws, cfg, store, worker, _ = setup
    request = _queue(store)
    original = cfg.storage.export.commit
    _flip(ws, cfg)
    assert worker.needs_restart()
    worker.add_ons_changed()
    worker.restore_staged()
    worker._hold_queued()
    _flip(ws, cfg, to=original)
    assert worker.needs_restart() is True and worker.restart_for == [ADD_ONS, RESTORE]
    assert _waiting(store, request) == RESTART_NEEDED
    worker.restore_cancelled()
    assert worker.restart_for == [ADD_ONS] and worker.restart_needed == RESTART_NEEDED
    assert _waiting(store, request) == RESTART_NEEDED


def test_a_staged_restore_cancelled_with_nothing_else_waiting_releases_the_work(setup):
    _, _, store, worker, _ = setup
    request = _queue(store)
    worker.restore_staged()
    worker._hold_queued()
    assert _waiting(store, request) == RESTART_NEEDED
    worker.restore_cancelled()
    assert worker.restart_needed is None and _waiting(store, request) is None


def test_work_that_also_waits_for_an_account_a_limit_or_its_time_keeps_that_wait(setup):
    ws, cfg, store, worker, _ = setup
    ahead = (worker.now() + timedelta(hours=2)).isoformat()
    paused = {"kind": "paused", "account": "a", "until": ahead, "tier": "routine"}
    limit = {"kind": "budget", "until": ahead}
    no_account = {"kind": "no_account"}
    plain = _queue(store, waiting=RESTART_NEEDED)
    others = [_queue(store, cause=c, waiting=RESTART_NEEDED) for c in (paused, limit, no_account)]
    original = cfg.storage.export.commit
    _flip(ws, cfg)
    assert worker.needs_restart()
    _flip(ws, cfg, to=original)
    assert worker.needs_restart() is False
    assert _waiting(store, plain) is None
    for request, cause in zip(others, (paused, limit, no_account), strict=True):
        data = store.read().get("request", request).data
        assert (
            data["state"] == "queued" and data["cause"]["kind"] == cause["kind"]
        )  # still waiting for what it waited for
        assert data["waiting"] != RESTART_NEEDED


def test_a_live_change_beside_a_restart_setting_is_taken_in_and_the_reason_still_clears(setup):
    ws, cfg, store, worker, _ = setup
    original = cfg.storage.export.commit
    name = ws.config_dir / "workspace.yaml"
    name.write_text(set_key(name.read_text(encoding="utf-8"), ["name"], "Changed"), encoding="utf-8")
    _flip(ws, cfg)
    assert worker.needs_restart() and cfg.workspace.name == "Changed" and worker.restart_for == [KEY]
    _flip(ws, cfg, to=original)
    assert worker.needs_restart() is False and cfg.workspace.name == "Changed" and worker.restart_for == []
