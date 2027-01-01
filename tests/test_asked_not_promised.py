"""A to-do somebody only asked for is for them, and is never said to be promised (S-3235). It is a promise when the
record says how it is known (`basis`): the screens and what the assistant reads both go by that."""

from __future__ import annotations

from datetime import timedelta

import pytest

from engine import action_work, people_memory
from engine.names import People
from engine.packet import _open_actions
from engine.today import zone
from engine.today_queue import queue
from tests import test_meetings_people as base
from tests import test_promise_routes as routes
from tests.test_meetings_people import NOW, TODAY, me, person, promise, update

env = base.env  # the meetings tests' workspace fixture
api = routes.api


@pytest.mark.parametrize(("basis", "said"), [("said", True), ("inferred", True), (None, False)])
def test_the_view_of_a_to_do_says_whether_anybody_promised_it(api, basis, said):
    action = routes.made_by_the_assistant(api)
    update(api.app_store, "action", action, {"basis": basis})
    view = api.get(f"/api/promises/{action}").json()
    assert (view["promised"], bool(view["promised_to"])) == (said, True)


@pytest.mark.parametrize("asked", [True, False])
def test_what_is_open_with_a_person_says_what_was_promised_and_what_was_only_asked_for(env, asked):
    _, cfg, store = env
    ana, basis = person(store, "Ana Guest"), None if asked else "said"
    mine = promise(store, cfg, me(cfg), ana, "Send the seating plan", basis=basis)
    hers = promise(store, cfg, ana, me(cfg), "Return the keys", basis=basis)
    found = people_memory.open_with(store.read(), me(cfg), ana, TODAY, zone(cfg))
    assert [(i.id, i.promised) for i in found["promised_to"]] == [(mine, not asked)]
    assert [(i.id, i.promised) for i in found["promised_by"]] == [(hers, not asked)]


@pytest.mark.parametrize("asked", [True, False])
def test_the_line_about_a_quiet_to_do_says_whether_it_was_promised(env, asked):
    ws, cfg, store = env
    ana = person(store, "Ana Guest")
    store.clock = lambda: f"{TODAY - timedelta(days=8)}T09:00:00+00:00"
    promise(store, cfg, ana, me(cfg), "Return the contract", basis=None if asked else "said")
    (line,) = [x for x in queue(ws, store, cfg, NOW) if x.kind == "quiet_promise"]
    assert line.promised is not asked


def test_the_assistant_reads_whom_a_to_do_is_for_and_no_promise(env):
    _, cfg, store = env
    ana = person(store, "Ana Guest")
    asked = promise(store, cfg, me(cfg), ana, "Send the seating plan", basis=None)
    (row,) = [x for x in _open_actions(store, People(store, cfg)).splitlines() if x.startswith(f"- {asked} ")]
    assert "; for Ana Guest" in row and "promised" not in row
    facts = action_work.describe(store, cfg, store.read().get("action", asked))
    assert "For: Ana Guest" in facts and "Promised" not in facts
