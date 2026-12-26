"""An account that refused its key or sign-in, whose key wasn't found, or that the service no longer lets run is held
once (S-1739, design 6.16): the work that needs it waits without calling it, Today shows one line for the account with
what to do, and everything waiting goes together once a check of the account passes or the accounts change. A request
for another account goes on. Built on the silent-stops tests' workspace, worker and scripted provider."""

from __future__ import annotations

import pytest

from engine.ai.adapters.stub import set_responder
from engine.ai.pauses import NO_RESET, Pauses, held_refused, pauses_path, refused_hold
from engine.ai.router import AccountPaused, Router
from engine.ai.smoke import SmokeResult, lift_pauses
from engine.ai.task import AiError
from engine.legacy_names import private_dir
from engine.today_queue import queue
from engine.worker import Events, Worker, release_account, release_paused
from tests.test_silent_stops import (  # noqa: F401  (the fixtures and helpers)
    ANSWER,
    TASK,
    Scripted,
    account_of,
    adapters_by_account,
    data,
    env,
    hand,
    quota,
    worker_of,
)

MANY = 40


def run_all(setup) -> None:
    """Let the worker take everything that is due, as its loop would."""
    worker = worker_of(setup)
    while worker.run_pending():
        pass


def answered_check(account: str) -> list[SmokeResult]:
    """A check of the account whose call went through."""
    ref = f"{account}/default"
    return [SmokeResult("routine", f"{ref} (call)", True, True, "answered", provider=account, ref=ref, answered=True)]


def paused_lines(setup, account: str) -> list:
    ws, cfg, store, clock = setup
    return [x for x in queue(ws, store, cfg, clock()) if x.kind == "paused" and x.account == account]


def test_forty_requests_after_a_refused_key_make_one_call_and_one_today_line(env):  # noqa: F811
    ws, cfg, store, clock = env
    account = account_of(cfg)
    refused = Scripted(AiError("auth", "HTTP 401: the key isn't valid"))
    set_responder(refused)
    requests = [hand(env, f"Note {n}: the printer ships the proofs on the fifth.") for n in range(MANY)]
    run_all(env)
    assert refused.calls == 1, "only the first request calls the account; the rest wait without calling it"
    for request in requests:
        waiting = data(env, request)
        assert waiting["state"] == "queued" and waiting["retries"] == 0, waiting
        assert waiting["cause"]["kind"] == "paused" and waiting["cause"]["account"] == account
        assert "refused its key" in waiting["waiting"]
    assert refused_hold(private_dir(store.path.parent), account) == {"kind": "auth"}
    [line] = paused_lines(env, account)
    assert line.count == MANY and line.hold_cause == "auth"
    assert "refused its key" in line.waiting and "Give it a new key" in line.waiting
    lines = [x for x in queue(ws, store, cfg, clock()) if x.request in requests]
    assert lines == [], "no request has a stopped line of its own"
    # Time alone never lets it go: nothing says when the key would work.
    clock.move(hours=6)
    run_all(env)
    assert refused.calls == 1


def test_a_passing_check_of_the_account_releases_every_request_waiting_on_it(env):  # noqa: F811
    ws, cfg, store, clock = env
    account = account_of(cfg)
    set_responder(Scripted(AiError("auth", "HTTP 401: the key isn't valid")))
    requests = [hand(env, f"Note {n}: the cover files are late.") for n in range(MANY)]
    run_all(env)
    answers = Scripted(ANSWER)
    set_responder(answers)
    freed = lift_pauses(ws, answered_check(account))
    assert freed == {account} and held_refused(private_dir(store.path.parent)) == {}
    assert Pauses(pauses_path(store), clock).active() == {}
    assert release_account(store, freed) == MANY
    run_all(env)
    assert answers.calls == MANY
    assert all(data(env, r)["state"] == "review" and data(env, r)["cause"] is None for r in requests)
    assert paused_lines(env, account) == []


