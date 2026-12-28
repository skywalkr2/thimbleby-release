"""No silent stops (design 8.5, 8.6, 8.8): a usage limit pauses its account until the reset and the waiting work resumes
by itself; a run that gave no usable answer is tried again by itself, then goes to the person with why; a program that
finishes without an answer is its own outcome; and held or paused work is a line on Today. A fake adapter and a clock
the test moves stand in for the provider and for time: nothing sleeps and nothing reaches a network."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta

import pytest

from engine.ai.adapters.cli_agent import CliAgentAdapter
from engine.ai.adapters.stub import set_responder
from engine.ai.pauses import NO_RESET, Pauses, pauses_path, when_text
from engine.ai.router import AccountPaused, NetworkOffline, Router
from engine.ai.task import AiError, AiResult, AiTask
from engine.config.schema import AgentSettings, ProviderSettings
from engine.dispatcher import network_wait, retry
from engine.intake import hand_in
from engine.storage import Store, WriteContext
from engine.today import zone
from engine.today_queue import queue
from engine.worker import RESTART_NEEDED, Events, Worker, retry_on_load, waits_for_its_time
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, connection_answer

START = datetime(2026, 10, 13, 15, 0, tzinfo=UTC)
NOTE = "The printer says proof copies will ship on the fifth."
ANSWER = json.dumps({"summary": "Nothing to do.", "ops": []})
TASK = AiTask(kind="notes", instructions="Do it.", stable="Reference.", request="Input.", output_schema={})


class Clock:
    """A clock the test moves; nothing waits for real time."""

    def __init__(self, at: datetime = START):
        self.at = at

    def __call__(self) -> datetime:
        return self.at

    def move(self, **by: float) -> None:
        self.at += timedelta(**by)


class Scripted:
    """The provider: answers from a script, in order, and counts the calls. An item that is an AiError is raised."""

    def __init__(self, *script):
        self.script = list(script)
        self.calls = 0

    def __call__(self, task: AiTask) -> str:
        self.calls += 1
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, AiError):
            raise item
        return item


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path)
    clock = Clock()
    yield ws, cfg, store, clock
    store.close()
    set_responder(None)


def worker_of(env) -> Worker:
    """A worker as the app builds one, with the test's clock for both the worker and the routers it makes."""
    ws, cfg, store, clock = env
    return Worker(
        ws,
        store,
        cfg,
        Events(),
        router_factory=lambda: Router(cfg, store, env={}, now=clock, sleep=lambda s: None),
        now=clock,
    )


def hand(env, text: str = NOTE) -> str:
    ws, _, store, clock = env
    return hand_in(ws, store, note="", pasted=text, now=clock()).request


def data(env, request: str) -> dict:
    return env[2].read().get("request", request).data


def account_of(cfg) -> str:
    return cfg.ai.tiers["routine"].use.partition("/")[0]


def quota(seconds: float | None = 7200) -> AiError:
    return AiError("quota", "HTTP 402: the plan's usage limit is reached", retry_after=seconds)


# ---- a usage limit pauses the account until its reset ----------------------------------------


def adapters_by_account(cfg, answers: dict[str, object]):
    """An adapter factory that answers per account (told apart by their settings objects)."""
    by_settings = {id(cfg.ai.providers[name]): fn for name, fn in answers.items()}

    class Adapter:
        def __init__(self, settings):
            self.fn = by_settings[id(settings)]

        def run(self, task, model):
            from engine.ai.task import AiResult

            return AiResult(text=self.fn(task), model_served="served", seconds=0.0)

    return lambda name, settings, secret: Adapter(settings)


def test_a_usage_limit_with_a_reset_pauses_the_account_and_it_is_not_called_before_then(env):
    _, cfg, store, clock = env
    account = account_of(cfg)
    provider = Scripted(quota(7200), ANSWER)
    router = Router(cfg, store, env={}, now=clock, adapter_factory=adapters_by_account(cfg, {account: provider}))
    with pytest.raises(AccountPaused) as stopped:
        router.call(TASK, request_id="REQ-1")
    assert (stopped.value.account, stopped.value.until) == (account, START + timedelta(hours=2))
    assert provider.calls == 1
    clock.move(hours=1)
    with pytest.raises(AccountPaused):
        router.call(TASK, request_id="REQ-1")
    assert provider.calls == 1, "a paused account is not called again before its reset"
    clock.move(hours=1, seconds=1)
    result, _, _ = router.call(TASK, request_id="REQ-1")
    assert result.text == ANSWER and provider.calls == 2


def test_the_pause_is_kept_on_disk_so_a_new_process_still_honors_it(env):
    _, cfg, store, clock = env
    account = account_of(cfg)
    provider = Scripted(quota(3600), ANSWER)
    first = Router(cfg, store, env={}, now=clock, adapter_factory=adapters_by_account(cfg, {account: provider}))
    with pytest.raises(AccountPaused):
        first.call(TASK, request_id="REQ-1")
    assert pauses_path(store).is_file()
    # What a restart makes: new objects reading the same workspace.
    second = Router(cfg, store, env={}, now=clock, adapter_factory=adapters_by_account(cfg, {account: provider}))
    with pytest.raises(AccountPaused):
        second.call(TASK, request_id="REQ-1")
    assert provider.calls == 1
    assert Pauses(pauses_path(store), clock).active() == {account: START + timedelta(hours=1)}
    clock.move(hours=2)
    assert Pauses(pauses_path(store), clock).active() == {}


def test_a_fallback_that_names_the_account_already_in_use_is_tried_once(env):
    """A chain that lists the account in use again is not a second account, so a failure is not tried twice."""
    _, cfg, store, clock = env
    account = account_of(cfg)
    cfg.ai.tiers["routine"].fallback = [cfg.ai.tiers["routine"].use]
    provider = Scripted(AiError("provider_down", "down"), ANSWER)
    router = Router(cfg, store, env={}, now=clock, adapter_factory=adapters_by_account(cfg, {account: provider}))
    with pytest.raises(AiError) as stopped:
        router.call(TASK, request_id="REQ-1")
    assert stopped.value.kind == "provider_down" and provider.calls == 1


def test_a_fallback_account_takes_the_work_while_the_first_is_paused(env):
    _, cfg, store, clock = env
    first = account_of(cfg)
    cfg.ai.providers["second"] = cfg.ai.providers[first].model_copy(update={"accepted_unchecked": True})
    cfg.ai.tiers["routine"].fallback = ["second/default"]
    limited, other = Scripted(quota(7200)), Scripted(ANSWER)
    router = Router(
        cfg,
        store,
        env={},
        now=clock,
        adapter_factory=adapters_by_account(cfg, {first: limited, "second": other}),
    )
    for _ in range(2):
        result, choice, _ = router.call(TASK, request_id="REQ-1")
        assert choice.provider == "second" and result.text == ANSWER
    assert limited.calls == 1, "the paused account was tried once and then left alone"


def test_a_limit_with_no_reset_time_pauses_the_account_until_the_person_acts(env):
    """An account out of credit is never retried: it waits, with no end, until a check is answered or the accounts
    change (then the waiting work goes on by itself)."""
    _, cfg, store, clock = env
    router = Router(
        cfg,
        store,
        env={},
        now=clock,
        adapter_factory=adapters_by_account(cfg, {account_of(cfg): Scripted(quota(None))}),
    )
    with pytest.raises(AccountPaused) as stopped:
        router.call(TASK, request_id="REQ-1")
    assert stopped.value.until == NO_RESET
    assert Pauses(pauses_path(store), clock).active() == {account_of(cfg): NO_RESET}


def test_a_request_to_slow_down_that_keeps_coming_pauses_for_the_configured_time(env):
    _, cfg, store, clock = env
    cfg.ai.rate_limits.pause_seconds = 900
    busy = Scripted(AiError("rate_limited", "HTTP 429", retry_after=None))
    router = Router(
        cfg,
        store,
        env={},
        now=clock,
        sleep=lambda s: None,
        adapter_factory=adapters_by_account(cfg, {account_of(cfg): busy}),
    )
    with pytest.raises(AccountPaused) as stopped:
        router.call(TASK, request_id="REQ-1")
    assert stopped.value.until == START + timedelta(seconds=900)
    assert busy.calls == cfg.ai.rate_limits.tries


def test_a_waiting_request_says_whose_limit_and_when_in_the_persons_time_and_no_model_name(env):
    ws, cfg, store, clock = env
    provider = Scripted(quota(7200))
    set_responder(provider)
    request = hand(env)
    worker = worker_of(env)
    worker.run_pending()
    waiting = data(env, request)
    local = (START + timedelta(hours=2)).astimezone(zone(cfg))
    expected = f"Waiting for {account_of(cfg)}'s limit to reset at {when_text(cfg, START + timedelta(hours=2), START)}"
    assert waiting["state"] == "queued" and waiting["waiting"] == expected
    assert local.strftime("%I").lstrip("0") in waiting["waiting"]
    assert not any(model in waiting["waiting"] for model in cfg.ai.providers[account_of(cfg)].models.values())
    assert waiting["cause"]["kind"] == "paused" and waiting["cause"]["account"] == account_of(cfg)


