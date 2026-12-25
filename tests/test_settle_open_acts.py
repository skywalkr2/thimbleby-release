"""A send that got no clear answer settles itself (S-1422): the worker's pass asks the service about the act on a
backoff the watch settings give, never sends it again and never needs a restart, and after the limit the act is
`uncertain`, which Today already has a line for."""

from __future__ import annotations

import pytest

from engine.channels import FakeChannel
from engine.worker import Events, Worker
from tests.test_publisher import Env


@pytest.fixture
def env(tmp_path, demo):
    e = Env(tmp_path, demo)
    e.cfg.watch.settle_after_seconds = 60
    e.cfg.watch.settle_tries = 3
    yield e
    e.close()


def lost_send(env: Env, *, answer: str = "truth", mode: str = "timeout_after_send") -> str:
    env.use(FakeChannel(mode=mode, answer=answer))
    act_id = env.ready()
    assert env.publisher.send(act_id).status == "sending"
    assert env.act(act_id)["status"] == "sending"
    return act_id


def worker(env: Env) -> Worker:
    return Worker(env.ws, env.store, env.cfg, Events(), now=env.clock)


def test_a_send_that_went_out_but_lost_its_answer_is_marked_sent_by_the_pass_without_sending_again(env):
    act_id = lost_send(env)
    w = worker(env)
    w.settle_open_acts()
    assert env.act(act_id)["status"] == "sending" and env.fake.status_calls == []  # inside its first wait
    env.clock.later(2)
    w.settle_open_acts()
    assert env.act(act_id)["status"] == "sent"
    assert len(env.fake.calls) == 1 and len(env.fake.delivered) == 1  # asked once, never sent again


def test_a_send_that_never_went_out_is_reopened_for_the_person_and_not_sent_again(env):
    act_id = lost_send(env, mode="timeout")
    w = worker(env)
    w.settle_open_acts()
    env.clock.later(2)
    w.settle_open_acts()
    assert env.act(act_id)["status"] == "approved"
    assert len(env.fake.calls) == 1 and env.fake.delivered == []


def test_an_unanswered_act_is_asked_again_on_a_doubling_wait_and_is_uncertain_after_the_limit(env):
    act_id = lost_send(env, answer="unknown")
    w = worker(env)
    w.settle_open_acts()
    env.clock.later(2)  # first ask, 60 seconds after it was first seen
    w.settle_open_acts()
    assert env.fake.status_calls == ["attempt-1"] and env.act(act_id)["status"] == "sending"
    env.clock.later(1)  # the next wait is twice as long: nothing yet
    w.settle_open_acts()
    assert len(env.fake.status_calls) == 1
    env.clock.later(2)  # second ask
    w.settle_open_acts()
    assert len(env.fake.status_calls) == 2 and env.act(act_id)["status"] == "sending"
    env.clock.later(5)  # the third and last ask: still no answer, so it is uncertain
    w.settle_open_acts()
    assert len(env.fake.status_calls) == 3
    assert env.act(act_id)["status"] == "uncertain"
    assert len(env.fake.calls) == 1  # never sent again
    env.clock.later(60)
    w.settle_open_acts()
    assert len(env.fake.status_calls) == 3  # settled for good
