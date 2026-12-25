"""What an AI account row says about the account (design 7.16, 6.16): when it last answered, what it cost today, the
work it passed its check for or failed, and until when a usage limit holds it. Nothing reaches a service."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from engine.ai.account_state import account_states, operational_fingerprint
from engine.ai.checked import account_fingerprint
from engine.ai.pauses import Pauses, pauses_path
from engine.config.schema import ProviderSettings
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

NOW = datetime(2026, 10, 15, 12, 0, tzinfo=UTC)
WRITE = WriteContext(actor="engine", trust="trusted", op="test")


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False})
    cfg.ai.providers["main"] = ProviderSettings(adapter="stub", models={"everyday": "x"})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()


def run(store, at, outcome="ok", cost=0.5, provider="main", error_kind=None, settings=None, tier="routine"):
    """A run as the router records one; `settings` is the fingerprint it was made under (None: from before runs were
    stamped)."""
    data = {
        "task": "notes",
        "provider": provider,
        "model": "x",
        "tier": tier,
        "outcome": outcome,
        "started_at": at.isoformat(),
        "cost_usd": cost,
        "error_kind": error_kind,
        "settings": settings,
    }
    with store.transaction() as tx:
        tx.create("run", data, WRITE)


def test_the_last_answer_and_todays_cost_come_from_the_runs_that_reached_the_account(env):
    ws, cfg, store = env
    run(store, NOW - timedelta(hours=2), cost=0.25)
    run(store, NOW - timedelta(hours=1), cost=0.5)
    run(store, NOW - timedelta(minutes=30), outcome="error", cost=9)  # failed: not an answer, but it did cost
    run(store, NOW - timedelta(minutes=10), outcome="error", error_kind="offline", cost=0)  # never reached it
    run(store, NOW - timedelta(days=3), cost=4)  # not today
    run(store, NOW - timedelta(hours=1), provider="other", cost=1)
    state = account_states(ws, store, cfg, NOW)["main"]
    assert state.answered_at == NOW - timedelta(hours=1)
    assert state.spent_today_usd == pytest.approx(9.75)
    assert account_states(ws, store, cfg, NOW)["stub"].answered_at is None


def test_what_it_was_checked_for_follows_the_check_kept_for_its_exact_settings(env):
    ws, cfg, store = env
    assert account_states(ws, store, cfg, NOW)["main"].checked_for == []
    from engine.ai.smoke import _params_for_tier

    ref = "main/everyday"
    kept = {
        ref: {
            "fingerprint": account_fingerprint(cfg, ref),
            "params": [list(p) for t in cfg.ai.tiers for p in _params_for_tier(cfg, t)],
            "failed": [],
            "complete": True,
            "at": NOW.isoformat(),
        }
    }
    (ws.private_dir).mkdir(parents=True, exist_ok=True)
    (ws.private_dir / "ai-checked.json").write_text(json.dumps(kept), encoding="utf-8")
    state = account_states(ws, store, cfg, NOW)["main"]
    assert state.checked_for == list(cfg.ai.tiers) and state.check_failed_for == []
    assert state.checked_at == NOW
    # Renaming it changes nothing about its check; changing how it connects does.
    cfg.ai.providers["main"].label = "Main account"
    assert account_states(ws, store, cfg, NOW)["main"].checked_for == list(cfg.ai.tiers)
    cfg.ai.providers["main"].models = {"everyday": "y"}
    assert account_states(ws, store, cfg, NOW)["main"].checked_for == []


def test_a_pause_says_until_when(env):
    ws, cfg, store = env
    until = NOW + timedelta(hours=2)
    Pauses(pauses_path(store), lambda: NOW).pause("main", until)
    state = account_states(ws, store, cfg, NOW)["main"]
    assert state.paused_until == until
    assert account_states(ws, store, cfg, until + timedelta(minutes=1))["main"].paused_until is None


def test_build_79s_row_an_old_answer_then_failures_reads_as_failing_and_reaches_the_api_shape(env):
    """The row said "Ready · answered 16 hours ago" while every later call failed (S-0875): with the runs recorded, the
    one readiness says failing, names the kind of work and the failure, and fills the API's view as it is."""
    from api.schemas import AccountReadinessView
    from engine.ai.account_state import FAILING, readiness_fields
    from engine.today import zone

    ws, cfg, store = env
    run(store, NOW - timedelta(hours=16))
    run(store, NOW - timedelta(hours=2), outcome="error", error_kind="auth", cost=0)
    found = account_states(ws, store, cfg, NOW)["main"]
    assert found.answered_at == NOW - timedelta(hours=16)  # the history is kept
    assert found.readiness.state == FAILING and found.readiness.failing_for == ["routine"]
    view = AccountReadinessView(**readiness_fields("main", found.readiness, zone(cfg)))
    assert view.state == FAILING and view.failure_kind == "auth" and view.last_success_at is not None


