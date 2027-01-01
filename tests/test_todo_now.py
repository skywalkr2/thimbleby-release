"""A person's own to-do that is due today, or that somebody says can't wait, is a line of its own on Today (S-3223,
S-3231): three lines and one for the rest, never a second line for one thing, and the same to-dos as the brief, the
evening and the to-dos list say."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import entry_ties, line_ways, suggestions
from engine.brief import build as brief_of
from engine.open_items import open_actions
from engine.storage import Store, WriteContext
from engine.today_queue import queue, queue_split
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records
from tests.test_views import TOKEN

#: Nine in the morning where the fictional workspace is, on a day none of its own to-dos is due.
NOW = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)
TODAY = NOW.date()
_TEST = WriteContext(actor="pm", trust="trusted", op="test.todo-now")


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"ui.today.due_lines": 3})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()


def me(cfg) -> str:
    return cfg.workspace.user.person


def other(cfg) -> str:
    return next(p["id"] for p in fixture_records(DEMO_B, "person") if p["id"] != me(cfg))


def make(env, text: str = "Send the floor plan", *, due: date | None = TODAY, owners=None, **more) -> str:
    _, cfg, store = env
    data = {
        "text": text,
        "owners": [{"person": o} for o in (owners or [me(cfg)])],
        "due": due.isoformat() if due else None,
        **more,
    }
    with store.transaction() as tx:
        return tx.create("action", data, _TEST).id


def update(env, action: str, changes: dict) -> None:
    store = env[2]
    with store.transaction() as tx:
        tx.update("action", action, changes, _TEST, read_version=tx.get("action", action).version)


def record(env, kind: str, data: dict) -> str:
    with env[2].transaction() as tx:
        return tx.create(kind, data, _TEST).id


def shown(env, now: datetime = NOW, **match):
    ws, cfg, store = env
    return [
        line
        for line in queue(ws, store, cfg, now, side=match.pop("side", None))
        if line.kind == "todo_now" and all(getattr(line, k) == v for k, v in match.items())
    ]


def cant_wait(env, words: str = "I need this today", by: str | None = None, sender: str | None = None) -> dict:
    return {"quote": words, "source": "note", "by": by or (None if sender else other(env[1])), "sender": sender}


# ---- what is due today ----


def test_a_to_do_due_today_is_a_line_of_its_own_with_its_own_words(env):
    due = make(env, "Bring the water softener salt")
    make(env, "Order the paper", due=TODAY + timedelta(days=1))
    make(env, "Print the map", due=TODAY - timedelta(days=1))
    (line,) = shown(env)
    assert (line.key, line.group, line.text, line.actions) == (
        f"todo_now:{due}",
        "risk",
        "Bring the water softener salt",
        [due],
    )
    assert (line.state, line.due, line.count) == ("due", TODAY.isoformat(), 1)


def test_nobody_elses_to_do_none_on_hold_and_none_with_a_day_to_check_has_the_line(env):
    _, cfg, _ = env
    make(env, "Send the drawings", owners=[other(cfg)])
    make(env, "Call the glazier", on_hold={"waiting_for": "the keys", "since": TODAY.isoformat()})
    make(env, "Pay the deposit", due_check=True)
    ended = make(env, "File the permit")
    update(env, ended, {"status": "done", "done_by": [me(cfg)]})
    assert shown(env) == []


def test_a_hold_whose_day_has_come_no_longer_keeps_it_off(env):
    until = (NOW - timedelta(days=1)).isoformat()
    due = make(env, on_hold={"waiting_for": "the keys", "since": "2026-10-01", "until": until})
    assert [line.actions for line in shown(env)] == [[due]]


def test_it_stands_after_what_stops_the_assistant_and_before_reviews_and_suggestions(env):
    ws, cfg, store = env
    make(env)
    kinds = [line.kind for line in queue(ws, store, cfg, NOW, stuck="2026-10-19 08:00")]
    here = kinds.index("todo_now")
    assert kinds.index("stuck") < here
    after = {line.kind for line in queue(ws, store, cfg, NOW) if line.group in ("review", "send")}
    assert after and all(kinds.index(kind) > here for kind in after if kind in kinds)


def test_a_time_of_day_comes_first_and_then_the_oldest(env):
    first = make(env, "Order the paper")
    make(env, "Print the map")
    entry = record(env, "event", {"title": "Site walk", "start": "2026-10-19T21:00:00+00:00"})
    timed = make(env, "Bring the hard hats", due_event=entry)
    lines = shown(env)
    assert [line.actions[0] for line in lines][:2] == [timed, first]
    assert lines[0].at and datetime.fromisoformat(lines[0].at) == datetime(2026, 10, 19, 21, 0, tzinfo=UTC)
    assert lines[1].at is None


def test_more_than_three_are_three_lines_and_one_that_holds_the_rest(env):
    made = [make(env, f"Send plan {n}") for n in range(5)]
    lines = shown(env)
    assert [line.key for line in lines] == [*(f"todo_now:{a}" for a in made[:3]), "todo_now:more"]
    rest = lines[-1]
    assert (rest.count, rest.actions, rest.state) == (2, made[3:], "due")
    assert [(part.key, part.text) for part in rest.parts] == [
        (f"todo_now:{made[3]}", "Send plan 3"),
        (f"todo_now:{made[4]}", "Send plan 4"),
    ]


def test_one_inside_the_line_for_the_rest_can_be_put_off_and_comes_back_with_undo(env):
    ws, cfg, _ = env
    made = [make(env, f"Send plan {n}") for n in range(5)]
    app = create_app(ws, cfg, TOKEN, ui_dist=ws.root / "no-ui", start_worker=False)
    app.state.worker.now = lambda: NOW
    client = TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})
    put = client.post("/api/suggestions/not-now", json={"key": f"todo_now:{made[3]}"})
    assert put.status_code == 200, put.text
    assert [line.actions for line in shown(env)] == [[made[0]], [made[1]], [made[2]], [made[4]]]
    first = client.post("/api/suggestions/not-now", json={"key": f"todo_now:{made[0]}"})
    assert first.status_code == 200 and [line.actions for line in shown(env)] == [[made[1]], [made[2]], [made[4]]]
    assert client.post(f"/api/suggestions/not-now/{put.json()['signal']}/undo").status_code == 200
    assert [line.actions for line in shown(env)] == [[made[1]], [made[2]], [made[3]], [made[4]]]


def test_how_many_stand_on_their_own_is_a_setting(env):
    _, cfg, _ = env
    for n in range(4):
        make(env, f"Send plan {n}")
    cfg.ui.today.due_lines = 1
    assert [line.count for line in shown(env)] == [1, 3]
    cfg.ui.today.due_lines = 4
    assert [line.count for line in shown(env)] == [1, 1, 1, 1]


def test_with_nobody_to_be_there_is_no_line(env):
    _, cfg, _ = env
    make(env, owners=[other(cfg)])
    make(env)
    cfg.workspace.user.person = None
    assert shown(env) == []


def test_reading_only_what_was_held_adds_none(env):
    from engine.today_queue import _lines_of_everything

    ws, cfg, store = env
    make(env)
    assert _lines_of_everything(ws, store, cfg, NOW, None, None, [], None, None, held_only=True) == []


# ---- one line for one thing ----


def test_a_reminder_that_reached_the_person_is_the_one_line_of_its_to_do(env):
    ws, cfg, store = env
    due = make(env, remind_at=(NOW - timedelta(minutes=5)).isoformat())
    about = [line.kind for line in queue(ws, store, cfg, NOW) if due in line.actions]
    assert about in (["reminder"], ["reminder_digest"])


def test_a_reply_owed_has_only_its_own_line(env):
    make(env, "Reply to Dana Lark about the dates", reply_owed=True)
    assert shown(env) == []


def test_a_fact_from_the_same_message_that_reminds_of_the_same_day_is_the_one_line(env):
    ws, cfg, store = env
    source = "SRC-9001"
    make(env, "Pay the Harbor Power bill", source=source, evidence={"source": source, "quote": "due October 19"})
    kept = make(env, "Order the paper", source=source, due=None)
    fact = {
        "text": "The Harbor Power bill is due on October 19",
        "on": TODAY.isoformat(),
        "on_kind": "bill",
        "remind_at": (NOW - timedelta(hours=2)).isoformat(),
        "source": source,
        "evidence": {"source": source, "quote": "due October 19"},
    }
    record(env, "fact", fact)
    kinds = [line.kind for line in queue(ws, store, cfg, NOW)]
    assert "date_reminder" in kinds and shown(env) == []
    assert kept


def test_the_question_whether_it_is_for_a_calendar_entry_is_its_line_until_it_is_answered(env):
    ws, cfg, store = env
    entry = record(env, "event", {"title": "Site walk", "start": "2026-10-19T21:00:00+00:00"})
    due = make(env, "Prepare the site walk", proposed_event=entry)
    assert [line.kind for line in queue(ws, store, cfg, NOW) if due in line.actions] == ["tie"]
    entry_ties.decline(store, cfg, due, NOW)
    assert [line.actions for line in shown(env)] == [[due]]


# ---- Later ----


def later(env, line) -> None:
    _, cfg, store = env
    until = line_ways.back_on(cfg, line, TODAY)
    assert until == TODAY + timedelta(days=1)
    suggestions.snooze(store, cfg, line.key, line.actions, until, NOW, holds=line_ways.holds(line))


def split_lines(env, now: datetime = NOW):
    ws, cfg, store = env
    return [line for line in queue_split(ws, store, cfg, now).shown if line.kind == "todo_now"]


def test_later_takes_the_line_off_until_tomorrow_when_it_is_late_and_the_next_one_takes_its_place(env):
    ws, cfg, store = env
    made = [make(env, f"Send plan {n}") for n in range(4)]
    first = split_lines(env)[0]
    assert "later" in line_ways.ways(first)
    later(env, first)
    assert [line.actions for line in split_lines(env)] == [[a] for a in made[1:]]
    tomorrow = NOW + timedelta(days=1)
    assert split_lines(env, tomorrow) == []
    late = next(line for line in queue(ws, store, cfg, tomorrow) if line.kind == "overdue")
    assert set(made) <= set(late.actions)


def test_later_on_the_line_for_the_rest_puts_off_what_it_held_and_nothing_newer(env):
    made = [make(env, f"Send plan {n}") for n in range(5)]
    later(env, split_lines(env)[-1])
    assert [line.actions for line in split_lines(env)] == [[a] for a in made[:3]]
    newer = make(env, "Send plan 6")
    assert [line.actions for line in split_lines(env)] == [*([a] for a in made[:3]), [newer]]


# ---- the same to-dos everywhere ----


def test_today_the_brief_the_evening_and_the_list_say_the_same_to_dos(env):
    ws, cfg, store = env
    made = {make(env, f"Send plan {n}") for n in range(5)}
    make(env, "Pay the deposit", due_check=True)
    make(env, "Call the glazier", on_hold={"waiting_for": "the keys", "since": TODAY.isoformat()})
    on_today = {a for line in shown(env) for a in line.actions}
    assert on_today == made
    morning = brief_of(ws, store, cfg, NOW, form="morning")
    told = {
        line.link[1] for s in morning.sections for line in s.lines if line.kind == "own_due" and line.state == "today"
    }
    assert told <= made  # the briefing lists the first of them, up to the most a section holds
    evening = brief_of(ws, store, cfg, NOW, form="evening")
    assert {line.link[1] for s in evening.sections for line in s.lines if line.kind == "carried"} <= made
    listed = {
        r.id
        for r in open_actions(store, cfg, TODAY, now=NOW)
        if r.due == TODAY.isoformat()
        and not r.due_check
        and r.on_hold is None
        and me(cfg) in [o.person for o in r.owners]
    }
    assert listed == made


# ---- what somebody says can't wait ----


def test_one_somebody_says_cant_wait_has_the_line_with_who_says_so_and_isnt_counted_for_a_day(env):
    ws, cfg, store = env
    make(env, "Order the paper", due=None)
    urgent = make(env, "Send the signed form", due=None, cant_wait=cant_wait(env))
    (line,) = shown(env)
    assert (line.actions, line.state, line.person, line.due) == ([urgent], "urgent", other(cfg), None)
    undated = [line for line in queue(ws, store, cfg, NOW) if line.kind == "needs_date"]
    assert undated and all(urgent not in line.actions for line in undated)


def test_a_sender_nobody_knows_is_named_as_the_message_writes_them(env):
    make(env, "Send the signed form", due=None, cant_wait=cant_wait(env, sender="Marco Orrin"))
    (line,) = shown(env)
    assert (line.person, line.sender) == (None, "Marco Orrin")


def test_it_goes_when_the_to_do_is_done_gets_a_day_or_is_put_off(env):
    _, cfg, _ = env
    done = make(env, "Send the signed form", due=None, cant_wait=cant_wait(env))
    dated = make(env, "Order the paper", due=None, cant_wait=cant_wait(env))
    off = make(env, "Print the map", due=None, cant_wait=cant_wait(env))
    assert {line.actions[0] for line in split_lines(env)} == {done, dated, off}
    update(env, done, {"status": "done", "done_by": [me(cfg)]})
    update(env, dated, {"due": (TODAY + timedelta(days=4)).isoformat()})
    later(env, next(line for line in split_lines(env) if line.actions == [off]))
    assert split_lines(env) == []


def test_the_three_lines_hold_both_sorts_and_the_line_for_the_rest_says_which(env):
    urgent = make(env, "Send the signed form", due=None, cant_wait=cant_wait(env))
    due = [make(env, f"Send plan {n}") for n in range(4)]
    lines = shown(env)
    assert [line.actions for line in lines] == [[urgent], [due[0]], [due[1]], due[2:]]
    assert lines[-1].state == "due"
    late = make(env, "Print the map", due=None, cant_wait=cant_wait(env))
    assert (shown(env)[-1].state, shown(env)[-1].actions) == ("mixed", [*due[2:], late])


def test_one_nobody_touched_for_weeks_is_asked_about_once(env):
    ws, cfg, store = env
    urgent = make(env, "Send the signed form", due=None, cant_wait=cant_wait(env))
    later_on = NOW + timedelta(days=cfg.ui.today.stale_after_days + 5)
    about = [line.kind for line in queue(ws, store, cfg, later_on) if urgent in line.actions]
    assert about == ["todo_now"]