def test_waiting_requests_resume_by_themselves_at_the_reset_without_anyone_pressing_anything(env):
    _, cfg, store, clock = env
    provider = Scripted(quota(7200), ANSWER)
    set_responder(provider)
    first, second = hand(env), hand(env, NOTE + " Also the covers.")
    worker = worker_of(env)
    worker.run_pending()
    assert provider.calls == 1, "only the first request reached the provider"
    assert [data(env, r)["state"] for r in (first, second)] == ["queued", "queued"]
    clock.move(hours=1)
    assert worker.run_pending() == 0 and provider.calls == 1, "nothing runs while the limit has not reset"
    # A restart in between: a new worker on the same workspace, still waiting.
    worker = worker_of(env)
    assert worker.run_pending() == 0 and provider.calls == 1
    clock.move(hours=1, seconds=1)
    assert worker.run_pending() == 2
    assert [data(env, r)["state"] for r in (first, second)] == ["review", "review"]
    assert all(data(env, r)["cause"] is None for r in (first, second))


def _worker_for(env, cfg, answers):
    """A worker whose router tells the named accounts apart, on the test's clock."""
    ws, _, store, clock = env
    factory = adapters_by_account(cfg, answers)
    return Worker(
        ws,
        store,
        cfg,
        Events(),
        router_factory=lambda: Router(cfg, store, env={}, now=clock, sleep=lambda _s: None, adapter_factory=factory),
        now=clock,
    )


def test_a_backup_added_after_credit_runs_out_takes_the_waiting_work(env):
    """The account in use runs out of credit and the work parks. A backup that can see the material, added after
    that, takes the same request with no restart and no manual retry."""
    from engine.worker import release_paused

    _ws, cfg, store, _clock = env
    first = account_of(cfg)
    cfg.ai.providers["second"] = cfg.ai.providers[first].model_copy(
        update={"accepted_unchecked": True, "allowed_data": ["open", "internal", "restricted"]}
    )
    primary, backup = Scripted(quota(None)), Scripted(ANSWER)
    worker = _worker_for(env, cfg, {first: primary, "second": backup})
    request = hand(env)
    worker.run_pending()
    parked = data(env, request)
    assert parked["state"] == "queued" and parked["cause"]["kind"] == "paused"
    assert backup.calls == 0
    cfg.ai.tiers["routine"].fallback = ["second/default"]
    assert release_paused(store) == 1
    assert worker.run_pending() >= 1
    assert backup.calls == 1 and primary.calls >= 2
    assert data(env, request)["state"] == "review"


def test_a_backup_saved_after_credit_runs_out_is_taken_in_and_does_the_waiting_work(env):
    """The account in use runs out of credit first. A backup that can see the work and do what it asks, saved after
    that, is read from the file and the waiting request runs on it. Nothing here widens what an account may see."""
    from engine.config.yaml_edit import set_key

    ws, cfg, store, clock = env
    first = account_of(cfg)
    primary, backup = Scripted(quota(None)), Scripted(ANSWER)
    answers = {first: primary, "second": backup}

    class Adapter:
        def __init__(self, settings):
            self.settings = settings

        def run(self, task, _model):
            account = next(name for name, provider in cfg.ai.providers.items() if provider is self.settings)
            return AiResult(text=answers[account](task), model_served="served", seconds=0.0)

    worker = Worker(
        ws,
        store,
        cfg,
        Events(),
        router_factory=lambda: Router(
            cfg,
            store,
            env={},
            now=clock,
            sleep=lambda _s: None,
            adapter_factory=lambda _name, settings, _secret: Adapter(settings),
        ),
        now=clock,
    )
    request = hand(env)
    worker.run_pending()
    parked = data(env, request)
    assert parked["state"] == "queued" and parked["cause"]["kind"] == "paused"
    assert backup.calls == 0
    key = cfg.ai.tiers["routine"].use.partition("/")[2]
    path = ws.config_dir / "ai.yaml"
    text = set_key(
        path.read_text(encoding="utf-8"),
        ["providers", "second"],
        {
            "adapter": "stub",
            "models": {"default": "scripted"},
            "allowed_data": ["open", "internal", "restricted"],
            "accepted_unchecked": True,
            "image_models": [key],
            "transcribe_models": [key],
        },
    )
    path.write_text(set_key(text, ["tiers", "routine", "fallback"], [f"second/{key}"]), encoding="utf-8")
    assert worker.apply_live() is True
    from engine.ai.backup_cover import backup_limits

    assert backup_limits(cfg, "second") == []
    assert worker.run_pending() >= 1
    assert backup.calls == 1 and primary.calls >= 2
    assert data(env, request)["state"] == "review"


def test_an_open_only_backup_is_not_used_for_work_it_cannot_see(env):
    """A backup allowed only open material is not called for internal work. The wait says so, and where to allow it,
    with no date."""
    from engine.worker import release_paused

    ws, cfg, store, clock = env
    first = account_of(cfg)
    cfg.ai.providers["second"] = cfg.ai.providers[first].model_copy(
        update={"accepted_unchecked": True, "allowed_data": ["open"]}
    )
    primary, backup = Scripted(quota(None)), Scripted(ANSWER)
    worker = _worker_for(env, cfg, {first: primary, "second": backup})
    request = hand(env)
    worker.run_pending()
    calls_before = primary.calls
    cfg.ai.tiers["routine"].fallback = ["second/default"]
    release_paused(store)
    worker.run_pending()
    waiting = data(env, request)
    assert backup.calls == 0 and primary.calls > calls_before
    assert waiting["state"] == "queued" and waiting["cause"]["kind"] == "paused"
    assert "isn't allowed to see this work" in waiting["waiting"]
    assert "Settings" in waiting["waiting"] and "work mail and notes" in waiting["waiting"]
    assert "9999" not in waiting["waiting"]
    [line] = [item for item in queue(ws, store, cfg, clock()) if item.kind == "paused"]
    assert "isn't allowed to see this work" in line.waiting
    assert "work mail and notes" in line.waiting and "9999" not in (line.waiting or "")


def test_changing_the_accounts_lets_waiting_requests_try_the_new_setup_at_once(env):
    from engine.worker import release_paused

    _, cfg, store, clock = env
    set_responder(Scripted(quota(7200), ANSWER))
    request = hand(env)
    worker_of(env).run_pending()
    assert data(env, request)["cause"]["kind"] == "paused"
    assert release_paused(store) == 1
    assert data(env, request)["cause"] is None and Pauses(pauses_path(store), clock).active() == {}


# ---- an empty or failed run is tried again by itself, then goes to the person ----------------------------------------


def test_an_empty_answer_is_retried_with_a_growing_wait_then_goes_to_the_person_with_why(env):
    _, cfg, store, clock = env
    assert cfg.dispatch.retries == 2 and cfg.dispatch.retry_wait_seconds == 30
    provider = Scripted("")
    set_responder(provider)
    request = hand(env)
    worker = worker_of(env)
    worker.run_pending()
    after_first = provider.calls
    waiting = data(env, request)
    assert waiting["state"] == "queued" and waiting["retries"] == 1 and waiting["cause"]["kind"] == "retry"
    assert "Trying again at" in waiting["waiting"] and "try 2 of 3" in waiting["waiting"]
    assert waits_for_its_time(waiting, clock())
    # Not before its time.
    assert worker.run_pending() == 0 and provider.calls == after_first
    clock.move(seconds=30)
    worker.run_pending()
    assert data(env, request)["retries"] == 2 and provider.calls > after_first
    second_wait = datetime.fromisoformat(data(env, request)["cause"]["until"]) - clock()
    assert second_wait == timedelta(seconds=60)
    clock.move(seconds=60)
    worker.run_pending()
    stopped = data(env, request)
    assert stopped["state"] == "needs_you" and stopped["cause"] is None
    assert stopped["waiting"].startswith("Tried 3 times without a usable answer.")
    assert not any(word in stopped["waiting"] for word in ("JSON", "op reference", "Value error", "None"))
    # The person's Try again starts the count afresh.
    retry(store, request)
    assert data(env, request)["state"] == "queued" and data(env, request)["retries"] == 0


@pytest.mark.parametrize("kind", ["provider_down", "other", "invalid_output", "no_output"])
def test_a_failed_call_that_another_try_may_clear_is_retried(env, kind):
    set_responder(Scripted(AiError(kind, "it went wrong")))
    request = hand(env)
    worker_of(env).run_pending()
    waiting = data(env, request)
    assert waiting["state"] == "queued" and waiting["retries"] == 1 and waiting["cause"]["kind"] == "retry"


