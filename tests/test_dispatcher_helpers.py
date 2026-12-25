# ruff: noqa: F811
"""The worker builds packets through the helper pool (S-1177, batch 4; design 6.7). The helper only reads and builds:
the assistant's call, the checks, the applier and every write stay in the app, and a record edited after the build is
refused at apply as it is with no helper. Names and ids come from the fixtures."""

from __future__ import annotations

import json

import pytest

import engine.dispatcher as dispatcher
import engine.replays as replays
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import apply_as_person
from engine.dispatcher import process
from engine.intake import hand_in
from engine.packet_helpers import PacketPool, build_packet
from engine.replays import evaluate_replays
from tests.conftest import DEMO_A, DEMO_B
from tests.platforms import end_at_once
from tests.test_packet_movable import TODAY
from tests.test_run_keeps_own_edits import NOW, an_open_action, quote
from tests.test_silent_stops import (
    ANSWER,
    Scripted,
    data,
    env,  # noqa: F401  (the engine fixture)
    hand,
    worker_of,
)

#: This module is about the helper processes, so the suite's default of no helpers does not apply to it.
WITH_HELPERS = True


@pytest.fixture
def pools():
    made = []

    def make(root, size=1, timeout=120):
        pool = PacketPool(root, size, timeout)
        made.append(pool)
        return pool

    yield make
    for pool in made:
        pool.close()


# ---- the replays of both made-up workspaces, built through a helper ------------------------------------------------


@pytest.mark.parametrize("template", [DEMO_A, DEMO_B], ids=lambda t: t.name)
def test_every_replay_passes_with_its_packet_built_in_a_helper(template, monkeypatch, pools):
    by_root: dict = {}
    original = dispatcher.process

    built: set = set()  # the workspaces where a run asked for a packet (a run that finds nothing to ask builds none)

    def through_a_helper(ws, store, cfg, router, request_id, **how):
        pool = by_root.get(ws.root) or by_root.setdefault(ws.root, pools(ws.root))
        if not hasattr(pool, "_counted"):
            asked = pool.build

            def counted(*args, **kwargs):
                built.add(ws.root)
                return asked(*args, **kwargs)

            pool.build, pool._counted = counted, True
        return original(ws, store, cfg, router, request_id, pool=pool, **how)

    helped: dict = {}  # each workspace's helpers when its replay ended
    ended = replays._Play.close

    def ends(play):
        """A replay's own helpers end with it: they read its workspace, which is removed next."""
        if pool := by_root.get(play.ws.root):
            helped[play.ws.root] = pool.pids()
            pool.close()
        ended(play)

    monkeypatch.setattr(dispatcher, "process", through_a_helper)
    monkeypatch.setattr(replays._Play, "close", ends)
    report = evaluate_replays(template, stub=True, runs=1, env={})
    failed = [(r.case, r.missing + r.forbidden + [r.error or ""]) for r in report.results if not r.passed]
    assert not failed
    assert built and all(helped[root] for root in built), "a helper built them"
    assert [(p.fallbacks, p.rebuilds) for p in by_root.values()] == [(0, 0)] * len(by_root)


# ---- an edit between the build and the apply is refused as it is without a helper ---------------------------------


def _run_over_an_edit(env, pool):
    ws, cfg, store, _ = env
    target = an_open_action(store)
    words = "push it to the end of next month"
    answer = [quote({"op": "action.move", "id": target.id, "due": "2026-11-30"}, words)]
    edit = [{"op": "record.set", "kind": "action", "id": target.id, "field": "due", "value": "2026-10-27"}]
    asked: list = []

    def responder(task):
        asked.append(task)
        if len(asked) == 1:
            apply_as_person(store, cfg, edit, "The person's own edit")
        return json.dumps({"summary": "From the note.", "ops": answer})

    set_responder(responder)
    handed = hand_in(ws, store, note=f"{target.data['text']}: {words}", now=NOW)
    cs_id = process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=NOW, pool=pool)
    ops = store.read().get("changeset", cs_id).data["ops"]
    return store.read().get("action", target.id).data["due"], [(o["status"], o.get("reason")) for o in ops]


def test_a_record_edited_after_the_helpers_build_is_refused_at_apply_as_with_no_helper(env, tmp_path, pools):
    without = _run_over_an_edit(env, None)
    ws, cfg, store, clock = env
    # The same case again in a second workspace, with its packet built in a helper.
    from engine.storage import Store
    from engine.workspace import init_workspace

    other = init_workspace(tmp_path / "other", template=DEMO_B, git=False)
    other_cfg = other.config(env={})
    other_store = Store(other.db_path)
    try:
        pool = pools(other.root)
        within = _run_over_an_edit((other, other_cfg, other_store, clock), pool)
    finally:
        other_store.close()
    assert pool.pids() and pool.fallbacks == 0
    assert within == without
    assert within[1][0][0] == "held" and "You changed this while" in within[1][0][1]


