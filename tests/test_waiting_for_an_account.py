"""Work that waits for an AI account is tried once, not once per item (S-1927): when a try finds no account for a kind
of work, the others of that kind in line take the same cause and words in one change; adding an account lets all go.
While work that comes one after another finishes, an open screen is told at most once every few seconds, and at once
when the person pressed something. Names and ids come from the fixtures."""

from __future__ import annotations

import threading

import pytest

from engine import mail_sorting
from engine.ai.router import tiers_for, unserved
from engine.config.schema import RouteRule, RouteWhen
from engine.dispatcher import hold_unserved
from engine.storage import WriteContext
from engine.today_queue import queue
from engine.worker import Events, release_paused, release_served
from tests.test_mail_sorting import make, read, unplaced
from tests.test_mail_sorting_pending import account  # noqa: F401
from tests.test_mail_sorting_pending import worker_of as mail_worker
from tests.test_silent_stops import ANSWER, NOTE, Scripted, data, env, hand, set_responder, worker_of  # noqa: F401

_TEST = WriteContext("engine", "trusted", "test.no-account")


def without_accounts(cfg):
    """Take the account from every kind of work. Returns what gives them back."""
    kept = {name: tier.model_copy() for name, tier in cfg.ai.tiers.items()}
    for tier in cfg.ai.tiers.values():
        tier.use, tier.fallback = "", []

    def back():
        for name, tier in kept.items():
            cfg.ai.tiers[name].use, cfg.ai.tiers[name].fallback = tier.use, tier.fallback

    return back


def line_up(env, count: int, **changes) -> list[str]:  # noqa: F811
    """This many notes in line, as a mailbox leaves them."""
    asked = [hand(env, f"{NOTE} Variant {n} with other words.") for n in range(count)]
    with env[2].transaction() as tx:
        for request in asked:
            held = tx.get("request", request)
            tx.update("request", request, {"origin": "input", **changes}, _TEST, read_version=held.version)
    return asked


@pytest.fixture
def tries(monkeypatch):
    """The requests the worker tried."""
    from engine import worker

    seen: list[str] = []
    real = worker.process

    def process(ws, store, cfg, router, request, **kwargs):
        seen.append(request)
        return real(ws, store, cfg, router, request, **kwargs)

    monkeypatch.setattr(worker, "process", process)
    return seen


def test_a_line_with_no_account_is_tried_once_and_every_item_says_why_it_waits(env, tries):  # noqa: F811
    ws, cfg, store, clock = env
    set_responder(Scripted(ANSWER))
    back = without_accounts(cfg)
    asked = line_up(env, 8)
    worker = worker_of(env)
    before = store.read().ledger_position()
    worker.run_pending()
    assert len(tries) == 1
    held = [data(env, r) for r in asked]
    assert {d["state"] for d in held} == {"queued"} and {d["cause"]["kind"] for d in held} == {"no_account"}
    assert len({d["waiting"] for d in held}) == 1 and "account" in held[0]["waiting"].lower()
    assert {d["attempts"] for d in held} == {0}
    # Two fields for each of the others, and what the one try wrote: never a try's worth for each.
    assert store.read().ledger_position() - before <= 2 * len(asked) + 20
    assert [line.kind for line in queue(ws, store, cfg, clock())].count("no_account") == 1  # the one line still asks
    worker.run_pending()
    assert len(tries) == 1, "nothing is tried again while no account does this work"
    # A note that comes in later says it too, at the cost of its own try.
    [later] = line_up(env, 1)
    worker.run_pending()
    assert data(env, later)["cause"]["kind"] == "no_account" and len(tries) == 2
    back()
    assert release_paused(store) == len(asked) + 1  # what a changed account does (`Worker.apply_live`)
    worker.run_pending()
    assert {data(env, r)["state"] for r in [*asked, later]} <= {"review", "done"}


def test_mail_that_waits_for_its_sorting_is_not_tried_one_by_one_either(tmp_path, account, tries):  # noqa: F811
    """The day-one path: the mailbox is connected first, the account later. Nothing is lost of the sorting."""
    account.answers = {"Subject 0": "sales"}
    ws, cfg, store = make(tmp_path, [unplaced(n) for n in range(6)])
    try:
        account.broken = True
        read(ws, store)
        account.broken = False
        account.kinds.clear()
        back = without_accounts(cfg)
        worker = mail_worker(ws, cfg, store)
        worker.run_pending()
        held = [r.data for r in store.read().list("request")]
        assert len(held) == 6 and {d["cause"]["kind"] for d in held} == {"no_account"}
        assert {d["state"] for d in held} == {"queued"} and all(d["sort_pending"] for d in held)
        assert len(tries) == 1 and account.kinds == []
        back()
        assert release_paused(store) == 6
        worker.run_pending()
        assert account.kinds.count("sort-mail") == 1 and account.kinds.count("notes") == 5
        aside = [r.data for r in store.read().list("request") if r.data.get("set_aside")]
        assert len(aside) == 1 and aside[0]["set_aside"]["section"] == "sales"
    finally:
        store.close()


def test_a_wait_or_a_choice_of_its_own_is_left_as_it_is(env):  # noqa: F811
    _ws, cfg, store, clock = env
    set_responder(Scripted(ANSWER))
    chosen = cfg.ai.tiers["routine"].use
    without_accounts(cfg)
    plain, retry, picked = line_up(env, 3)
    waits = {"kind": "retry", "until": clock().replace(year=clock().year + 1).isoformat(), "idle": False}
    with store.transaction() as tx:
        tx.update("request", retry, {"cause": waits, "waiting": "Later"}, _TEST, read_version=2)
        tx.update("request", picked, {"use": chosen}, _TEST, read_version=2)
    worker_of(env).run_pending()
    assert data(env, plain)["cause"]["kind"] == "no_account"
    assert (data(env, retry)["cause"]["kind"], data(env, retry)["waiting"]) == ("retry", "Later")
    assert data(env, picked)["state"] in ("review", "done"), "the account the person picked for it does it"


