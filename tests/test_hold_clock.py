"""S-1066: every hold check reads the person's day from the clock it was given, never the machine's. The same stored
hold stands just before the start of its day and ends at it on the supplied clock, on every path a person sees; the
machine's own clock is long past the days used here, so a check that reads it would find every hold already over."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from engine import packet as packets
from engine import patterns, reminder_entries, reply_lines
from engine.applier import action_reply_problem
from engine.followups import put_on_hold
from engine.names import People
from engine.ops import ActionReplyOp, ReminderEntryOp
from engine.storage import Store, StoreError, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

_W = WriteContext("engine", "trusted", "test.hold_clock")
START = datetime(2021, 3, 1, 9, 0, tzinfo=UTC)  # when the hold was made
ENDS = date(2021, 3, 3)  # the hold's day
BEFORE = datetime(2021, 3, 2, 23, 59, tzinfo=UTC)  # the last minute before it
AT = datetime(2021, 3, 3, 0, 0, tzinfo=UTC)  # the start of it, on the person's clock (UTC here)


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC"})
    store = Store(ws.db_path, cfg=cfg, clock=lambda: AT.isoformat())
    yield ws, cfg, store
    store.close()


def held(store, cfg, text="Send the print files", **more) -> str:
    me = cfg.workspace.user.person
    with store.transaction() as tx:
        item = tx.create("action", {"text": text, "owners": [{"person": me}], "status": "open", **more}, _W).id
    put_on_hold(store, item, "the holiday", until=ENDS, now=START, here=UTC)
    return item


def moved(store, item, times=3) -> None:
    for n in range(times):
        with store.transaction() as tx:
            found = tx.get("action", item)
            tx.update("action", item, {"due": f"2021-04-{n + 1:02d}"}, _W, read_version=found.version)


def test_the_patterns_read_a_hold_against_the_clock_they_were_given(env):
    _, cfg, store = env
    me = cfg.workspace.user.person
    todo = held(store, cfg, "Move the shelves", due="2021-03-30")
    moved(store, todo, cfg.steward.patterns.moved_times)
    other = next(p.id for p in store.read().list("person") if p.id != me)
    replies = [
        held(store, cfg, f"Reply about item {i}", reply_owed=True, asker=other)
        for i in range(max(cfg.steward.patterns.owed_replies, 1))
    ]
    assert not patterns.all_found(store, cfg, BEFORE), "still on hold just before its day"
    found = patterns.all_found(store, cfg, AT)
    assert {x.state for x in found} == {patterns.MOVED, patterns.REPLIES}, "back at the start of its day"
    assert [x.actions for x in found if x.state == patterns.MOVED] == [[todo]]
    assert sorted(i for x in found if x.state == patterns.REPLIES for i in x.actions) == sorted(replies)


def test_the_replies_owed_read_a_hold_against_the_clock_they_were_given(env):
    ws, cfg, store = env
    other = next(p.id for p in store.read().list("person") if p.id != cfg.workspace.user.person)
    item = held(store, cfg, "Answer the printer", reply_owed=True, asker=other)
    ids = lambda now: [o.action for o in reply_lines.plan(ws, store.read(), now)]  # noqa: E731
    assert item not in ids(BEFORE)
    assert item in ids(AT)


def test_a_reply_held_on_something_open_is_approved_only_from_its_day_on_the_clock_given(env):
    _, cfg, store = env
    other = next(p.id for p in store.read().list("person") if p.id != cfg.workspace.user.person)
    item = held(store, cfg, "Answer the printer", reply_owed=True, asker=other, reply="Yes, Tuesday.")
    op = ActionReplyOp(id=item, approve=True) if "approve" in ActionReplyOp.model_fields else ActionReplyOp(id=item)
    assert "waits on something still open" in (action_reply_problem(store.read(), op, BEFORE) or "")
    assert action_reply_problem(store.read(), op, AT) is None


def test_a_reminder_entry_is_kept_for_a_held_to_do_only_from_its_day_on_the_stores_clock(env, tmp_path):
    ws, cfg, store = env
    item = held(store, cfg)
    op = ReminderEntryOp(action=item, at=AT + timedelta(hours=5))
    ctx = SimpleNamespace(actor="reminders", store=store)

    def keep(clock: datetime):
        store.clock = lambda: clock.isoformat()
        with store.transaction() as tx:
            return reminder_entries.apply(tx, op, ctx, _W)

    with pytest.raises(StoreError, match="no reminder to keep"):
        keep(BEFORE)
    assert keep(AT)[0]["kind"] == "event"


def test_the_open_actions_in_a_packet_say_on_hold_until_the_day_on_the_day_given(env):
    _, cfg, store = env
    item = held(store, cfg)
    people = People(store, cfg)
    before = packets._open_actions(store, people, today=BEFORE.date())
    at = packets._open_actions(store, people, today=AT.date())
    line = lambda text: next(x for x in text.splitlines() if x.startswith(f"- {item}"))  # noqa: E731
    assert "on hold" in line(before)
    assert "on hold" not in line(at)