def test_a_busy_account_never_hides_a_quiet_accounts_history(env):
    """Readiness read the newest 300 runs of every account together: 350 runs on a busy account pushed a quiet one's
    success out, and it read as untested. Each account now reads its own newest runs (S-0885)."""
    from engine.ai.account_state import READY

    ws, cfg, store = env
    cfg.ai.providers["quiet"] = ProviderSettings(adapter="stub", models={"everyday": "x"})
    run(store, NOW - timedelta(hours=2), provider="quiet")
    with store.transaction() as tx:
        for n in range(350):
            data = {
                "task": "notes",
                "provider": "main",
                "model": "x",
                "tier": "routine",
                "outcome": "ok",
                "started_at": (NOW - timedelta(minutes=n)).isoformat(),
                "cost_usd": 0.0,
            }
            tx.create("run", data, WRITE)
    quiet = account_states(ws, store, cfg, NOW)["quiet"]
    assert quiet.answered_at is not None and quiet.readiness.state == READY


def test_runs_under_an_accounts_earlier_settings_say_nothing_about_it_now(env):
    """A success before the account's settings changed is not readiness for the account as it is now; history from
    before the app first saw the settings still counts, and work since the change does (S-0885)."""
    from engine.ai.account_state import READY, UNTESTED

    ws, cfg, store = env
    run(store, NOW - timedelta(hours=1))
    assert account_states(ws, store, cfg, NOW)["main"].readiness.state == READY  # first seen: its history counts
    cfg.ai.providers["main"] = cfg.ai.providers["main"].model_copy(update={"models": {"everyday": "another-model"}})
    changed = account_states(ws, store, cfg, NOW)["main"]
    assert changed.readiness.state == UNTESTED and changed.answered_at is None
    run(store, NOW + timedelta(minutes=5), settings=operational_fingerprint(cfg, "main"))  # made under the new ones
    assert account_states(ws, store, cfg, NOW + timedelta(minutes=6))["main"].readiness.state == READY
    cfg.ai.providers["main"] = cfg.ai.providers["main"].model_copy(update={"allowed_data": ["open", "internal"]})
    assert (
        account_states(ws, store, cfg, NOW + timedelta(minutes=6))["main"].readiness.state == READY
    )  # not operational


def test_an_accounts_runs_are_read_through_its_index_with_no_sort_of_the_history(env):
    """Readiness stays bounded as runs accumulate: one account's newest runs come from the index on the account and the
    start time, newest first, with no sort of the whole history."""
    _, _, store = env
    view = store.read()
    plan = view._c.execute(
        "EXPLAIN QUERY PLAN SELECT * FROM records INDEXED BY run_provider_started WHERE kind='run' AND deleted=0 "
        "AND json_extract(data, '$.provider') = ? ORDER BY json_extract(data, '$.started_at') DESC LIMIT ?",
        ("main", 10),
    ).fetchall()
    text = " ".join(str(tuple(row)) for row in plan)
    assert "run_provider_started" in text and "TEMP B-TREE" not in text


# ---- readiness across changes of settings (Batch 1C review, follow-up 2) -------------------------------------------


def _with_models(cfg, models: dict[str, str]):
    cfg.ai.providers["main"] = cfg.ai.providers["main"].model_copy(update={"models": models})
    return operational_fingerprint(cfg, "main")


def test_going_back_to_earlier_settings_brings_their_history_back_and_drops_the_other_settings(env):
    """A then B then A: the history made under A speaks for A again; B's failure says nothing about A."""
    from engine.ai.account_state import FAILING, READY, UNTESTED

    ws, cfg, store = env
    a = _with_models(cfg, {"everyday": "model-a"})
    run(store, NOW - timedelta(hours=3), settings=a)
    assert account_states(ws, store, cfg, NOW)["main"].readiness.state == READY
    b = _with_models(cfg, {"everyday": "model-b"})
    assert account_states(ws, store, cfg, NOW)["main"].readiness.state == UNTESTED
    run(store, NOW - timedelta(hours=1), "error", error_kind="auth", settings=b)
    assert account_states(ws, store, cfg, NOW)["main"].readiness.state == FAILING
    assert _with_models(cfg, {"everyday": "model-a"}) == a
    back = account_states(ws, store, cfg, NOW)["main"].readiness
    assert back.state == READY and back.failing_for == []