def test_mail_an_account_can_still_sort_is_never_held_with_work_that_has_none(env):  # noqa: F811
    _ws, cfg, store, _clock = env
    chosen = cfg.ai.tiers["routine"].use
    without_accounts(cfg)
    asked, to_sort = line_up(env, 2)
    with store.transaction() as tx:
        tx.update("request", to_sort, {"sort_pending": True}, _TEST, read_version=2)
    cfg.watch.sorting = "ai"
    cfg.ai.routing.clear()  # one tier for each kind of work
    other = min(set(cfg.ai.tiers) - tiers_for(cfg, store.plugins, data(env, asked)["task"]))
    cfg.ai.tiers[other].use = chosen
    cfg.ai.routing.append(RouteRule(when=RouteWhen(task=mail_sorting.KIND), tier=other))
    assert unserved(cfg, store.plugins, data(env, asked)["task"])
    hold_unserved(store, cfg, asked, "No account for this", {"kind": "no_account"}, 0)
    assert data(env, asked)["cause"]["kind"] == "no_account" and data(env, to_sort)["cause"] is None
    # With none for the sorting either, both wait.
    cfg.ai.tiers[other].use = ""
    hold_unserved(store, cfg, asked, "No account for this", {"kind": "no_account"}, 0)
    assert data(env, to_sort)["cause"]["kind"] == "no_account"


def test_a_routing_rule_that_sends_some_of_it_to_an_account_keeps_each_one_tried(env, tries):  # noqa: F811
    _ws, cfg, store, _clock = env
    chosen = cfg.ai.tiers["routine"].use
    without_accounts(cfg)
    task = data(env, line_up(env, 1)[0])["task"]
    assert unserved(cfg, store.plugins, task) and unserved(cfg, store.plugins, mail_sorting.KIND)
    cfg.ai.tiers["deep"].use = chosen
    cfg.ai.routing.append(RouteRule(when=RouteWhen(task=task, input_chars_over=10**6), tier="deep"))
    assert "deep" in tiers_for(cfg, store.plugins, task) and not unserved(cfg, store.plugins, task)
    line_up(env, 2)
    worker_of(env).run_pending()
    assert len(tries) == 3


def test_an_account_added_while_the_app_was_closed_lets_the_work_go_at_the_start(env):  # noqa: F811
    _ws, cfg, store, _clock = env
    back = without_accounts(cfg)
    asked = line_up(env, 3)
    worker_of(env).run_pending()
    assert release_served(store, cfg) == 0, "still no account: it goes on waiting, and says why"
    back()
    assert release_served(store, cfg) == 3
    assert not any(data(env, r).get("cause") for r in asked)


# ---- how often an open screen is told ----------------------------------------------------------------------------


@pytest.fixture
def ticks(monkeypatch):
    """The clock the events go by, moved by the test."""
    from engine import worker

    clock = [1000.0]
    monkeypatch.setattr(worker.time, "monotonic", lambda: clock[0])
    return clock


def test_work_that_streams_in_is_told_once_every_few_seconds(ticks):
    events = Events()
    told = [events.version]
    for _ in range(100):  # ten pieces a second, for ten seconds
        events.streamed()
        told.append(events.wait(told[-1], 0))
        ticks[0] += 0.1
    assert events.version <= 1 + 10 / Events.STREAM_SECONDS + 1
    assert told[1] == 1, "the first is told at once"
    # The last ones are told too, when their time is up.
    before = events.version
    events.streamed()
    ticks[0] += Events.STREAM_SECONDS
    assert events.wait(before, 0) == before + 1
    ticks[0] += Events.STREAM_SECONDS
    assert events.wait(before + 1, 0) == before + 1, "once, not again"


def test_a_press_is_told_at_once_and_tells_what_streamed_in_before_it(ticks):
    events = Events()
    events.streamed()
    events.streamed()
    held = events.version
    events.wrote()
    assert events.version == held + 1
    ticks[0] += Events.STREAM_SECONDS
    assert events.wait(held + 1, 0) == held + 1, "the press's own telling covered it"


def test_a_change_that_names_its_screens_does_not_hide_the_work_that_waits_to_be_told(ticks):
    events = Events()
    events.streamed()
    events.streamed()
    events.changed("packs")
    seen = events.version
    ticks[0] += Events.STREAM_SECONDS
    assert events.wait(seen, 0) == seen + 1


def test_a_page_that_waits_wakes_when_the_held_telling_is_due(monkeypatch):
    monkeypatch.setattr(Events, "STREAM_SECONDS", 0.05)
    events = Events()
    events.streamed()
    seen = events.version
    found = []
    page = threading.Thread(target=lambda: found.append(events.wait(seen, 10)))
    page.start()
    events.streamed()
    page.join(timeout=5)
    assert found == [seen + 1]


def test_the_persons_own_work_is_told_as_it_happens_and_a_mailboxs_is_not(env, monkeypatch):  # noqa: F811
    set_responder(Scripted(ANSWER))
    worker = worker_of(env)
    told: list[str] = []
    monkeypatch.setattr(worker.events, "wrote", lambda: told.append("at once"))
    monkeypatch.setattr(worker.events, "streamed", lambda: told.append("streamed"))
    line_up(env, 2)
    worker.run_pending()
    assert told.count("streamed") >= 4 and "at once" not in told
    told.clear()
    hand(env, NOTE + " Typed by the person.")
    worker.run_pending()
    assert told.count("at once") >= 2 and "streamed" not in told