@pytest.mark.parametrize("kind", ["refused"])
def test_a_failure_another_try_cannot_clear_goes_to_the_person_at_once(env, kind):
    set_responder(Scripted(AiError(kind, "it went wrong")))
    request = hand(env)
    worker_of(env).run_pending()
    assert data(env, request)["state"] == "needs_you" and data(env, request)["retries"] == 0


def test_work_on_an_account_out_of_credit_waits_with_a_today_line_and_goes_on_when_the_accounts_change(env):
    """The person's path: out of credit, eight items each tried three times and stopped; adding a working account
    then meant resubmitting them one by one. Now they wait, and a change to the accounts lets them all go."""
    from engine.worker import release_paused

    _, cfg, store, clock = env
    set_responder(Scripted(AiError("quota", "no credit")))
    request = hand(env)
    worker_of(env).run_pending()
    waiting = data(env, request)
    assert waiting["state"] == "queued" and waiting["retries"] == 0 and waiting["cause"]["kind"] == "paused"
    # The stand-in account is flat-rate (`pricing.FLAT_ADAPTERS`), so its used-up limit is its plan's allowance.
    assert "plan's allowance is used up" in waiting["waiting"]
    assert "Pending work is saved" in waiting["waiting"]
    assert "Pending work is saved" in waiting["waiting"] and "checked again" in waiting["waiting"]
    assert "after the allowance renews" in waiting["waiting"]
    assert release_paused(store) == 1
    assert data(env, request)["cause"] is None


def test_a_used_up_account_with_no_reset_says_credit_for_pay_per_use_and_plan_allowance_for_a_subscription(env):
    """The owner's Batch 1A decision on S-0879: a pay-per-use account with nothing left is out of credit, a
    subscription's is its plan's allowance, and neither invents a reset or promises recovery beyond a new check."""
    from engine.ai.pauses import NO_RESET, waiting_text

    _, cfg, _, clock = env
    name = next(iter(cfg.ai.providers))
    cfg.ai.providers[name].flat_rate = False
    metered = waiting_text(cfg, name, NO_RESET, clock())
    assert f"{name}: it is out of credit" in metered and "Pending work is saved" in metered
    assert "checked again" in metered and "plan" not in metered
    cfg.ai.providers[name].flat_rate = True
    plan = waiting_text(cfg, name, NO_RESET, clock())
    assert "plan's allowance is used up" in plan and "no time it renews" in plan
    assert "out of credit" not in plan and "checked again" in plan
    for text in (metered, plan):
        assert "9999" not in text and "Dec" not in text


def test_no_retries_configured_means_the_first_failure_goes_to_the_person(env):
    _, cfg, store, clock = env
    cfg.dispatch.retries = 0
    set_responder(Scripted(""))
    request = hand(env)
    worker_of(env).run_pending()
    stopped = data(env, request)
    assert stopped["state"] == "needs_you" and not stopped["waiting"].startswith("Tried")


# ---- a lost network waits for the network, and uses up no tries ----------------------------------------


def offline() -> AiError:
    return AiError("offline", "name resolution failed")


def test_a_lost_network_waits_without_counting_a_try_and_runs_when_the_network_is_back(env):
    _, cfg, _, clock = env
    provider = Scripted(offline(), offline(), offline(), offline(), ANSWER)
    set_responder(provider)
    request = hand(env)
    worker = worker_of(env)
    worker.run_pending()
    began = clock()
    waiting = data(env, request)
    assert waiting["state"] == "queued" and waiting["retries"] == 0 and waiting["cause"]["kind"] == "offline"
    assert datetime.fromisoformat(waiting["cause"]["since"]) == began
    wait = timedelta(seconds=cfg.dispatch.offline_check_seconds)
    assert datetime.fromisoformat(waiting["cause"]["until"]) == began + wait
    assert (
        waiting["waiting"].startswith("Waiting for an internet connection since ")
        and "Checking again by itself, at most 5 minutes apart." in waiting["waiting"]
    )
    # It is looked at again only after its wait, never in a loop, and more times than a failing service gets tries.
    assert worker.run_pending() == 0 and provider.calls == 1
    for look in range(1, cfg.dispatch.retries + 2):
        clock.move(seconds=network_wait(cfg, look).total_seconds() - 1)
        assert worker.run_pending() == 0  # each look waits longer than the one before
        clock.move(seconds=1)
        assert worker.run_pending() == 1
        again = data(env, request)
        assert again["state"] == "queued" and again["retries"] == 0
        assert datetime.fromisoformat(again["cause"]["since"]) == began
    clock.move(seconds=network_wait(cfg, cfg.dispatch.retries + 2).total_seconds())
    assert worker.run_pending() == 1
    done = data(env, request)
    assert done["state"] == "review" and done["retries"] == 0 and done["cause"] is None
    assert provider.calls == 5


def test_a_wait_for_the_network_records_its_first_miss_only_not_one_run_per_look(env):
    _, cfg, store, clock = env
    set_responder(Scripted(offline(), offline(), offline(), offline(), ANSWER))
    request = hand(env)
    worker = worker_of(env)

    def runs(kind):
        return [r for r in store.read().list("run") if r.data.get("error_kind") == kind]

    worker.run_pending()
    for look in (1, 2):
        clock.move(seconds=network_wait(cfg, look).total_seconds())
        assert worker.run_pending() == 1
    assert data(env, request)["state"] == "queued" and len(runs("offline")) == 1
    for look in (3, 4):
        clock.move(seconds=network_wait(cfg, look).total_seconds())
        worker.run_pending()
    assert data(env, request)["state"] == "review" and len(runs("offline")) == 1
    assert [r.data["outcome"] for r in store.read().list("run")].count("ok") == 1


def test_a_lost_network_never_reaches_the_person_however_long_it_lasts(env):
    _, cfg, _, clock = env
    set_responder(Scripted(offline()))
    request = hand(env)
    worker = worker_of(env)
    for _ in range(cfg.dispatch.retries + 4):
        worker.run_pending()
        clock.move(seconds=cfg.dispatch.offline_check_seconds)
    stopped = data(env, request)
    assert stopped["state"] == "queued" and stopped["retries"] == 0 and stopped["cause"]["kind"] == "offline"


def test_a_service_that_is_down_still_counts_its_tries(env):
    _, cfg, _, clock = env
    set_responder(Scripted(AiError("provider_down", "HTTP 503: overloaded")))
    request = hand(env)
    worker = worker_of(env)
    for _ in range(cfg.dispatch.retries + 1):
        worker.run_pending()
        clock.move(minutes=10)
    stopped = data(env, request)
    assert stopped["state"] == "needs_you" and stopped["waiting"].startswith(f"Tried {cfg.dispatch.retries + 1} times")


def test_a_lost_network_is_one_today_line_after_the_configured_minutes_and_goes_when_it_is_back(env):
    ws, cfg, store, clock = env
    set_responder(Scripted(offline()))
    first = hand(env)
    second = hand(env, NOTE + " Also the covers.")
    worker = worker_of(env)
    worker.run_pending()
    assert all(line.kind != "offline" for line in queue(ws, store, cfg, clock()))
    clock.move(minutes=cfg.dispatch.offline_line_after_minutes - 1)
    worker.run_pending()
    assert all(line.kind != "offline" for line in queue(ws, store, cfg, clock()))
    clock.move(minutes=1)
    worker.run_pending()
    [line] = [x for x in queue(ws, store, cfg, clock()) if x.kind == "offline"]
    assert line.group == "risk" and line.count == 2 and line.waiting == "Waiting for an internet connection"
    assert line.waiting_since == START.isoformat()
    set_responder(Scripted(ANSWER))
    clock.move(seconds=cfg.dispatch.offline_check_seconds)
    worker.run_pending()
    assert data(env, first)["state"] == "review" and data(env, second)["state"] == "review"
    assert all(line.kind != "offline" for line in queue(ws, store, cfg, clock()))


def test_another_account_in_the_chain_takes_the_work_when_one_has_no_connection(env):
    ws, cfg, store, clock = env
    cfg.ai.providers["second"] = cfg.ai.providers[account_of(cfg)].model_copy(update={"accepted_unchecked": True})
    cfg.ai.tiers["routine"].fallback = ["second/default"]
    cfg.ai.tiers["deep"].fallback = ["second/default"]
    request = hand(env)

    def cut_off(task):
        raise offline()

    factory = adapters_by_account(cfg, {account_of(cfg): cut_off, "second": lambda task: ANSWER})
    worker = Worker(
        ws,
        store,
        cfg,
        Events(),
        router_factory=lambda: Router(cfg, store, env={}, adapter_factory=factory, now=clock, sleep=lambda s: None),
        now=clock,
    )
    worker.run_pending()
    assert data(env, request)["state"] == "review" and data(env, request)["cause"] is None