def test_a_failed_check_leaves_the_hold_and_a_change_to_the_accounts_lets_the_work_try_again(env):  # noqa: F811
    ws, cfg, store, clock = env
    account = account_of(cfg)
    set_responder(Scripted(AiError("auth", "HTTP 401")))
    request = hand(env)
    run_all(env)
    ref = f"{account}/default"
    lift_pauses(ws, [SmokeResult("routine", f"{ref} (call)", True, False, "refused", provider=account, ref=ref)])
    assert refused_hold(private_dir(store.path.parent), account) is not None, "a check that failed leaves it held"
    # A new key is a change to the accounts: the hold lifts, and the work is tried once more.
    assert release_paused(store) == 1
    assert held_refused(private_dir(store.path.parent)) == {}
    set_responder(Scripted(ANSWER))
    run_all(env)
    assert data(env, request)["state"] == "review"


def test_a_request_for_another_account_is_not_held(env):  # noqa: F811
    _, cfg, store, clock = env
    first = account_of(cfg)
    cfg.ai.providers["second"] = cfg.ai.providers[first].model_copy(update={"accepted_unchecked": True})
    refused, other = Scripted(AiError("auth", "HTTP 401")), Scripted(ANSWER)

    def router() -> Router:
        factory = adapters_by_account(cfg, {first: refused, "second": other})
        return Router(cfg, store, env={}, now=clock, adapter_factory=factory)

    with pytest.raises(AccountPaused):
        router().call(TASK, request_id="REQ-1")
    result, choice, _ = router().call(TASK, request_id="REQ-2", use="second/default")
    assert choice.provider == "second" and result.text == ANSWER
    # With the second account standing in for the first, the work goes to it without calling the held one.
    cfg.ai.tiers["routine"].fallback = ["second/default"]
    _, choice, _ = router().call(TASK, request_id="REQ-3")
    assert choice.provider == "second" and refused.calls == 1 and other.calls == 2
    assert Pauses(pauses_path(store), clock).active() == {first: NO_RESET}


def test_a_signed_out_agent_is_held_with_its_own_sign_in_words(env):  # noqa: F811
    _, cfg, store, clock = env
    account = account_of(cfg)
    hint = "Open a terminal, run the program and sign in, then press Test again."
    signed_out = Scripted(AiError("auth", "not signed in", hint=hint))
    factory = adapters_by_account(cfg, {account: signed_out})
    with pytest.raises(AccountPaused) as held:
        Router(cfg, store, env={}, now=clock, adapter_factory=factory).call(TASK, request_id="REQ-1")
    assert refused_hold(private_dir(store.path.parent), account) == {"kind": "signed_out", "hint": hint}
    said = str(held.value)
    assert "isn't signed in" in said and "run the program and sign in, then press Test again" in said
    assert held.value.until == NO_RESET


def test_a_key_that_isnt_found_holds_the_account_without_a_call(env):  # noqa: F811
    _, cfg, store, clock = env
    account = account_of(cfg)
    cfg.ai.providers[account] = cfg.ai.providers[account].model_copy(update={"auth": "env:NO_SUCH_AI_KEY_FOR_TESTS"})
    never = Scripted(ANSWER)
    factory = adapters_by_account(cfg, {account: never})
    with pytest.raises(AccountPaused) as held:
        Router(cfg, store, env={}, now=clock, adapter_factory=factory).call(TASK, request_id="REQ-1")
    assert never.calls == 0 and "key wasn't found" in str(held.value)
    assert refused_hold(private_dir(store.path.parent), account) == {"kind": "no_key"}


def test_a_slow_account_stops_once_saying_it_was_slow_and_is_not_tried_again_by_itself(env):  # noqa: F811
    """S-1737: a timeout is not tried again on the same account with the same wait (each try of a paid account may be
    charged); the request comes to the person at once, saying the account was slow, never that the note was long."""
    ws, cfg, store, clock = env
    slow = Scripted(AiError("timeout", "nothing came from the service for 90 seconds"))
    set_responder(slow)
    request = hand(env)
    run_all(env)
    stopped = data(env, request)
    assert stopped["state"] == "needs_you" and stopped["retries"] == 0 and slow.calls == 1
    assert "too slow" in stopped["waiting"] and "nothing came from the service for 90 seconds" in stopped["waiting"]
    assert "shorter" not in stopped["waiting"] and "note" not in stopped["waiting"].lower()
    assert [x for x in queue(ws, store, cfg, clock()) if x.request == request], "the stop is a line on Today"
    clock.move(hours=1)
    run_all(env)
    assert slow.calls == 1


