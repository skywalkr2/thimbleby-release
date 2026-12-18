"""A working account never shows a failed check (S-0273): a check that failed and the next one that passed leave no
tier marked failed, whichever kind of check ran second (the whole test, or one account's test for one tier or none)."""

from __future__ import annotations

import pytest

from engine.ai.adapters.stub import set_responder
from engine.ai.checked import check_failed, is_checked, remember
from engine.ai.smoke import account_test, smoke_test
from engine.ai.task import AiError
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, connection_answer


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()
    set_responder(None)


def _refuse(task):
    raise AiError("timeout", "the agent didn't finish")


def _failed_tiers(ws, cfg):
    refs = [f"{n}/{m}" for n, p in cfg.ai.providers.items() for m in p.models]
    return [t for t in cfg.ai.tiers if any(check_failed(ws, cfg, r, t) for r in refs)]


def test_the_whole_test_failing_then_passing_leaves_no_failed_tier(env):
    ws, cfg, store = env
    set_responder(_refuse)
    remember(ws, cfg, smoke_test(cfg, {}, store=store))
    assert _failed_tiers(ws, cfg), "the first check really did fail"
    set_responder(connection_answer)
    remember(ws, cfg, smoke_test(cfg, {}, store=store))
    assert _failed_tiers(ws, cfg) == []


@pytest.mark.parametrize("tier", ["routine", "deep"])
def test_a_failed_whole_test_then_one_tier_test_clears_that_tier_even_when_its_work_reaches_it_by_escalation(env, tier):
    ws, cfg, store = env
    name = next(iter(cfg.ai.providers))
    set_responder(_refuse)
    remember(ws, cfg, smoke_test(cfg, {}, store=store))
    set_responder(connection_answer)
    remember(ws, cfg, account_test(cfg, {}, name, tier=tier, store=store))
    ref = f"{name}/default"
    assert not check_failed(ws, cfg, ref, tier)
    assert is_checked(ws, cfg, ref, tier)


def test_the_accounts_own_test_after_a_failed_check_runs_the_failed_work_again_and_clears_the_line(env):
    """The row's Test (no tier named) after a failed whole check: the person's path, through the route's own steps."""
    from engine.ai.checked import failed_tiers

    ws, cfg, store = env
    name = next(iter(cfg.ai.providers))
    set_responder(_refuse)
    remember(ws, cfg, smoke_test(cfg, {}, store=store))
    again = failed_tiers(ws, cfg, name)
    assert again, "the failed check marked tiers"
    set_responder(connection_answer)
    results = account_test(cfg, {}, name, tiers=again, store=store)
    assert all(r.ref for r in results), "no line about a tier with no account"
    remember(ws, cfg, results)
    assert _failed_tiers(ws, cfg) == []
    assert all(is_checked(ws, cfg, f"{name}/default", t) for t in again)


def test_a_test_that_fails_again_keeps_the_failed_line(env):
    from engine.ai.checked import failed_tiers

    ws, cfg, store = env
    name = next(iter(cfg.ai.providers))
    set_responder(_refuse)
    remember(ws, cfg, smoke_test(cfg, {}, store=store))
    again = failed_tiers(ws, cfg, name)
    remember(ws, cfg, account_test(cfg, {}, name, tiers=again, store=store))
    assert _failed_tiers(ws, cfg) == again


def test_the_rows_test_button_after_a_failed_check_leaves_the_account_with_no_failed_work(tmp_path):
    """The route the row's Test calls, with no tier named: the account list shows no failed work afterwards."""
    from engine.ai.checked import check_failed as failed
    from tests.test_setup import client, make

    ws, cfg, store = make(tmp_path)
    name = next(iter(cfg.ai.providers))
    set_responder(_refuse)
    remember(ws, cfg, smoke_test(cfg, {}, store=store))
    assert any(failed(ws, cfg, f"{name}/default", t) for t in cfg.ai.tiers)
    set_responder(connection_answer)
    c, api = client(ws, cfg, store)
    assert c.post(f"{api}/ai/accounts/{name}/test").json()[0]["ok"] is True
    listed = {a["name"]: a for a in c.get(f"{api}/ai/accounts").json()}
    assert listed[name]["check_failed_for"] == []