BAD = json.dumps({"ops": [{"op": "fact", "text": "Proof ships soon", "evidence": {"quote": "words nobody wrote"}}]})
BANNER = "Welcome to the agent v1.4. Please sign in with your account to continue."


def runs_of(env) -> list[dict]:
    return [r.data for r in env[2].read().list("run")]


def test_a_network_lost_in_a_fix_round_waits_for_it_and_the_outage_uses_nothing_up(env):
    _, cfg, store, clock = env
    assert cfg.dispatch.fix_rounds == 1
    # The first answer needs a fix round; the network goes while that round is asked; then it is back.
    provider = Scripted(BAD, offline(), BAD, ANSWER)
    set_responder(provider)
    request = hand(env)
    worker = worker_of(env)
    worker.run_pending()
    waiting = data(env, request)
    assert waiting["state"] == "queued" and waiting["cause"]["kind"] == "offline" and waiting["retries"] == 0
    assert waiting["attempts"] == 0, "a look that found no network is no attempt"
    assert not store.read().list("changeset"), "the unfinished answer is not filed, held or shown as a failure"
    clock.move(seconds=cfg.dispatch.offline_check_seconds)
    worker.run_pending()
    done = data(env, request)
    # The fix round the outage interrupted is still there: the first answer of the new look is fixed by it.
    assert done["state"] == "review" and done["cause"] is None and done["retries"] == 0
    assert done["attempts"] == 1
    assert provider.calls == 4


def test_a_network_lost_on_the_stronger_tier_waits_instead_of_ending_on_the_first_answer(env):
    _, cfg, store, clock = env
    # Both routine answers fail their checks, so the stronger tier is asked; there the network is gone.
    provider = Scripted(BAD, BAD, offline(), ANSWER)
    set_responder(provider)
    request = hand(env)
    worker = worker_of(env)
    worker.run_pending()
    waiting = data(env, request)
    assert waiting["state"] == "queued" and waiting["cause"]["kind"] == "offline" and waiting["attempts"] == 0
    assert not store.read().list("changeset"), "the first answer is not the end of a request that was still working"
    assert {r["tier"] for r in runs_of(env)} == {"routine", "deep"}
    clock.move(seconds=cfg.dispatch.offline_check_seconds)
    worker.run_pending()
    assert data(env, request)["state"] == "review"


def no_work() -> AiError:
    return AiError("no_work", BANNER)


def test_a_run_that_did_no_work_is_no_attempt_no_retry_no_fix_round_and_never_quotes_its_banner(env):
    from engine.assistant_status import assistant_state
    from engine.usage import spend

    _, cfg, store, clock = env
    provider = Scripted(no_work(), no_work(), ANSWER)
    set_responder(provider)
    request = hand(env)
    worker = worker_of(env)
    worker.run_pending()
    waiting = data(env, request)
    assert provider.calls == 1, "nothing was sent back for another round"
    assert waiting["state"] == "queued" and waiting["retries"] == 0 and waiting["attempts"] == 0
    assert waiting["cause"]["kind"] == "retry" and waiting["cause"]["idle"] == 1
    assert "did no work" in waiting["waiting"] and "Trying again at" in waiting["waiting"]
    assert "Welcome" not in waiting["waiting"] and "sign in" not in waiting["waiting"]
    [record] = runs_of(env)
    assert record["no_work"] is True and record["outcome"] == "error" and not record["cost_usd"]
    # It waits for its time, which doubles for each run in a row, and never runs in a loop.
    assert worker.run_pending() == 0 and provider.calls == 1
    clock.move(seconds=cfg.dispatch.retry_wait_seconds)
    worker.run_pending()
    second = data(env, request)
    assert second["cause"]["idle"] == 2 and second["retries"] == 0 and second["attempts"] == 0
    assert datetime.fromisoformat(second["cause"]["until"]) - clock() == timedelta(
        seconds=cfg.dispatch.retry_wait_seconds * 2
    )
    clock.move(seconds=cfg.dispatch.retry_wait_seconds * 2)
    worker.run_pending()
    done = data(env, request)
    assert done["state"] == "review" and done["retries"] == 0 and done["attempts"] == 1
    # The two runs that did nothing count for nothing: no spend, and no failure against the account.
    assert spend(store, cfg, clock()).today_usd == 0 and all(r["cost_usd"] in (None, 0) for r in runs_of(env))
    state = assistant_state(store, cfg, clock())
    assert [(r.count, r.failed) for r in state.runs_today] == [(1, 0)] and not state.last_run_failed


def test_runs_that_keep_doing_no_work_come_to_the_person_in_plain_words_after_the_configured_number(env):
    _, cfg, store, clock = env
    set_responder(Scripted(no_work()))
    request = hand(env)
    worker = worker_of(env)
    for _ in range(cfg.dispatch.no_work_tries + 1):
        worker.run_pending()
        clock.move(minutes=30)
    stopped = data(env, request)
    assert stopped["state"] == "needs_you" and stopped["cause"] is None
    assert stopped["waiting"].startswith(f"The AI program started {cfg.dispatch.no_work_tries} times and did no work")
    assert "Welcome" not in stopped["waiting"] and "Couldn't finish" not in stopped["waiting"]
    assert stopped["retries"] == 0 and stopped["attempts"] == 0
    assert len(runs_of(env)) == cfg.dispatch.no_work_tries + 1 and all(r["no_work"] for r in runs_of(env))
    # The person's Try again starts the count afresh.
    retry(store, request)
    assert data(env, request)["state"] == "queued" and data(env, request)["cause"] is None


@pytest.mark.parametrize("restarts", ["one", "in each wait"])
def test_a_restart_keeps_the_count_of_runs_that_did_no_work(env, restarts):
    """S-2879: a restart brings the next try forward, and the person is still told after the usual number."""
    _, cfg, store, clock = env
    provider = Scripted(no_work())
    set_responder(provider)
    request = hand(env)
    worker_of(env).run_pending()
    for done in range(1, cfg.dispatch.no_work_tries + 1):
        waiting = data(env, request)
        assert waiting["state"] == "queued" and waiting["cause"]["idle"] == done
        if restarts == "in each wait" or done == 1:
            assert retry_on_load(store, clock()) == [request]
            assert not waits_for_its_time(data(env, request), clock()), "the try comes forward"
        else:
            clock.move(hours=1)
        worker_of(env).run_pending()
        assert provider.calls == done + 1
    stopped = data(env, request)
    assert stopped["state"] == "needs_you"
    assert stopped["waiting"].startswith(f"The AI program started {cfg.dispatch.no_work_tries} times and did no work")
    retry(store, request)
    worker_of(env).run_pending()
    assert data(env, request)["cause"]["idle"] == 1, "the person's own Try again starts the count afresh"


def test_a_call_the_computer_sleeping_cut_off_did_no_work_and_a_slow_one_did_not(env):
    _, cfg, store, clock = env
    account = account_of(cfg)

    def cut_off_by_sleep(task):
        clock.move(hours=8)  # the lid closed in the middle of the call
        raise AiError("timeout", "the call didn't finish in time")

    def slow(task):
        clock.move(seconds=cfg.dispatch.sleep_gap_seconds - 1)  # slow, but awake all the way
        raise AiError("timeout", "the call didn't finish in time")

    for provider, kind in ((cut_off_by_sleep, "no_work"), (slow, "timeout")):
        router = Router(cfg, store, env={}, now=clock, adapter_factory=adapters_by_account(cfg, {account: provider}))
        with pytest.raises(AiError) as err:
            router.call(TASK, request_id="REQ-1")
        assert err.value.kind == kind
    assert [(r["error_kind"], r["no_work"]) for r in runs_of(env)] == [("no_work", True), ("timeout", False)]


# ---- a lost network is never held against an account ----------------------------------------


def as_a_real_account(cfg) -> str:
    """Make the account the tests use a non-stand-in one, so the assistant's state is read from its tests and runs."""
    name = account_of(cfg)
    cfg.ai.providers[name] = cfg.ai.providers[name].model_copy(update={"adapter": "cli-agent"})
    return name


def test_a_lost_network_pauses_no_account_however_often_it_is_found_and_whichever_account_is_cut_off(env):
    _, cfg, store, clock = env
    first = account_of(cfg)
    cfg.ai.providers["second"] = cfg.ai.providers[first].model_copy(update={"accepted_unchecked": True})
    cfg.ai.tiers["routine"].fallback = ["second/default"]
    cut_off, limited = Scripted(offline()), Scripted(quota(7200))

    def pauses() -> dict:
        return Pauses(pauses_path(store), clock).active()

    router = Router(
        cfg, store, env={}, now=clock, adapter_factory=adapters_by_account(cfg, {first: cut_off, "second": cut_off})
    )
    for _ in range(3):
        with pytest.raises(NetworkOffline):
            router.call(TASK, request_id="REQ-1")
    assert cut_off.calls == 6 and pauses() == {}, "every account was tried each time and none was left alone"
    # One account at its limit and the other cut off: only the limit pauses, and the wait is still for the network.
    router = Router(
        cfg, store, env={}, now=clock, adapter_factory=adapters_by_account(cfg, {first: limited, "second": cut_off})
    )
    with pytest.raises(NetworkOffline):
        router.call(TASK, request_id="REQ-1")
    assert pauses() == {first: START + timedelta(hours=2)}


