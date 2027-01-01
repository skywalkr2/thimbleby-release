"""With a side chosen, Today's lines for what is due today are that side's alone, and so is the line for the rest."""

from __future__ import annotations

from datetime import UTC, datetime

from engine.today_queue import queue
from tests import trust_fixture as shared
from tests.trust_fixture import make

base, env, four = shared.base, shared.env, shared.four

NOW = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)


def test_a_sides_filter_shows_only_that_sides_to_dos_and_counts_only_its_rest(four):
    cfg, store = four.cfg, four.store
    cfg.ui.today.due_lines = 1
    owners = [{"person": cfg.workspace.user.person}]
    today = NOW.date().isoformat()
    made = {
        side: [
            make(store, "action", text=f"Send {side} plan {n}", owners=owners, project=four.ids[side], due=today)
            for n in range(3)
        ]
        for side in ("personal", "biza")
    }

    def lines(side):
        found = queue(four.ws, store, cfg, NOW, side=side)
        return [line.actions for line in found if line.kind == "todo_now"]

    for side, actions in made.items():
        assert lines(four.ids[side]) == [actions[:1], actions[1:]]
    assert lines(four.ids["job"]) == []
    every = [a for actions in made.values() for a in actions]
    assert lines(None) == [every[:1], every[1:]]
