"""One effective chain for a tier's accounts (Batch 1C, design 6.16): routing, the backup checks, Today's check lines
and borrowing all read it. A backup naming exactly the main account and model is left out; a different model of the
same account is a distinct backup; permissions and checks are judged as before. No AI call is made."""

from __future__ import annotations

import pytest

from engine.ai.backup_cover import backup_limits
from engine.ai.chain import effective_chain
from engine.ai.checked import cannot_stand_in, folder_of
from engine.ai.router import choices
from tests.test_silent_stops import account_of, env  # noqa: F401 - the shared fixture


def _two_models(cfg, account: str) -> tuple[str, str]:
    provider = cfg.ai.providers[account]
    main = cfg.ai.tiers["routine"].use
    other_key = next((k for k in provider.models if f"{account}/{k}" != main), None)
    if other_key is None:
        provider.models["second-model"] = "second-model-id"
        other_key = "second-model"
    return main, f"{account}/{other_key}"


def test_a_backup_naming_the_main_account_and_model_is_left_out_everywhere(env):  # noqa: F811
    """Build 79 asked the person to check a backup that was the account already doing the work; the router never
    tried it. Now neither does Today, through the same chain."""
    _, cfg, store, _ = env
    main = cfg.ai.tiers["routine"].use
    cfg.ai.providers[account_of(cfg)].accepted_unchecked = False  # an unchecked backup would be asked about
    cfg.ai.tiers["routine"].fallback = [main, main]
    assert [link.ref for link in effective_chain(cfg, "routine")] == [main]
    assert all(s.tier != "routine" for s in cannot_stand_in(folder_of(store), cfg))
    assert [c.provider for c in choices(cfg, "notes", "open", tier="routine")] == [main.partition("/")[0]]


def test_a_different_model_of_the_same_account_is_a_distinct_backup_that_must_pass_its_check(env):  # noqa: F811
    """A second model of the account is tried after the first (a model can be retired or unable to do something while
    another can), and like any backup it waits for its check, so Today asks about it; it never counts as covering the
    work when the whole account is out."""
    _, cfg, store, _ = env
    account = account_of(cfg)
    main, other = _two_models(cfg, account)
    cfg.ai.providers[account].accepted_unchecked = False
    cfg.ai.tiers["routine"].fallback = [other]
    assert [link.ref for link in effective_chain(cfg, "routine")] == [main, other]
    unchecked = {(s.tier, s.ref) for s in cannot_stand_in(folder_of(store), cfg)}
    assert ("routine", other) in unchecked
    assert [c.model_key for c in choices(cfg, "notes", "open", tier="routine", unchecked=unchecked)] == [
        main.partition("/")[2]
    ]
    cfg.ai.providers[account].accepted_unchecked = True
    picked = choices(cfg, "notes", "open", tier="routine", unchecked=set())
    assert [f"{c.provider}/{c.model_key}" for c in picked] == [main, other]
    assert all(tier != "routine" for tier, _ in backup_limits(cfg, account))  # not coverage for its own work


def test_a_backup_that_may_not_see_the_material_is_still_refused(env):  # noqa: F811
    """The chain changes nothing about permissions: a backup allowed only open material isn't chosen for work."""
    _, cfg, store, _ = env
    first = account_of(cfg)
    cfg.ai.providers["second"] = cfg.ai.providers[first].model_copy(
        update={"accepted_unchecked": True, "allowed_data": ["open"]}
    )
    cfg.ai.tiers["routine"].fallback = ["second/default"]
    picked = choices(cfg, "notes", "internal", tier="routine")
    assert "second" not in [c.provider for c in picked]


# ---- a pause covers every model of the account (Batch 1C review, follow-up 1) -------------------------------------


def _same_account_backup(env):  # noqa: F811
    _, cfg, store, clock = env
    account = account_of(cfg)
    main, other = _two_models(cfg, account)
    cfg.ai.providers[account].accepted_unchecked = True
    cfg.ai.tiers["routine"].fallback = [other]
    return account, main, other


def test_an_account_paused_for_every_model_in_its_chain_waits_until_its_reset_and_calls_nothing(env):  # noqa: F811
    """With two models of one account in the chain, the router counted one paused account against two choices: neither
    was called, and it ended on an assertion instead of saying when the account is back."""
    from datetime import timedelta

    from engine.ai.pauses import Pauses, pauses_path
    from engine.ai.router import AccountPaused, Router
    from tests.test_silent_stops import ANSWER, TASK, Scripted, adapters_by_account

    _, cfg, store, clock = env
    account, _, _ = _same_account_backup(env)
    until = clock() + timedelta(hours=2)
    Pauses(pauses_path(store), now=clock).pause(account, until)
    calls = Scripted(ANSWER)
    router = Router(cfg, store, env={}, now=clock, adapter_factory=adapters_by_account(cfg, {account: calls}))
    with pytest.raises(AccountPaused) as held:
        router.call(TASK, request_id="REQ-1")
    assert held.value.account == account and held.value.until == until and calls.calls == 0


def test_a_limit_met_on_the_first_model_pauses_the_whole_account_and_its_other_model_is_not_tried(env):  # noqa: F811
    from engine.ai.router import AccountPaused, Router
    from tests.test_silent_stops import ANSWER, TASK, Scripted, adapters_by_account, quota

    _, cfg, store, clock = env
    account, _, _ = _same_account_backup(env)
    calls = Scripted(quota(7200), ANSWER)
    router = Router(cfg, store, env={}, now=clock, adapter_factory=adapters_by_account(cfg, {account: calls}))
    with pytest.raises(AccountPaused):
        router.call(TASK, request_id="REQ-1")
    assert calls.calls == 1  # the account's second model wasn't called while the account is out


def test_a_paused_account_and_an_unreachable_one_together_are_the_network_not_a_failure(env):  # noqa: F811
    from datetime import timedelta

    from engine.ai.pauses import Pauses, pauses_path
    from engine.ai.router import NetworkOffline, Router
    from engine.ai.task import AiError
    from tests.test_silent_stops import TASK, Scripted, adapters_by_account

    _, cfg, store, clock = env
    account, main, other = _same_account_backup(env)
    cfg.ai.providers["second"] = cfg.ai.providers[account].model_copy(update={"accepted_unchecked": True})
    cfg.ai.tiers["routine"].fallback = [other, f"second/{main.partition('/')[2]}"]
    Pauses(pauses_path(store), now=clock).pause(account, clock() + timedelta(hours=2))
    unreachable = Scripted(AiError("offline", "no network"))
    router = Router(cfg, store, env={}, now=clock, adapter_factory=adapters_by_account(cfg, {"second": unreachable}))
    with pytest.raises(NetworkOffline):
        router.call(TASK, request_id="REQ-1")