def test_a_lost_network_never_makes_the_assistant_failing_or_hides_a_real_failure(env):
    from engine.ai.smoke import ai_state

    ws, cfg, store, clock = env
    account = as_a_real_account(cfg)

    def call_with(provider, request_id):
        factory = adapters_by_account(cfg, {account: provider})
        clock.move(seconds=1)
        with pytest.raises((AiError, AccountPaused)):  # a refused key holds the account: the work waits on it
            Router(cfg, store, env={}, now=clock, adapter_factory=factory).call(TASK, request_id=request_id)

    for n in range(3):
        call_with(Scripted(offline()), f"REQ-{n}")
    assert [r.data["error_kind"] for r in store.read().list("run")] == ["offline"] * 3
    assert ai_state(ws, cfg, store)[0] == "untested", "runs that found no network make no failure"
    # A key the account refused still shows after later runs found no network. The refusal holds the account until
    # its key is given again, so that is done before the run that finds no network.
    from engine.ai.pauses import release_refused
    from engine.legacy_names import private_dir

    call_with(Scripted(AiError("auth", "HTTP 401")), "REQ-4")
    assert release_refused(private_dir(store.path.parent), account)
    call_with(Scripted(offline()), "REQ-5")
    assert ai_state(ws, cfg, store)[0] == "failing"


def test_a_connection_test_that_finds_no_network_is_not_kept_and_leaves_the_last_result_standing(env):
    from engine.ai.smoke import ai_state, last_test, record, smoke_test

    ws, cfg, store, clock = env
    as_a_real_account(cfg)

    def answering(name, settings, secret):
        return type(
            "A",
            (),
            {"run": lambda self, task, model: AiResult(text=connection_answer(task), model_served="m", seconds=0)},
        )()

    def cut_off(name, settings, secret):
        def run(self, task, model):
            raise offline()

        return type("A", (), {"run": run})()

    record(ws, smoke_test(cfg, {}, answering), cfg)
    assert ai_state(ws, cfg, store)[0] == "ok"
    passed_at = last_test(ws)["at"]
    results = smoke_test(cfg, {}, cut_off)
    assert results and all(r.offline and not r.ok for r in results if not r.answered)
    record(ws, results, cfg)
    assert last_test(ws)["at"] == passed_at and ai_state(ws, cfg, store)[0] == "ok"
    # Never tested and no network: not failing either, only untested.
    last = ws.private_dir / "ai-test.json"
    last.unlink()
    record(ws, results, cfg)
    assert not last.exists() and ai_state(ws, cfg, store)[0] == "untested"


def test_a_backup_that_passes_every_check_counts_as_set_up_while_the_main_account_is_out(env):
    import json as _json

    from engine.ai.smoke import SmokeResult, ai_fingerprint, ai_state, record

    ws, cfg, store, clock = env
    as_a_real_account(cfg)
    tiers = list(dict.fromkeys(cfg.ai.tiers))

    def results(backup_ok: bool) -> list[SmokeResult]:
        out = []
        for tier in tiers:
            out.append(SmokeResult(tier, "main", True, False, "usage limit reached", ref="main/m"))
            out.append(SmokeResult(tier, "backup", False, backup_ok, "ok" if backup_ok else "no", ref="backup/m"))
        return out

    record(ws, results(backup_ok=True), cfg)
    assert ai_state(ws, cfg, store)[0] == "ok"
    record(ws, results(backup_ok=False), cfg)
    assert ai_state(ws, cfg, store)[0] == "failing"
    # A test kept before backups counted reads the same way: what decides is the results, not the old flag.
    kept = {"fingerprint": ai_fingerprint(ws, cfg), "passed": False, "at": "2026-10-09T13:00:00+00:00"}
    kept["results"] = [vars(r) for r in results(backup_ok=True)]
    (ws.private_dir / "ai-test.json").write_text(_json.dumps(kept), encoding="utf-8")
    assert ai_state(ws, cfg, store)[0] == "ok"


# ---- an answer lifts a pause ----------------------------------------


def test_a_successful_run_clears_a_pause_on_its_account_even_one_set_while_it_was_running(env):
    _, cfg, store, clock = env
    account = account_of(cfg)
    pauses = Pauses(pauses_path(store), clock)

    def answer_after_another_run_paused_it(task):
        pauses.pause(account, START + timedelta(hours=5))
        return ANSWER

    router = Router(
        cfg,
        store,
        env={},
        now=clock,
        adapter_factory=adapters_by_account(cfg, {account: answer_after_another_run_paused_it}),
    )
    result, _, _ = router.call(TASK, request_id="REQ-1")
    assert result.text == ANSWER and pauses.active() == {}


def test_a_connection_test_that_is_answered_lifts_the_pause_on_its_account_and_a_failed_one_does_not(env):
    from engine.ai.smoke import lift_pauses, smoke_test

    ws, cfg, store, clock = env
    account = account_of(cfg)
    pauses = Pauses(pauses_path(store), clock)

    def answering(name, settings, secret):
        return type(
            "A", (), {"run": lambda self, task, model: AiResult(text='{"ok": true}', model_served="m", seconds=0)}
        )()

    def refusing(name, settings, secret):
        def run(self, task, model):
            raise AiError("auth", "HTTP 401")

        return type("A", (), {"run": run})()

    pauses.pause(account, START + timedelta(hours=5))
    lift_pauses(ws, smoke_test(cfg, {}, refusing))
    assert account in pauses.active()
    lift_pauses(ws, smoke_test(cfg, {}, answering))
    assert pauses.active() == {}


# ---- a program that finishes without an answer is its own outcome ----------------------------------------


AGENT = r"""
import sys
mode = sys.argv[1]
sys.stdin.read()
if mode == "empty-file":
    import re
    open(re.findall(r"((?:/|\b[A-Za-z]:[\\/])\S+?\.json)", sys.argv[2])[-1], "w").write("   ")
elif mode == "limit":
    print("Usage limit reached. Resets in 5400 seconds.", file=sys.stderr)
    sys.exit(7)
"""


@pytest.fixture
def agent_script(tmp_path):
    path = tmp_path / "fake_agent.py"
    path.write_text(AGENT, encoding="utf-8")
    return str(path)


def agent(script, mode, *extra, **more):
    return ProviderSettings(
        adapter=CliAgentAdapter.name,
        models={"default": "agent-model"},
        timeout_seconds=5,
        agent=AgentSettings(command=[sys.executable, script, mode, *extra], **more),
    )


def test_a_program_that_exits_cleanly_with_nothing_on_its_output_is_no_output_never_an_empty_answer(agent_script):
    with pytest.raises(AiError) as silent:
        CliAgentAdapter(agent(agent_script, "silent")).run(TASK, "agent-model")
    assert silent.value.kind == "no_output"
    json_mode = agent(agent_script, "silent", output_json=True, output_fields={"text": "result"})
    with pytest.raises(AiError) as empty_json:
        CliAgentAdapter(json_mode).run(TASK, "agent-model")
    assert empty_json.value.kind == "no_output"


def test_an_empty_answer_file_and_a_missing_one_are_both_no_output(agent_script):
    blank = agent(agent_script, "empty-file", "{prompt}", output_via="outbox", packet_via="argument")
    with pytest.raises(AiError) as written_empty:
        CliAgentAdapter(blank).run(TASK, "agent-model")
    assert written_empty.value.kind == "no_output"
    with pytest.raises(AiError) as missing:
        CliAgentAdapter(agent(agent_script, "silent", output_via="outbox")).run(TASK, "agent-model")
    assert missing.value.kind == "no_output"


def test_a_failed_exit_is_still_read_from_the_exit_code_and_stream_not_called_no_output(agent_script):
    failing = agent(agent_script, "limit", errors={"exit_codes": {7: "quota"}})
    with pytest.raises(AiError) as limited:
        CliAgentAdapter(failing).run(TASK, "agent-model")
    assert limited.value.kind == "quota"


def test_a_reset_time_in_the_error_stream_is_read_only_where_the_account_says_to(agent_script):
    told = agent(agent_script, "limit", errors={"exit_codes": {7: "quota"}, "reset": [r"resets in (\d+) seconds"]})
    with pytest.raises(AiError) as limited:
        CliAgentAdapter(told).run(TASK, "agent-model")
    assert limited.value.kind == "quota" and limited.value.retry_after == 5400
    untold = agent(agent_script, "limit", errors={"exit_codes": {7: "quota"}})
    with pytest.raises(AiError) as unknown:
        CliAgentAdapter(untold).run(TASK, "agent-model")
    assert unknown.value.retry_after is None