# ---- a helper that fails, and one that is not there ----------------------------------------------------------------


def test_a_helper_killed_before_it_answers_falls_back_and_the_item_completes(env, pools):
    ws, cfg, store, clock = env
    set_responder(Scripted(ANSWER))
    pool = pools(ws.root)
    pool.start()
    for pid in pool.pids():
        end_at_once(pid)
    request = hand(env)
    process(ws, store, cfg, Router(cfg, store, env={}, now=clock), request, now=clock(), pool=pool)
    assert pool.fallbacks == 1
    assert data(env, request)["state"] in ("done", "review")


def test_a_build_that_fails_in_the_helper_and_in_the_app_is_a_line_for_the_person(env, monkeypatch):
    ws, cfg, store, clock = env
    cfg.steward.packet_helpers = 1
    set_responder(Scripted(ANSWER))
    worker = worker_of(env)
    pool = worker.packet_pool()
    assert pool is not None
    pool.timeout = 0.001  # the helper is stopped before it can answer; the app's own build then fails too

    def broken(*args, **how):
        raise RuntimeError("the build failed")

    monkeypatch.setattr(dispatcher, "build_packet", broken)
    request = hand(env)
    try:
        worker.run_pending()
    finally:
        worker.stop()
    stopped = data(env, request)
    assert pool.fallbacks == 1
    assert stopped["state"] == "needs_you" and stopped["waiting"]


def test_with_no_helpers_none_starts_and_the_item_completes_as_before(env):
    ws, cfg, store, clock = env
    cfg.steward.packet_helpers = 0
    set_responder(Scripted(ANSWER))
    worker = worker_of(env)
    request = hand(env)
    worker.run_pending()
    assert worker.packet_pool() is None and worker._packet_pool is None
    assert data(env, request)["state"] in ("done", "review")
    assert PacketPool(ws.root, 0, 60).pids() == []


# ---- the settings are the server's ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("flags", "environment"),
    [
        ({"dispatch.max_input_chars": 1000}, {}),
        ({}, {"THIMBLEBY__DISPATCH__MAX_INPUT_CHARS": "1000"}),
    ],
    ids=["a flag", "an environment variable"],
)
def test_a_setting_given_only_by_a_flag_or_the_environment_reaches_the_helpers_build(env, pools, flags, environment):
    ws, cfg, store, clock = env
    long = hand_in(ws, store, note="", pasted="The printer ships the proofs on the fifth. " * 40, now=clock()).request
    pool = pools(ws.root)
    stamp = "same"
    plain = pool.build(long, TODAY, stamp, lambda: build_packet(ws, store, cfg, long, TODAY), cfg)
    assert not plain[0].too_long
    given = ws.config(env=environment, flags=flags)  # the files say nothing of it
    assert given.dispatch.max_input_chars == 1000
    shown = pool.build(long, TODAY, stamp, lambda: pytest.fail("this should have run in a helper"), given)
    assert shown[0].too_long, "the helper built with the settings it was sent, not the ones in the files"
    assert pool.fallbacks == 0


# ---- the pool follows the settings and the add-ons -----------------------------------------------------------------


def test_apply_live_with_a_new_size_replaces_the_helpers_and_add_ons_changed_rebuilds_them(env):
    ws, cfg, store, clock = env
    cfg.steward.packet_helpers = 1
    worker = worker_of(env)
    try:
        pool = worker.packet_pool()
        pool.start()
        first = set(pool.pids())
        assert len(first) == 1
        steward = ws.config_dir / "steward.yaml"
        steward.write_text(
            steward.read_text(encoding="utf-8").replace("packet_helpers: 1", "packet_helpers: 2"), encoding="utf-8"
        )
        assert "packet_helpers: 2" in steward.read_text(encoding="utf-8")
        assert worker.apply_live()
        assert pool.size == 2
        pool.start()
        assert len(pool.pids()) == 2 and not first & set(pool.pids())
        before = pool.rebuilds
        again = set(pool.pids())
        worker.add_ons_changed()
        assert pool.rebuilds == before + 1
        pool.start()
        assert len(pool.pids()) == 2 and not again & set(pool.pids())
    finally:
        worker.stop()
    assert worker._packet_pool is None and pool.pids() == [], "stopping the worker ends its helpers"