def test_work_after_a_change_counts_even_before_the_status_is_next_read_and_a_call_begun_before_it_doesnt(env):
    """Each run carries the settings its call began under: a run made under the new settings before readiness was next
    worked out counts for them, and a call that began under the old settings and failed after the change does not."""
    from engine.ai.account_state import READY

    ws, cfg, store = env
    old = _with_models(cfg, {"everyday": "model-a"})
    run(store, NOW - timedelta(hours=2), settings=old)
    account_states(ws, store, cfg, NOW - timedelta(hours=2))  # the status read under the old settings
    new = _with_models(cfg, {"everyday": "model-b"})
    run(store, NOW - timedelta(minutes=30), settings=new)  # made before the status is next read
    run(store, NOW - timedelta(minutes=20), "error", error_kind="provider_down", settings=old)  # in flight across it
    now = account_states(ws, store, cfg, NOW)["main"].readiness
    assert now.state == READY and now.failing_for == []


def test_a_quiet_tier_keeps_its_history_inside_a_busy_account(env):
    """An account doing both kinds of work: 150 newer routine runs used to push the deep tier's failure out of the
    account's window, so the account read ready for deep work it was failing."""
    from engine.ai.account_state import FAILING

    ws, cfg, store = env
    stamp = operational_fingerprint(cfg, "main")
    run(store, NOW - timedelta(hours=5), tier="deep", settings=stamp)
    run(store, NOW - timedelta(hours=4), "error", error_kind="provider_down", tier="deep", settings=stamp)
    with store.transaction() as tx:
        for n in range(150):
            data = {
                "task": "notes",
                "provider": "main",
                "model": "x",
                "tier": "routine",
                "outcome": "ok",
                "started_at": (NOW - timedelta(minutes=n)).isoformat(),
                "cost_usd": 0.0,
                "settings": stamp,
            }
            tx.create("run", data, WRITE)
    found = account_states(ws, store, cfg, NOW)["main"].readiness
    assert found.state == FAILING and found.failing_for == ["deep"]


def test_the_router_stamps_each_run_with_the_settings_its_call_began_under(env):
    from engine.ai.adapters.stub import set_responder
    from engine.ai.router import Router
    from engine.ai.task import AiTask

    ws, cfg, store = env
    cfg.ai.providers["main"].allowed_data = ["open", "internal", "restricted"]
    set_responder(lambda task: "{}")
    try:
        Router(cfg, store, env={}).call(
            AiTask("notes", "Do it.", "", "Input.", {}), request_id=None, use="main/everyday"
        )
    finally:
        set_responder(None)
    [stored] = [r.data for r in store.read().list("run") if r.data["provider"] == "main"]
    assert stored["settings"] == operational_fingerprint(cfg, "main")


def test_a_run_whose_settings_changed_while_it_ran_is_counted_for_the_settings_it_began_under(env):
    """The account's settings change while a call runs (they apply at once): the run is stamped with the settings its
    call began under, so readiness never credits the new settings with it (source review, finding 6)."""
    from engine.ai.adapters.stub import set_responder
    from engine.ai.router import Router
    from engine.ai.task import AiTask

    ws, cfg, store = env
    cfg.ai.providers["main"].allowed_data = ["open", "internal", "restricted"]
    before = operational_fingerprint(cfg, "main")
    router = Router(cfg, store, env={})
    import copy

    changed = copy.deepcopy(cfg)
    changed.ai.providers["main"].auth = "env:ANOTHER_KEY_NAME"

    def mid_call(task):
        router.cfg = changed  # the person saves new settings while the call is running
        return "{}"

    set_responder(mid_call)
    try:
        router.call(AiTask("notes", "Do it.", "", "Input.", {}), request_id=None, use="main/everyday")
    finally:
        set_responder(None)
    assert operational_fingerprint(changed, "main") != before
    [stored] = [r.data for r in store.read().list("run") if r.data["provider"] == "main"]
    assert stored["settings"] == before