def test_an_iso_reset_time_is_turned_into_seconds_from_now(agent_script):
    in_an_hour = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    error = CliAgentAdapter(
        agent(agent_script, "limit", errors={"reset": [r"until (\S+)"], "exit_codes": {7: "quota"}})
    ).classify_error(7, f"limit reached until {in_an_hour}", None)
    assert error.kind == "quota" and 3500 < error.retry_after <= 3600


def test_no_output_from_the_agent_is_retried_then_sent_to_the_person_and_never_done(env):
    set_responder(Scripted(AiError("no_output", "the agent finished without an answer")))
    request = hand(env)
    worker = worker_of(env)
    _, cfg, _, clock = env
    for wait in (0, 30, 60):
        clock.move(seconds=wait)
        worker.run_pending()
        assert data(env, request)["state"] in ("queued", "needs_you")
    stopped = data(env, request)
    assert stopped["state"] == "needs_you" and stopped["changeset"] is None
    assert "finished without giving an answer" in stopped["waiting"]


# ---- Today ----------------------------------------


def test_held_work_is_the_first_decide_line_with_its_count_and_nothing_restarts(env):
    ws, cfg, store, clock = env
    first, second = hand(env), hand(env, NOTE + " Also the covers.")
    worker = worker_of(env)
    # A change that needs a restart is waiting: new work is held, not run.
    worker.restart_needed = RESTART_NEEDED
    worker._hold_queued()
    lines = queue(ws, store, cfg, clock())
    assert lines[0].kind == "restart" and lines[0].group == "decide" and lines[0].count == 2
    assert lines[0].waiting == RESTART_NEEDED
    assert all(line.kind != "restart" for line in lines[1:])
    assert not worker.restarting and not worker.restart_requested
    assert [data(env, r)["state"] for r in (first, second)] == ["queued", "queued"]


def test_the_restart_line_comes_before_the_first_go_and_before_decisions(env):
    ws, cfg, store, clock = env
    cfg.ai.budgets.first_go = True
    waiting_for_go = hand(env)
    set_responder(Scripted(ANSWER))
    worker = worker_of(env)
    worker.run_pending()
    assert data(env, waiting_for_go)["approval"] == "required"
    held = hand(env, NOTE + " Held for a restart.")
    worker.restart_needed = RESTART_NEEDED
    worker._hold_queued()
    kinds = [line.kind for line in queue(ws, store, cfg, clock())]
    assert kinds.index("restart") == 0 and kinds.index("restart") < kinds.index("first_go")
    assert data(env, held)["waiting"] == RESTART_NEEDED


def test_no_restart_line_when_nothing_is_held(env):
    ws, cfg, store, clock = env
    hand(env)
    assert all(line.kind != "restart" for line in queue(ws, store, cfg, clock()))


def test_a_paused_account_is_a_risk_line_with_the_time_and_the_count_waiting(env):
    ws, cfg, store, clock = env
    set_responder(Scripted(quota(7200)))
    hand(env)
    hand(env, NOTE + " Also the covers.")
    worker_of(env).run_pending()
    [line] = [x for x in queue(ws, store, cfg, clock()) if x.kind == "paused"]
    assert line.group == "risk" and line.count == 2 and line.account == account_of(cfg)
    assert line.until == (START + timedelta(hours=2)).isoformat()
    assert (
        line.waiting
        == f"Waiting for {account_of(cfg)}'s limit to reset at {when_text(cfg, START + timedelta(hours=2), START)}"
    )
    clock.move(hours=3)
    assert all(x.kind != "paused" for x in queue(ws, store, cfg, clock()))


def test_a_pause_with_nothing_waiting_on_it_is_no_line(env):
    ws, cfg, store, clock = env
    Pauses(pauses_path(store), clock).pause(account_of(cfg), START + timedelta(hours=1))
    assert all(line.kind != "paused" for line in queue(ws, store, cfg, clock()))


# ---- a service that no longer lets the program run with the person's kind of account ------------------


def unsupported() -> AiError:
    return AiError("unsupported", "IneligibleTierError: this client is no longer supported")


def test_an_unsupported_account_is_never_retried_falls_to_the_next_one_and_shows_as_failing(env):
    from engine.ai.smoke import ai_state

    ws, cfg, store, clock = env
    first = as_a_real_account(cfg)
    cfg.ai.providers["second"] = cfg.ai.providers[first].model_copy(update={"accepted_unchecked": True})
    cfg.ai.tiers["routine"].fallback = ["second/default"]
    refused, other = Scripted(unsupported()), Scripted(ANSWER)
    router = Router(
        cfg, store, env={}, now=clock, adapter_factory=adapters_by_account(cfg, {first: refused, "second": other})
    )
    result, choice, _ = router.call(TASK, request_id="REQ-1")
    assert choice.provider == "second" and result.text == ANSWER
    assert refused.calls == 1, "it is tried once in the call, never again within it"
    # It is held with no reset (nothing says when it could work), until a check passes or the accounts change.
    assert Pauses(pauses_path(store), clock).active() == {first: NO_RESET}
    assert [r["error_kind"] for r in runs_of(env)] == ["unsupported", None]
    # With no other account the work waits on it, and the held account isn't called again.
    cfg.ai.tiers["routine"].fallback = []
    alone = Scripted(unsupported())
    router = Router(cfg, store, env={}, now=clock, adapter_factory=adapters_by_account(cfg, {first: alone}))
    with pytest.raises(AccountPaused) as stopped:
        router.call(TASK, request_id="REQ-2")
    assert stopped.value.account == first and alone.calls == 0
    assert ai_state(ws, cfg, store)[0] == "failing", "the latest request ended with the service refusing the account"


def test_an_unsupported_account_says_its_own_words_never_the_sign_in_hint(agent_script):
    from engine.ai.smoke import _problem
    from engine.ai.task import UNSUPPORTED_ADVICE, UNSUPPORTED_PLAIN
    from engine.dispatcher import RETRIED, _ai_failure, failure_in_words

    hint = "Open a terminal and sign in again"
    settings = agent(
        agent_script,
        "unsupported",
        errors={"unsupported": ["no longer supported"], "auth": ["sign in"]},
        sign_in_hint=hint,
    )
    caught = CliAgentAdapter(settings).classify_error(1, "This client is no longer supported. Please sign in", None)
    assert caught.kind == "unsupported" and caught.hint is None
    for told in (_ai_failure(caught), _problem(caught), failure_in_words(caught)):
        assert UNSUPPORTED_PLAIN in told and hint not in told
    assert _ai_failure(caught).endswith(f"{UNSUPPORTED_ADVICE}.") and "try again" not in _ai_failure(caught)
    assert "unsupported" not in RETRIED


@pytest.mark.parametrize("kind", ["provider_down", "other", "invalid_output", "no_output"])
def test_a_request_that_used_all_its_tries_is_a_today_line_at_once_whatever_stopped_it(env, kind):
    """The person's path: the last try fails and the same moment Today has a line for the request, with why, never a
    quiet wait; the tries before it are waits with a time, not lines."""
    ws, cfg, store, clock = env
    set_responder(Scripted(AiError(kind, "it went wrong")))
    request = hand(env)
    worker = worker_of(env)
    for index in range(cfg.dispatch.retries + 1):
        worker.run_pending()
        lines = [x for x in queue(ws, store, cfg, clock()) if x.request == request]
        last = index == cfg.dispatch.retries
        assert bool(lines) == last, f"try {index + 1}: a line only once no try is left"
        clock.move(minutes=10)
    [line] = lines
    assert line.waiting == data(env, request)["waiting"]
    assert line.waiting.startswith(f"Tried {cfg.dispatch.retries + 1} times")


def test_a_failing_service_is_retried_in_place_and_each_wait_names_only_the_latest_attempts_error(env):
    """The person's path: the service fails three times in a row with the network up. Each time the request stays
    in line (no failed state, no Today line) saying only the latest try's error; after the last it is the person's,
    with the last error only. (A slow answer is not retried: `test_a_slow_account_stops_once_saying_it_was_slow`.)"""
    ws, cfg, store, clock = env
    set_responder(
        Scripted(
            AiError("provider_down", "first slow answer"),
            AiError("provider_down", "second outage"),
            AiError("other", "third slow answer"),
        )
    )
    request = hand(env)
    worker = worker_of(env)
    for index, said in enumerate(("first slow answer", "second outage")):
        worker.run_pending()
        waiting = data(env, request)
        assert waiting["state"] == "queued" and waiting["retries"] == index + 1
        assert said in waiting["waiting"] and f"try {index + 2} of 3" in waiting["waiting"]
        assert not any(old in waiting["waiting"] for old in ("first slow answer", "second outage") if old != said)
        assert [x for x in queue(ws, store, cfg, clock()) if x.request == request] == []
        clock.move(minutes=10)
    worker.run_pending()
    stopped = data(env, request)
    assert stopped["state"] == "needs_you" and "third slow answer" in stopped["waiting"]
    assert "first slow answer" not in stopped["waiting"] and "second outage" not in stopped["waiting"]