@pytest.mark.parametrize("held", [True, False])
def test_switching_back_to_a_held_account_never_calls_it_out_of_credit(env, monkeypatch, held):  # noqa: F811
    from engine.ai import switch_check
    from engine.ai.pauses import UNPROVEN, hold_unsafe

    ws, cfg, store, clock = env
    account = account_of(cfg)
    private = private_dir(store.path.parent)
    if held:
        hold_unsafe(private, account, UNPROVEN)
    else:
        Pauses(pauses_path(store), clock).pause(account, NO_RESET)
    entry = {"before": f"{account}/default", "after": "other/default", "failed": ["one"], "at": clock().isoformat()}
    monkeypatch.setattr(switch_check, "failed", lambda _: {"routine": entry})
    [line] = [x for x in queue(ws, store, cfg, clock()) if x.kind == "switch_failed"]
    assert ("until a check of it passes" in line.waiting) is held
    assert ("credit" in line.waiting or "allowance" in line.waiting) is not held


def test_an_account_its_lock_down_check_holds_is_named_so_on_every_screen_never_as_out_of_credit(env):  # noqa: F811
    from engine.ai.account_state import account_states
    from engine.ai.pauses import UNPROVEN, hold_unsafe, release_unsafe
    from engine.assistant_status import assistant_state

    ws, cfg, store, clock = env
    account = account_of(cfg)
    private = private_dir(store.path.parent)
    hold_unsafe(private, account, UNPROVEN)
    waiting = hand(env, "The printer ships the proofs on the fifth.")
    run_all(env)
    assert "can't be used safely yet" in data(env, waiting)["waiting"]

    def causes() -> list:
        [line] = paused_lines(env, account)
        [paused] = [p for p in assistant_state(store, cfg, clock()).paused if p.account == account]
        return [line.hold_cause, paused.hold_cause, account_states(ws, store, cfg, clock())[account].hold_cause]

    assert causes() == ["unsafe"] * 3
    # Once the check passes, only a real refusal is said, and nothing once that is over too.
    release_unsafe(private, account)
    assert account_states(ws, store, cfg, clock())[account].hold_cause is None


def two_paused(setup, first_reset: float | None, second_reset: float | None):
    """A request that found its account and the one behind it both at their limit: the worker, the request, and what
    each account says."""
    ws, cfg, store, clock = setup
    first = account_of(cfg)
    cfg.ai.providers["second"] = cfg.ai.providers[first].model_copy(update={"accepted_unchecked": True})
    cfg.ai.tiers["routine"].fallback = ["second/default"]
    says = {first: Scripted(quota(first_reset)), "second": Scripted(quota(second_reset))}
    factory = adapters_by_account(cfg, says)
    worker = Worker(
        ws,
        store,
        cfg,
        Events(),
        router_factory=lambda: Router(cfg, store, env={}, now=clock, adapter_factory=factory),
        now=clock,
    )
    request = hand(setup)
    while worker.run_pending():
        pass
    waiting = data(setup, request)
    assert waiting["cause"]["kind"] == "paused" and [s.calls for s in says.values()] == [1, 1]
    return worker, request, says


@pytest.mark.parametrize("topped_up", ["first", "second"])
@pytest.mark.parametrize("resets", [(None, 7200), (7200, None), (None, None)])
def test_a_passing_check_of_either_account_releases_work_that_found_both_paused(env, resets, topped_up):  # noqa: F811
    """An account out of credit has no reset to wait for. Topped up and checked, it takes its work at once, also when
    another account is paused too and is the one said to come back first."""
    ws, _, store, _ = env
    worker, request, says = two_paused(env, *resets)
    account = list(says)[topped_up == "second"]
    says[account].script = [ANSWER]
    freed = lift_pauses(ws, answered_check(account))
    assert freed == {account} and release_account(store, freed) == 1
    while worker.run_pending():
        pass
    assert data(env, request)["state"] == "review" and data(env, request)["cause"] is None


def test_a_passing_check_of_another_account_lets_nothing_go_that_did_not_wait_on_it(env):  # noqa: F811
    ws, _, store, _ = env
    _, request, _ = two_paused(env, None, None)
    freed = lift_pauses(ws, answered_check("third"))
    assert release_account(store, freed) == 0 and data(env, request)["cause"]["kind"] == "paused"