def test_the_persons_own_hand_in_runs_before_background_work_that_was_queued_first(env, monkeypatch):
    """The person's path: twenty background changes are waiting and the person hands something in; theirs is the
    next one the assistant takes, and the rest keep their order."""
    import engine.worker as worker_module

    ws, cfg, store, clock = env
    set_responder(Scripted(ANSWER))
    background = [hand(env, f"{NOTE} Background item {n}.") for n in range(3)]
    with store.transaction() as tx:
        for request in background:
            current = tx.get("request", request)
            tx.update(
                "request",
                request,
                {"origin": "input"},
                WriteContext(actor="engine", trust="trusted", op="request.state"),
                read_version=current.version,
            )
    own = hand(env, f"{NOTE} My own note.")
    order = []
    real = worker_module.process

    def recording(ws, store, cfg, router, request_id, **kwargs):
        order.append(request_id)
        return real(ws, store, cfg, router, request_id, **kwargs)

    monkeypatch.setattr(worker_module, "process", recording)
    worker_of(env).run_pending()
    assert order[0] == own and order[1:4] == background


def test_queued_work_a_spending_limit_has_no_room_for_is_a_today_line_with_when_it_lifts(env):
    """H5-39: waiting work the day's limit holds is never only a status chip: one Today line names the limit, counts
    the work and says when it lifts (the person's next midnight), and goes when the limit is raised."""
    ws, cfg, store, clock = env
    cfg.ai.budgets.per_day_usd, cfg.ai.budgets.per_month_usd = 2.0, 30.0
    run = {"task": "notes", "provider": "main", "model": "m", "tier": "routine", "cost_usd": 1.995, "outcome": "ok"}
    with store.transaction() as tx:
        tx.create(
            "run", {**run, "request": None, "started_at": clock().isoformat()}, WriteContext("engine", "trusted", "t")
        )
        for _ in range(2):
            tx.create(
                "request",
                {
                    "task": "notes",
                    "origin": "input",
                    "state": "queued",
                    "range_usd": [0.01, 0.04],
                    "created_at": clock().isoformat(),
                },
                WriteContext("engine", "trusted", "t"),
            )
    [line] = [x for x in queue(ws, store, cfg, clock()) if x.kind == "limit"]
    assert (line.group, line.count, line.text) == ("risk", 2, "day")
    assert datetime.fromisoformat(line.until) == datetime(2026, 10, 14, tzinfo=zone(cfg))
    cfg.ai.budgets.per_day_usd = 5.0  # raised: nothing is held any more
    assert all(x.kind != "limit" for x in queue(ws, store, cfg, clock()))


def charging(cfg):
    """The test's accounts as accounts that charge. The stand-in AI is flat-rate, and a spent limit stops only
    further charges, never work on a flat plan (S-1134), so a test of a limit holding work says its account charges."""
    from engine.config.schema import Price

    for account in cfg.ai.providers.values():
        account.flat_rate = False
    for tier in cfg.ai.tiers.values():
        for ref in (tier.use, *tier.fallback):
            if ref:
                cfg.ai.prices.setdefault(ref, Price(input_per_million=1.0, output_per_million=1.0))


def test_a_daily_limit_holds_work_as_a_wait_not_a_failure_and_raising_it_lets_it_go(env):
    """A refused day's limit used to end a request as a stopped failure with a try counted; it waits instead, with why
    and until when, and a change of the limits lets it go at once."""
    from engine.worker import release_paused

    _, cfg, store, clock = env
    set_responder(Scripted(AiError("quota", "unused")))
    request = hand(env)
    charging(cfg)
    cfg.ai.budgets.per_day_usd = 0.0
    worker_of(env).run_pending()
    held = data(env, request)
    assert held["state"] == "queued" and held.get("retries", 0) == 0
    assert held["cause"]["kind"] == "budget" and held["cause"]["period"] == "day" and held["cause"]["until"]
    assert release_paused(store) == 1 and data(env, request)["cause"] is None


def test_work_waiting_for_the_budget_is_one_grouped_today_line_with_when_it_goes_on(env):
    ws, cfg, store, clock = env
    set_responder(Scripted(AiError("quota", "unused")))
    first, second = hand(env), hand(env, NOTE + " Also the second.")
    charging(cfg)
    cfg.ai.budgets.per_day_usd = 0.0
    worker_of(env).run_pending()
    assert data(env, first)["cause"]["kind"] == "budget" and data(env, second)["cause"]["kind"] == "budget"
    lines = [x for x in queue(ws, store, cfg, clock()) if x.kind == "limit"]
    assert len(lines) == 1 and lines[0].count == 2 and lines[0].text == "day"
    from datetime import datetime

    assert datetime.fromisoformat(lines[0].until) == datetime.fromisoformat(data(env, first)["cause"]["until"])


def test_a_monthly_limit_holds_work_as_a_wait_until_the_month_ends(env):
    _, cfg, store, clock = env
    set_responder(Scripted(AiError("quota", "unused")))
    request = hand(env)
    charging(cfg)
    cfg.ai.budgets.per_month_usd = 0.0
    worker_of(env).run_pending()
    held = data(env, request)
    assert held["state"] == "queued" and held.get("retries", 0) == 0
    assert held["cause"]["kind"] == "budget" and held["cause"]["period"] == "month"


def test_the_jobs_loop_beats_between_jobs_so_a_long_pass_is_not_taken_for_a_stuck_loop(env):
    """A pass of many slow jobs beat only at its start, so the watchdog saw a gap as long as the pass."""
    _, cfg, store, clock = env
    worker = worker_of(env)
    beats = []
    store.plugins.due_jobs = lambda now: ["a", "b", "c"]
    store.plugins.run_job = lambda name, now: beats.append(worker._beats.get("jobs"))
    worker._beats["jobs"] = 0.0
    worker.run_due_jobs()
    assert beats and all(b and b > 0 for b in beats)


def test_a_pass_over_its_deadline_is_reported_apart_from_a_loop_that_is_stuck(env):
    """A pass past its deadline that keeps moving is noted as long, never as stuck (G-01: build 79 said "nothing is
    running" while notes completed); a step that stops moving past the check-in limit is the stall."""
    import threading
    import time

    _, cfg, store, clock = env
    worker = worker_of(env)
    worker._loop_threads["jobs"] = threading.current_thread()  # a live loop
    now = time.monotonic()
    worker._pass_started["jobs"] = now - (cfg.steward.job_deadline_minutes * 60 + 1)
    worker._beats["jobs"] = now
    assert worker.passes_over_deadline(now) == ["jobs"]
    assert worker.stuck_since(now) is None
    state = next(s for s in worker.loop_states(now) if s["loop"] == "jobs")
    assert state["over_deadline"] and not state["stalled"] and state["alive"]
    worker._beats["jobs"] = now - (cfg.steward.background_stuck_after_minutes * 60 + 1)
    assert worker.stuck_since(now) is not None
    assert next(s for s in worker.loop_states(now) if s["loop"] == "jobs")["stalled"]
    worker._pass_started["jobs"] = now - 60
    worker._beats["jobs"] = now
    assert worker.stuck_since(now) is None
    assert worker.passes_over_deadline(now) == []


def test_a_budget_wait_ends_by_itself_when_its_period_rolls_over():
    from datetime import UTC, datetime, timedelta

    from engine.worker import waits_for_its_time

    now = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
    held = {"state": "queued", "cause": {"kind": "budget", "until": (now + timedelta(hours=1)).isoformat()}}
    assert waits_for_its_time(held, now)
    assert not waits_for_its_time(held, now + timedelta(hours=2))


def test_a_check_at_a_used_up_limit_says_credit_or_plan_allowance_by_kind_and_a_disconnect_says_neither():
    """The account check's own sentence follows the same split, and a dropped connection is never read as billing."""
    from engine.ai.smoke import _problem
    from engine.ai.task import AiError

    assert _problem(AiError("quota", "HTTP 402: no credit"), "hosted").startswith("The account is out of credit")
    planned = _problem(AiError("quota", "usage limit reached"), "hosted", flat=True)
    assert planned.startswith("The account's plan allowance is used up") and "credit" not in planned
    dropped = _problem(AiError("provider_down", "Server disconnected without sending a response."), "hosted")
    assert "credit" not in dropped and "allowance" not in dropped


def test_raising_the_apps_own_limit_lets_budget_held_work_go_and_leaves_an_accounts_credit_pause(env):
    """A change to the app's spending limits lets the work a limit held try again, and keeps an account paused for its
    service's credit or plan allowance: a raised limit here gives the account nothing more there. A change to who takes
    the work still lifts the pauses, as before."""
    from engine.config.yaml_edit import set_key

    ws, cfg, store, clock = env
    set_responder(Scripted(AiError("quota", "unused")))
    request = hand(env)
    charging(cfg)
    cfg.ai.budgets.per_day_usd = 0.0
    path = ws.config_dir / "ai.yaml"
    for key, value in (  # the same, in the file the live change reloads
        (["providers", account_of(cfg), "flat_rate"], False),
        (["prices", cfg.ai.tiers["routine"].use, "input_per_million"], 1.0),
        (["prices", cfg.ai.tiers["routine"].use, "output_per_million"], 1.0),
    ):
        path.write_text(set_key(path.read_text(encoding="utf-8"), key, value), encoding="utf-8")
    worker = worker_of(env)
    worker.run_pending()
    assert data(env, request)["cause"]["kind"] == "budget"
    account = account_of(cfg)
    pauses = Pauses(pauses_path(store), now=clock)
    pauses.pause(account, clock() + timedelta(days=3))  # out of credit at its service
    path.write_text(set_key(path.read_text(encoding="utf-8"), ["budgets", "per_day_usd"], 9.0), encoding="utf-8")
    assert worker.apply_live() is True
    assert data(env, request)["cause"] is None  # let go: it is admitted again as it starts
    assert account in pauses.active()  # the account's own pause stays


# ---- waiting work is not a row of What changed, so each cause is told somewhere else --------------------------------

#: How each cause a request is stored with is made visible once the work is out of What changed's history: the Today
#: line that asks the person (with the action that unblocks it), or only the queued count of the status, for a wait that
#: ends by itself. The stopped causes (the request is `needs_you`) stay rows and have their own Today lines.
QUEUED_CAUSES = {"paused", "budget", "offline", "identity", "no_account", "retry"}
STOPPED_CAUSES = {"data_level", "no_person", "no_fit"}


def test_every_cause_a_request_is_stored_with_is_walked_below():
    from typing import get_args

    from engine.records import StopCause

    assert set(get_args(StopCause.model_fields["kind"].annotation)) == QUEUED_CAUSES | STOPPED_CAUSES


def _queued(env, cause: dict) -> str:
    _, _, store, clock = env
    with store.transaction() as tx:
        return tx.create(
            "request",
            {
                "task": "notes",
                "origin": "input",
                "state": "queued",
                "cause": cause,
                "waiting": "Waiting",
                "created_at": clock().isoformat(),
            },
            WriteContext("engine", "trusted", "t"),
        ).id


def _lines(env, kind: str):
    ws, cfg, store, clock = env
    return [x for x in queue(ws, store, cfg, clock()) if x.kind == kind]


def _in_status(env) -> int:
    from engine.assistant_status import assistant_state

    _, cfg, store, clock = env
    return assistant_state(store, cfg, clock()).queued


def test_a_paused_cause_is_a_today_line_and_a_queued_count(env):
    ws, cfg, store, clock = env
    until = START + timedelta(hours=2)
    account = account_of(cfg)
    Pauses(pauses_path(store), clock).pause(account, until)
    _queued(env, {"kind": "paused", "account": account, "until": until.isoformat(), "tier": "routine"})
    [line] = _lines(env, "paused")
    assert line.count == 1 and line.account == account and line.until == until.isoformat()
    assert _in_status(env) == 1


def test_a_budget_cause_is_a_today_line_with_when_it_lifts_and_a_queued_count(env):
    until = datetime(2026, 10, 14, tzinfo=UTC)
    _queued(env, {"kind": "budget", "period": "day", "until": until.isoformat()})
    [line] = _lines(env, "limit")
    assert (line.count, line.text) == (1, "day") and datetime.fromisoformat(line.until) == until
    assert _in_status(env) == 1


def test_an_offline_cause_is_a_queued_count_then_a_today_line_after_the_configured_minutes(env):
    ws, cfg, store, clock = env
    since = clock() - timedelta(minutes=cfg.dispatch.offline_line_after_minutes - 1)
    _queued(env, {"kind": "offline", "since": since.isoformat(), "until": clock().isoformat()})
    assert _lines(env, "offline") == [] and _in_status(env) == 1, "a short wait is only counted: it ends by itself"
    clock.move(minutes=2)
    [line] = _lines(env, "offline")
    assert line.count == 1 and line.group == "risk"


def test_a_retry_cause_ends_by_itself_so_it_is_only_a_queued_count(env):
    _queued(env, {"kind": "retry", "until": (START + timedelta(minutes=5)).isoformat(), "idle": False})
    assert _in_status(env) == 1


def test_an_identity_cause_is_a_today_line_that_asks_the_person(env):
    ws, cfg, store, clock = env
    account = account_of(cfg)
    _queued(env, {"kind": "identity", "account": account, "why": "level", "level": "internal"})
    [line] = _lines(env, "identity")
    assert line.group == "decide" and line.state == "level" and line.account == account and line.count == 1
    assert _in_status(env) == 1


def test_an_identity_change_waiting_for_the_person_is_a_today_line(env):
    from engine.ai import identity
    from engine.ai.task import AgentIdentity
    from engine.legacy_names import private_dir

    ws, cfg, store, clock = env
    account = account_of(cfg)
    where = type("Where", (), {"private_dir": private_dir(store.path.parent)})()
    identity.observe(where, account, AgentIdentity("first@example.com", "read"), clock())
    assert identity.observe(where, account, AgentIdentity("second@example.com", "read"), clock()) == "changed"
    _queued(env, {"kind": "identity", "account": account, "why": "changed", "level": None})
    [line] = _lines(env, "identity")
    assert line.group == "decide" and line.state == "changed" and line.account == account
    assert _in_status(env) == 1


def test_a_no_account_cause_is_the_no_account_line_and_a_queued_count(env):
    ws, cfg, store, clock = env
    cfg.ai.tiers["routine"].use = None
    _queued(env, {"kind": "no_account"})
    [line] = _lines(env, "no_account")
    assert line.count >= 1 and "routine" in line.names
    assert _in_status(env) == 1


# ---- a queued retry of a request that settled by another path never repeats its write ---------------------------


def _settled_elsewhere(env, earlier: str) -> str:
    """A later attempt at the same request applied: the attempts before it are retired (as the dispatcher does when a
    redo applies). Returns the later request."""
    from engine.dispatcher import retire_earlier_attempts

    _, _, store, clock = env
    with store.transaction() as tx:
        later = tx.create(
            "request",
            {
                "task": "notes",
                "origin": "input",
                "state": "done",
                "previous": earlier,
                "created_at": clock().isoformat(),
            },
            WriteContext("engine", "trusted", "t"),
        ).id
    assert retire_earlier_attempts(store, later) == [earlier]
    return later


def test_a_retry_queued_for_a_change_that_settled_by_another_path_makes_no_call_and_no_second_write(env):
    from engine import change_rows

    ws, cfg, store, clock = env
    provider = Scripted("")
    set_responder(provider)
    request = hand(env)
    worker = worker_of(env)
    worker.run_pending()
    assert data(env, request)["state"] == "queued" and data(env, request)["cause"]["kind"] == "retry"
    calls, runs = provider.calls, len(store.read().list("run"))
    changesets = len(store.read().list("changeset"))
    _settled_elsewhere(env, request)
    clock.move(seconds=cfg.dispatch.retry_wait_seconds * 4)  # the retry's time has come
    set_responder(Scripted(ANSWER))  # a call now would apply an answer: the write must not repeat
    assert worker.run_pending() == 0
    kept = data(env, request)
    assert kept["state"] == "done" and kept["superseded_by"] and kept["cause"] is None
    assert provider.calls == calls and len(store.read().list("run")) == runs
    assert len(store.read().list("changeset")) == changesets, "no second write"
    assert change_rows.hidden(kept, None, cfg, None), "and the retired attempt is no row of What changed"


def test_an_attempt_retired_while_its_call_is_out_writes_nothing_of_that_run(env):
    from engine.dispatcher import retire_earlier_attempts

    ws, cfg, store, clock = env
    request = hand(env)
    with store.transaction() as tx:
        later = tx.create(
            "request",
            {
                "task": "notes",
                "origin": "input",
                "state": "done",
                "previous": request,
                "created_at": clock().isoformat(),
            },
            WriteContext("engine", "trusted", "t"),
        ).id
    calls: list[int] = []

    def answer(task):
        calls.append(1)
        retire_earlier_attempts(store, later)  # a later attempt applies while this call is out
        return ANSWER

    set_responder(answer)
    changesets = len(store.read().list("changeset"))
    worker_of(env).run_pending()
    kept = data(env, request)
    assert calls == [1] and kept["state"] == "done" and kept["superseded_by"] == later
    assert len(store.read().list("changeset")) == changesets and not kept.get("changeset")
