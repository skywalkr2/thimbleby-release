"""The morning brief, the evening wrap-up and the Monday briefing (design 6.32), built from the records by rules:
which form is due, each section's lines and their order, an empty section left out, a quiet day, the wrap-up's credit
to whoever did the work, the Monday form with nothing Today already holds repeated, what changed in an invitation, and
the ten sample mornings of the fictional workspaces (`workspaces/*/briefs`). Names, ids and days come from the fixtures
and the settings; times move with the store's own clock."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from engine import brief, open_items, suggestions
from engine.brief_cases import LEFT, load_cases, score
from engine.brief_cases import run as run_case
from engine.followups import put_on_hold
from engine.learn import record
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_A, DEMO_B

# A Monday at 9:00 on the person's clock (UTC here), and the clock of the store.
NOW = datetime(2026, 10, 19, 9, 0, tzinfo=UTC)
TODAY = NOW.date()
_TEST = WriteContext(actor="pm", trust="trusted", op="test.brief")
_RULE = WriteContext(actor="engine", trust="untrusted", op="calendar.keep")
ZONE_UTC = {"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC"}


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> str:
        return self.now.isoformat(timespec="seconds")


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env=ZONE_UTC)
    clock = Clock()
    store = Store(ws.db_path, cfg=cfg, clock=clock)
    yield ws, cfg, store, clock
    store.close()


def me(cfg) -> str:
    return cfg.workspace.user.person


def make(store, kind, ctx=_TEST, **data) -> str:
    with store.transaction() as tx:
        return tx.create(kind, data, ctx).id


def someone(store, name="Quinn Fictional", **more) -> str:
    return make(store, "person", full_name=name, **more)


def own(store, cfg, text, due=None, **more) -> str:
    return make(store, "action", text=text, owners=[{"person": me(cfg)}], due=due, **more)


def update(store, kind, record_id, ctx=_TEST, **changes) -> None:
    with store.transaction() as tx:
        found = tx.get(kind, record_id)
        tx.update(kind, record_id, changes, ctx, read_version=found.version)


def built(env, form=None, now=NOW):
    ws, cfg, store, _ = env
    return brief.build(ws, store, cfg, now, form)


def section(found, key):
    return next((s for s in found.sections if s.key == key), None)


def lines_of(found, key) -> list[brief.Line]:
    s = section(found, key)
    return s.lines if s is not None else []


def with_key(found, prefix) -> list[brief.Line]:
    return [line for s in found.sections for line in s.lines if line.key.startswith(prefix)]


# ---- which form is due ---------------------------------------------------------------------------------------------


def at_clock(offset: int, text: str, minutes: int = 0) -> datetime:
    """The moment `text` (a time of day) falls on the day `offset` days from the Monday, `minutes` later."""
    hour, minute = text.split(":")
    return datetime(TODAY.year, TODAY.month, TODAY.day, int(hour), int(minute), tzinfo=UTC) + timedelta(
        days=offset, minutes=minutes
    )


def test_the_form_due_follows_the_time_of_day_and_the_day_of_the_week(env):
    _, cfg, _, _ = env
    rule = cfg.steward.brief
    assert brief.available(cfg, at_clock(0, "09:00")) == [
        "monday",
        "morning",
    ]  # the weekly day: the week, then the morning
    assert brief.available(cfg, at_clock(1, "09:00"), goals_confirmed=True) == ["morning"]
    assert brief.available(cfg, at_clock(1, rule.morning_from, -1)) == []  # before the morning time there is no brief
    assert brief.available(cfg, at_clock(1, rule.morning_from), goals_confirmed=True) == ["morning"]  # from the minute
    assert brief.available(cfg, at_clock(1, rule.evening_from, -1), goals_confirmed=True) == ["morning"]
    assert brief.available(cfg, at_clock(1, rule.evening_from)) == ["evening"]  # the wrap-up takes the morning's place
    assert brief.available(cfg, at_clock(0, "23:30")) == ["evening"]


def test_the_monday_briefing_is_offered_on_a_later_working_day_until_the_weeks_goals_are_confirmed(env):
    from engine import week_plan

    ws, cfg, store, _ = env
    wednesday = at_clock(2, "09:00")
    assert brief.available(cfg, wednesday) == ["morning", "monday"]  # the first open of the week isn't the first day
    assert built(env, now=wednesday).forms == ["morning", "monday"]
    assert built(env, now=wednesday).form == "morning"
    week_plan.set_goals(store, cfg, ["One", "Two", "Three"], NOW)
    assert built(env, now=wednesday).forms == ["morning"]  # used: nothing more to offer
    assert brief.available(cfg, at_clock(5, "09:00")) == ["morning"]  # a day off isn't a day of the week


def test_the_weekly_day_and_the_times_are_settings(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(
        env={
            **ZONE_UTC,
            "COCKPIT__STEWARD__BRIEF__WEEKLY_DAY": "tuesday",
            "COCKPIT__STEWARD__BRIEF__MORNING_FROM": "08:00",
            "COCKPIT__STEWARD__BRIEF__EVENING_FROM": "16:00",
        }
    )
    assert brief.available(cfg, at_clock(0, "09:00")) == ["morning"]
    assert brief.available(cfg, at_clock(1, "09:00")) == ["monday", "morning"]
    assert brief.available(cfg, at_clock(1, "07:59")) == [] and brief.available(cfg, at_clock(1, "16:00")) == [
        "evening"
    ]


def test_settings_that_make_no_sense_are_refused_with_the_reason(tmp_path):
    from engine.config.loader import ConfigError

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    with pytest.raises(ConfigError, match="evening wrap-up must start after"):
        ws.config(env={"COCKPIT__STEWARD__BRIEF__EVENING_FROM": "05:00"})
    with pytest.raises(ConfigError, match="fewest goals"):
        ws.config(env={"COCKPIT__STEWARD__BRIEF__GOALS_MIN": "6", "COCKPIT__STEWARD__BRIEF__GOALS_MAX": "4"})
    with pytest.raises(ConfigError, match="time of day"):
        ws.config(env={"COCKPIT__STEWARD__BRIEF__MORNING_FROM": "morning"})


def test_nothing_is_due_when_the_brief_is_turned_off(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={**ZONE_UTC, "COCKPIT__STEWARD__BRIEF__ENABLED": "false"})
    store = Store(ws.db_path, cfg=cfg)
    try:
        found = brief.build(ws, store, cfg, NOW)
        assert (found.form, found.forms, found.sections) == (None, [], [])
    finally:
        store.close()


def test_a_form_can_be_asked_for_at_any_time_and_an_unknown_one_is_refused(env):
    found = built(env, "evening", at_clock(1, "04:00"))
    assert found.form == "evening" and found.forms == [
        "evening"
    ]  # asked for, though none is due at four in the morning
    ws, cfg, store, _ = env
    with pytest.raises(ValueError, match="no"):
        brief.build(ws, store, cfg, NOW, "noon")


# ---- the morning brief ---------------------------------------------------------------------------------------------


def test_a_day_with_nothing_to_say_is_quiet_and_has_no_sections(tmp_path):
    ws = init_workspace(tmp_path / "ws", git=False)
    cfg = ws.config(env=ZONE_UTC)
    store = Store(ws.db_path, cfg=cfg)
    try:
        found = brief.build(ws, store, cfg, NOW + timedelta(days=1), "morning")
        assert found.form == "morning" and found.quiet and found.sections == []
    finally:
        store.close()


def put_off_line(store, cfg, action: str) -> None:
    """Not now on the line Today has for a to-do due today: the brief then lists it."""
    suggestions.snooze(store, cfg, f"todo_now:{action}", [action], NOW.date() + timedelta(days=1), NOW)


def test_the_sections_come_today_changed_risk_then_yes_and_an_empty_one_is_left_out(env):
    ws, cfg, store, _ = env
    # What the fixtures hold waits for the person's yes, and Today has its line, so the brief counts it; a to-do due
    # today whose line was put off has none, so it is listed.
    put_off_line(store, cfg, own(store, cfg, "Send the estimate", due=day(0)))
    found = built(env, "morning")
    assert [s.key for s in found.sections] == ["today", "risk"] and not found.quiet
    assert all(s.lines for s in found.sections)
    assert "need" in {line.change for line in lines_of(found, "today")}


def test_the_brief_never_repeats_a_line_Today_has_and_counts_it_with_a_link_to_the_line(env):
    """What is on Today is counted ("2 things need you, 1 clash today") and links to its first line; the lines
    themselves are not listed again, whichever section they would have been in."""
    from engine.today_queue import queue

    ws, cfg, store, _ = env
    for title, start, end in (("Call with the printer", "10:00", "11:00"), ("Dentist", "10:30", "11:30")):
        make(
            store,
            "event",
            trust="trusted",
            title=title,
            start=f"{day(0)}T{start}:00+00:00",
            end=f"{day(0)}T{end}:00+00:00",
        )
    found = built(env, "morning")
    on_today = {q.key: q for q in queue(ws, store, cfg, NOW)}
    counts = {line.change: line for line in lines_of(found, "today")}
    needing = [q for q in on_today.values() if q.kind in brief.YES_KINDS]
    assert counts["need"].count == len(needing) and counts["need"].queue in on_today
    assert on_today[counts["need"].queue].kind in brief.YES_KINDS
    assert counts["clash"].count == 1 and on_today[counts["clash"].queue].kind == "clash"
    # Nothing a count stands for is listed: no yes line, no clash line, whose Today line is shown.
    listed = {line.queue for s in found.sections for line in s.lines if line.kind != "on_today" and line.queue}
    assert not listed & set(on_today), "a line of Today is never in the brief as well"
    assert not [line for s in found.sections for line in s.lines if line.kind in ("clash", "owed_late")]
    assert all(line.change != "decision" for line in lines_of(found, "yes"))


def test_a_late_promise_whose_line_is_one_that_needs_the_person_is_counted_once(env):
    ws, cfg, store, _ = env
    owner = someone(store, "Dev Fictional")
    make(store, "action", text="Send the measurements", owners=[{"person": owner}], due=day(-1), promised_to=[me(cfg)])
    counts = {line.change: line for line in lines_of(built(env, "morning"), "today")}
    assert "late" not in counts or counts["late"].queue != counts["need"].queue


def test_a_to_do_that_is_late_and_has_its_line_on_today_is_counted_as_late_not_listed(env):
    ws, cfg, store, _ = env
    late = own(store, cfg, "Return the signed form", due=day(-3))
    found = built(env, "morning")
    counts = {line.change: line for line in lines_of(found, "today")}
    assert counts["late"].queue == "overdue" and counts["late"].count >= 1
    assert late not in {line.link[1] for line in lines_of(found, "risk") if line.link}


def test_the_persons_own_to_do_due_today_is_counted_under_its_line_on_today(env):
    from engine.today_queue import queue

    ws, cfg, store, _ = env
    to = someone(store)
    today_id = own(store, cfg, "Send the estimate", due=day(0), promised_to=[to])
    late_id = own(store, cfg, "Return the signed form", due=day(-3))
    later_id = own(store, cfg, "Plan the review", due=day(2))
    done_id = own(store, cfg, "Send the invoice", due=day(0), status="done", done_by=[me(cfg)])
    held_id = own(store, cfg, "Wait for the quote", due=day(0))
    put_on_hold(store, held_id, "the quote", now=NOW)
    found = built(env, "morning")
    made = {today_id, late_id, later_id, done_id, held_id}
    # Each has its line on Today (its own, or the overdue line), so the brief counts them and lists none of them again.
    assert not [line for line in lines_of(found, "risk") if line.kind == "own_due" and line.link[1] in made]
    due = next(line for line in lines_of(found, "today") if line.change == "due")
    on_today = {q.key: q for q in queue(ws, store, cfg, NOW)}
    ours = [a for q in on_today.values() if q.kind == "todo_now" for a in q.actions]
    assert today_id in ours and due.count == len(ours) and on_today[due.queue].kind == "todo_now"
    assert later_id not in ours and done_id not in ours and held_id not in ours
    late = next(line for line in lines_of(found, "today") if line.change == "late")
    assert (
        late.queue == "overdue" and late_id in next(q for q in queue(ws, store, cfg, NOW) if q.key == "overdue").actions
    )


def test_the_time_of_the_meeting_a_promise_is_due_at_says_when_it_bites(env):
    ws, cfg, store, _ = env
    meeting = make(store, "event", trust="trusted", title="Print review", start=f"{day(0)}T12:00:00+00:00")
    action = own(store, cfg, "Send the estimate", due=day(0), due_event=meeting)
    put_off_line(store, cfg, action)
    line = next(x for x in lines_of(built(env, "morning"), "risk") if x.link == ("action", action))
    assert line.at == "12:00"


def test_what_someone_owes_the_person_and_is_late_is_counted_under_the_line_Today_has_for_it(env):
    ws, cfg, store, _ = env
    owner = someone(store, "Dev Fictional")
    make(store, "action", text="Send the measurements", owners=[{"person": owner}], due=day(-1), promised_to=[me(cfg)])
    found = built(env, "morning")
    assert not [x for x in lines_of(found, "risk") if x.kind == "owed_late"], "its Today line is not repeated"
    counted = [
        x for x in lines_of(found, "today") if x.queue and x.queue.split(":")[0] in ("promise", "nudge", "escalate")
    ]
    assert counted, "it is counted and links to that line"


def test_meetings_that_overlap_today_are_one_clash_counted_with_a_link_to_its_line(env):
    ws, cfg, store, _ = env
    first = make(
        store,
        "event",
        trust="trusted",
        title="Call with the printer",
        start=f"{day(0)}T10:00:00+00:00",
        end=f"{day(0)}T11:00:00+00:00",
    )
    second = make(
        store,
        "event",
        trust="trusted",
        title="Dentist",
        start=f"{day(0)}T10:30:00+00:00",
        end=f"{day(0)}T11:30:00+00:00",
    )
    other_day = make(
        store,
        "event",
        trust="trusted",
        title="Tomorrow",
        start=f"{day(1)}T10:30:00+00:00",
        end=f"{day(1)}T11:30:00+00:00",
    )
    found = built(env, "morning")
    (clash,) = [x for x in lines_of(found, "today") if x.change == "clash"]
    assert clash.count == 1 and clash.queue.startswith("clash:")
    assert not [x for x in lines_of(found, "risk") if x.kind == "clash"], "the clash is on Today, so it is not listed"
    assert first and second and other_day


def test_a_clash_the_person_said_is_fine_is_in_no_section_of_the_brief(env):
    ws, cfg, store, _ = env
    for title, start, end in (("Call with the printer", "10:00", "11:00"), ("Dentist", "10:30", "11:30")):
        make(
            store,
            "event",
            trust="trusted",
            title=title,
            start=f"{day(0)}T{start}:00+00:00",
            end=f"{day(0)}T{end}:00+00:00",
        )
    (clash,) = [x for x in lines_of(built(env, "morning"), "today") if x.change == "clash"]
    note = json.dumps({"kind": "clash", "subject": clash.queue, "change": "fine"})
    with store.transaction() as tx:
        record(tx, cfg, {"kind": "suggestion_dismissed", "note": note, "at": NOW.isoformat()}, _TEST, NOW)
    found = built(env, "morning")
    shown = [x for s in found.sections for x in s.lines if x.kind == "clash" or x.change == "clash"]
    assert not shown, "a settled clash stays settled in the brief"


def test_what_waits_for_the_persons_yes_is_one_count_that_opens_the_first_of_its_lines_on_today(env):
    ws, cfg, store, _ = env
    from engine.today_queue import queue

    wanted = {q.key: q for q in queue(ws, store, cfg, NOW) if q.kind in brief.YES_KINDS}
    assert wanted, "the fixtures hold a decision for the person"
    found = built(env, "morning")
    (need,) = [x for x in lines_of(found, "today") if x.change == "need"]
    assert need.kind == "on_today" and need.count == len(wanted) and need.queue in wanted
    assert not [x for x in lines_of(found, "yes") if x.change in brief.YES_KINDS], "none of them is listed again"


def test_a_section_shows_at_most_the_configured_lines_and_says_how_many_more(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={**ZONE_UTC, "COCKPIT__STEWARD__BRIEF__MAX_LINES": "2"})
    store = Store(ws.db_path, cfg=cfg)
    try:
        for n in range(5):
            put_off_line(store, cfg, own(store, cfg, f"Finish part {n}", due=day(0)))
        found = brief.build(ws, store, cfg, NOW, "morning")
        risk = section(found, "risk")
        every = ws.config(env={**ZONE_UTC, "COCKPIT__STEWARD__BRIEF__MAX_LINES": "20"})
        total = len(section(brief.build(ws, store, every, NOW, "morning"), "risk").lines)
        assert total >= 5 and len(risk.lines) == 2 and risk.more == total - 2
    finally:
        store.close()


def test_no_line_of_any_form_reports_status_or_progress(env):
    ws, cfg, store, _ = env
    own(store, cfg, "Already finished", due=day(0), status="done", done_by=[me(cfg)])
    own(store, cfg, "Send the estimate", due=day(0))
    kinds = {line.kind for form in brief.FORMS for s in built(env, form).sections for line in s.lines}
    assert kinds <= {
        "closed",
        "moved",
        "news",
        "invitation",
        "own_due",
        "owed_late",
        "clash",
        "on_today",
        "yes",
        "done",
        "carried",
        "carried_late",
        "waiting",
        "waiting_answer",
        "week_promise",
        "send_question",
        "chase_answer",
        "decision",
    }
    # Nothing that counts how much is done: no line of the morning is about the finished to-do.
    assert not [x for x in built(env, "morning").sections for line in x.lines if line.text == "Already finished"]


# ---- what changed overnight ----------------------------------------------------------------------------------------


@pytest.fixture
def la_env(tmp_path):
    """The workspace on a clock in Los Angeles, with the store's own clock to set: the three of them the way the
    since-yesterday tests make them. Yields the workspace, settings, store and clock."""
    from tests.test_since_yesterday import ENV

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env=ENV)
    clock = Clock()
    store = Store(ws.db_path, cfg=cfg, clock=clock)
    yield ws, cfg, store, clock
    store.close()


def news_of(env, action: dict, at: datetime, *, heard: str, author: str | None = None, by_you: bool = False, key="n"):
    """Apply what a message said about an action (news, which applies on its own) at a moment."""
    from tests.test_since_yesterday import apply_at

    ws, cfg, store, clock = env
    clock.now = at
    op = {"op": "action.news", "id": action["id"], "text": heard, "evidence": {"quote": heard}}
    return apply_at((ws, cfg, store), [op], at, quote_in=f"{heard}.", author=author, by_you=by_you, key=key)


def test_part_of_a_to_do_that_came_is_told_as_a_part_and_never_as_words_that_stand_alone(la_env):
    """What was delivered is the name of a thing ("The cover sheet"): the line says it is a part, so the screens word it
    as one, while what was heard about a to-do stays the news it is."""
    from tests.test_since_yesterday import ADDED_AT, CLOSED_AT, FLOOR_QUOTE, SENDER, THEIRS, add_op, apply_at
    from tests.test_since_yesterday import NOW as LA_NOW

    ws, cfg, store, clock = la_env
    clock.now = ADDED_AT
    made = apply_at((ws, cfg, store), [add_op()], ADDED_AT, quote_in=f"{FLOOR_QUOTE}.", key="added")
    floor = store.read().get("changeset", made).data["ops"][0]["records"][0]["id"]
    news_of(la_env, THEIRS, CLOSED_AT, heard="The first copy would not open", author=SENDER["full_name"])
    clock.now = CLOSED_AT + timedelta(minutes=5)
    quote = "I sent the cover sheet of the floor plan. The drawing is with the printer"
    left = "Send the drawing of the floor plan to the venue"
    op = {"op": "action.part", "id": floor, "delivered": "The cover sheet", "left": left, "evidence": {"quote": quote}}
    apply_at((ws, cfg, store), [op], clock.now, quote_in=f"{quote}.", key="part")
    changed = lines_of(brief.build(ws, store, cfg, LA_NOW, "morning"), "changed")
    told = [(x.kind, x.state, x.text, x.detail) for x in changed]
    assert ("news", "part", left, "The cover sheet") in told
    assert ("news", None, THEIRS["text"], "The first copy would not open") in told


def test_what_someone_else_did_to_the_persons_things_overnight_is_listed_newest_first_with_who(la_env):
    from tests.test_since_yesterday import (
        ADDED_AT,
        CLOSED_AT,
        FLOOR_QUOTE,
        MINE,
        MOVED_AT,
        SENDER,
        THEIRS,
        add_op,
        apply_at,
    )
    from tests.test_since_yesterday import NOW as LA_NOW

    ws, cfg, store, clock = la_env
    clock.now = ADDED_AT
    apply_at((ws, cfg, store), [add_op()], ADDED_AT, quote_in=f"Hello. {FLOOR_QUOTE}. Thanks.", key="added")
    news_of(la_env, THEIRS, CLOSED_AT, heard="The first copy would not open", author=SENDER["full_name"])
    clock.now = MOVED_AT
    update(store, "action", MINE["id"], _RULE, due="2026-10-30")  # the meeting it was due at moved, and it followed
    found = brief.build(ws, store, cfg, LA_NOW, "morning")
    changed = lines_of(found, "changed")
    # Something new is not a change to what the person already had; news and a date that followed its meeting are.
    assert [(x.kind, x.text) for x in changed] == [("moved", MINE["text"]), ("news", THEIRS["text"])]
    moved, news = changed
    assert (moved.change, moved.day, moved.person_name) == ("meeting", "2026-10-30", None)
    assert (news.person_name, news.person, news.detail) == (
        SENDER["full_name"],
        SENDER["id"],
        "The first copy would not open",
    )
    assert moved.link == ("action", MINE["id"]) and news.link == ("action", THEIRS["id"])
    assert [s.key for s in found.sections if s.key in ("today", "changed")][-1] == "changed"


def test_a_line_about_a_to_do_closed_since_is_marked_and_takes_no_room_from_the_open_ones(la_env):
    from tests.test_since_yesterday import CLOSED_AT, MINE, MOVED_AT, SENDER, THEIRS
    from tests.test_since_yesterday import NOW as LA_NOW

    ws, cfg, store, clock = la_env
    news_of(la_env, THEIRS, CLOSED_AT, heard="The first copy would not open", author=SENDER["full_name"])
    clock.now = MOVED_AT
    update(store, "action", MINE["id"], _RULE, due="2026-10-30")
    before = brief.build(ws, store, cfg, LA_NOW, "morning")
    assert [x.closed for x in lines_of(before, "changed")] == [False, False]
    clock.now = LA_NOW
    update(store, "action", MINE["id"], status="done")
    found = brief.build(ws, store, cfg, LA_NOW, "morning")
    assert [(x.kind, x.closed) for x in lines_of(found, "changed")] == [("moved", True), ("news", False)]
    assert found.revision != before.revision, "what the brief says changed"


def test_a_section_counts_its_open_lines_alone_and_a_close_by_someone_is_never_marked(env):
    ws, cfg, store, _ = env
    c = brief._Day(ws, store, cfg, NOW)
    done = own(store, cfg, "Return the old router", status="done")
    dropped = own(store, cfg, "Book the second van", status="dropped", dropped_reason="Not needed")
    still = own(store, cfg, "Send the sizes")
    lines = [
        brief.Line("a", "news", link=("action", done)),
        brief.Line("b", "news", link=("action", still)),
        brief.Line("c", "requested_action", link=("event", "EVT-1"), todo=dropped),
        brief.Line("d", "closed", link=("action", done)),
        brief.Line("e", "moved", link=("action", still)),
    ]
    brief._mark_closed(c, lines)
    assert [x.key for x in lines if x.closed] == ["a", "c"]
    most = cfg.steward.brief.model_copy(update={"max_lines": 2})
    made = brief._cap(c, lines, "changed", most)
    assert ([x.key for x in made.lines], made.more) == (["a", "b", "c", "d"], 1)


def test_what_the_person_did_themselves_is_not_a_change(la_env):
    from tests.test_since_yesterday import CLOSED_AT, ME, THEIRS
    from tests.test_since_yesterday import NOW as LA_NOW

    ws, cfg, store, _ = la_env
    news_of(la_env, THEIRS, CLOSED_AT, heard="It is on its way", author=ME["full_name"], by_you=True)
    assert lines_of(brief.build(ws, store, cfg, LA_NOW, "morning"), "changed") == []


def test_a_close_a_rule_made_is_a_change_overnight(tmp_path):
    from tests.test_silent_closes import closed_by_a_rule

    ws, cfg, store, request = closed_by_a_rule(tmp_path)
    try:
        created = datetime.fromisoformat(str(store.read().get("request", request).data["created_at"]))
        cfg = ws.config(env=ZONE_UTC)
        found = brief.build(ws, store, cfg, created + timedelta(hours=1), "morning")
        closed = [x for x in lines_of(found, "changed") if x.kind == "closed"]
        assert len(closed) == 1 and closed[0].text
    finally:
        store.close()


def test_only_what_changed_since_the_evening_before_is_overnight(la_env):
    from tests.test_since_yesterday import MINE, SENDER, THEIRS
    from tests.test_since_yesterday import NOW as LA_NOW

    ws, cfg, store, _ = la_env
    tuesday = LA_NOW + timedelta(days=1)
    start = brief.overnight_start(cfg, tuesday).astimezone(UTC)
    assert start == datetime(2026, 10, 20, 1, 0, tzinfo=UTC)  # Monday 18:00 on the person's clock
    news_of(la_env, THEIRS, start - timedelta(minutes=1), heard="Not overnight", author=SENDER["full_name"], key="a")
    assert lines_of(brief.build(ws, store, cfg, tuesday, "morning"), "changed") == []
    news_of(la_env, MINE, start + timedelta(minutes=1), heard="Overnight", author=SENDER["full_name"], key="b")
    assert [x.text for x in lines_of(brief.build(ws, store, cfg, tuesday, "morning"), "changed")] == [MINE["text"]]


def test_overnight_on_the_first_working_day_starts_on_the_last_working_evening_before(env):
    _, cfg, _, _ = env
    start = brief.overnight_start(cfg, NOW)  # a Monday: back over the weekend to Friday evening
    assert start == datetime(2026, 10, 16, 18, 0, tzinfo=UTC)
    assert brief.overnight_start(cfg, NOW + timedelta(days=2)) == datetime(2026, 10, 20, 18, 0, tzinfo=UTC)


def an_invitation(store, clock, when, title, start, **more) -> str:
    clock.now = when
    organizer = {"address": "organizer@example.com", "name": "Quinn Fictional"}
    return make(
        store,
        "event",
        _RULE,
        title=title,
        start=start,
        end=more.pop("end", None),
        invitation=True,
        organizer=organizer,
        source="SRC-0",
        key=f"key-{title}",
        **more,
    )


def test_what_changed_in_an_invitation_overnight_is_a_line_for_each_change_that_matters(env):
    ws, cfg, store, clock = env
    before = NOW - timedelta(days=4)  # the Thursday before
    overnight = NOW - timedelta(hours=12)  # Sunday evening, after Friday evening
    new = an_invitation(
        store, clock, overnight, "Client review", f"{day(0)}T15:00:00+00:00", end=f"{day(0)}T16:00:00+00:00"
    )
    moved = an_invitation(
        store, clock, before, "Print call", f"{day(0)}T14:00:00+00:00", end=f"{day(0)}T15:00:00+00:00"
    )
    called_off = an_invitation(
        store, clock, before, "Workshop", f"{day(2)}T10:00:00+00:00", end=f"{day(2)}T11:00:00+00:00"
    )
    replies = an_invitation(
        store, clock, before, "Planning", f"{day(1)}T10:00:00+00:00", end=f"{day(1)}T11:00:00+00:00"
    )
    past = an_invitation(store, clock, before, "Last week's call", f"{day(-3)}T10:00:00+00:00")
    clock.now = overnight
    update(store, "event", moved, _RULE, start=f"{day(3)}T10:00:00+00:00", end=f"{day(3)}T11:00:00+00:00")
    update(store, "event", called_off, _RULE, cancelled=True)
    update(
        store, "event", replies, _RULE, attendees=[{"address": "a@example.com", "name": "A", "response": "accepted"}]
    )
    update(store, "event", past, _RULE, start=f"{day(-2)}T10:00:00+00:00")
    found = built(env, "morning")
    changed = lines_of(found, "changed")
    by_event = {line.link[1]: line for line in changed if line.kind == "invitation"}
    assert set(by_event) == {new, moved, called_off}  # a reply, and a meeting already past, are not news
    assert (by_event[new].change, by_event[new].text, by_event[new].person_name) == (
        "new",
        "Client review",
        "Quinn Fictional",
    )
    assert (by_event[new].day, by_event[new].at) == (day(0), "15:00")
    line = by_event[moved]
    assert (line.change, line.from_day, line.from_at, line.day, line.at) == ("moved", day(0), "14:00", day(3), "10:00")
    assert by_event[called_off].change == "cancelled" and by_event[called_off].day == day(2)
    assert replies not in by_event and past not in by_event


def test_an_invitation_changed_before_the_evening_or_not_an_invitation_is_not_overnight_news(env):
    ws, cfg, store, clock = env
    old = an_invitation(store, clock, NOW - timedelta(days=5), "Old call", f"{day(1)}T10:00:00+00:00")
    clock.now = NOW - timedelta(days=4)
    update(store, "event", old, _RULE, cancelled=True)
    clock.now = NOW - timedelta(hours=6)
    plain = make(
        store,
        "event",
        _RULE,
        title="Own entry",
        start=f"{day(1)}T10:00:00+00:00",
        invitation=False,
        key="own-k",
        source="SRC-0",
    )
    update(store, "event", plain, _RULE, cancelled=True)
    assert [x for x in lines_of(built(env, "morning"), "changed") if x.kind == "invitation"] == []


# ---- dates inside mail and bookings, and meetings named in words ---------------------------------------------------


def dated(store, text, offset, kind="deadline", **more) -> str:
    return make(store, "fact", text=text, on=day(offset), on_kind=kind, **more)


def risk_of(env, kind, now=NOW):
    return [x for x in lines_of(built(env, "morning", now), "risk") if x.kind == kind]


def test_a_deadline_renewal_or_expiry_within_the_window_is_an_at_risk_line_soonest_first(env):
    _, cfg, store, _ = env
    later = dated(store, "The pass runs out", 3, "expiry")
    today = dated(store, "The room can be cancelled free until noon", 0)
    soon = dated(store, "The studio letter says Friday is the last day to cancel", 2, "renewal")
    dated(store, "The warranty ends", 1, "warranty")
    dated(store, "The invoice is due", 1, "bill")
    dated(store, "Too far ahead", cfg.steward.brief.dated_risk_days + 1)
    dated(store, "Already past", -1)
    found = risk_of(env, "dated")
    assert [(x.link[1], x.change, x.days, x.day) for x in found] == [
        (today, "deadline", 0, day(0)),
        (soon, "renewal", 2, day(2)),
        (later, "expiry", 3, day(3)),
    ]
    assert found[1].text == "The studio letter says Friday is the last day to cancel" and found[1].link[0] == "fact"


def test_a_dated_fact_a_newer_one_replaced_is_left_out_and_the_window_can_be_closed(env):
    _, cfg, store, _ = env
    old = dated(store, "Cancel by Friday", 2, "renewal")
    new = dated(store, "Cancel by Monday instead", 5, "renewal", supersedes=old)
    assert risk_of(env, "dated") == []  # the replacement is beyond the window; the replaced one is not shown
    cfg.steward.brief.dated_risk_days = 6
    assert [x.link[1] for x in risk_of(env, "dated")] == [new]
    cfg.steward.brief.dated_risk_days = 0
    assert risk_of(env, "dated") == []


def an_owed_promise(store, cfg, who, text="Send the third drawing", quote=None, **more) -> str:
    fields = {"text": text, "owners": [{"person": who}], "promised_to": [me(cfg)], **more}
    if quote:
        fields["evidence"] = {"source": "note", "quote": quote}
    return make(store, "action", **fields)


def a_meeting(store, title, hour, **more) -> str:
    start = datetime(TODAY.year, TODAY.month, TODAY.day, hour, 0, tzinfo=UTC)
    return make(
        store, "event", title=title, start=start.isoformat(), end=(start + timedelta(hours=1)).isoformat(), **more
    )


def test_a_promise_to_the_person_whose_words_name_a_meeting_today_is_at_risk_at_that_meeting(env):
    _, cfg, store, _ = env
    mira = someone(store, "Mira Fictional")
    review = a_meeting(store, "Design review", 14)
    third = an_owed_promise(store, cfg, mira, quote="I will send the third drawing before the design review")
    by_words = an_owed_promise(store, cfg, mira, text="Send the notes for the Design review")
    by_due_words = an_owed_promise(store, cfg, mira, text="Send the quote", due_words="before the design review")
    an_owed_promise(store, cfg, mira, text="Send the invoice", quote="I will send the invoice on Friday")
    found = {x.link[1]: x for x in risk_of(env, "meeting_wait")}
    assert set(found) == {third, by_words, by_due_words}
    line = found[third]
    assert (line.text, line.person, line.other, line.day, line.at) == (
        "Send the third drawing",
        mira,
        "Design review",
        day(0),
        "14:00",
    )
    assert review and line.person_name == "Mira Fictional"


def test_a_meeting_named_in_words_is_left_out_when_it_is_over_called_off_all_day_ambiguous_or_already_linked(env):
    _, cfg, store, _ = env
    mira = someone(store, "Mira Fictional")
    morning = a_meeting(store, "Early review", 7)  # over at 9:00 on the clock of the brief
    a_meeting(store, "Called off review", 15, cancelled=True)
    make(store, "event", title="Offsite day", start=day(0), end=day(1))
    a_meeting(store, "Budget review", 13)
    a_meeting(store, "Team lunch", 16)  # the words name both, so they don't say which one is meant
    for words in ("Early review", "Called off review", "Offsite day", "Budget review and the Team lunch"):
        an_owed_promise(store, cfg, mira, text=f"Send the notes for {words}")
    linked = an_owed_promise(store, cfg, mira, text="Send the plan for the Lunch talk")
    lunch = a_meeting(store, "Lunch talk", 12)
    update(store, "action", linked, due_event=lunch)
    # A to-do of the person's own is not a promise to them, and one on hold is not listed.
    own(store, cfg, "Prepare the Lunch talk")
    clock = datetime(TODAY.year, TODAY.month, TODAY.day, 9, 0, tzinfo=UTC)
    assert morning and risk_of(env, "meeting_wait", clock) == []


def test_a_meeting_wait_comes_before_clashes_and_a_dated_fact_last(env):
    _, cfg, store, _ = env
    mira = someone(store, "Mira Fictional")
    a_meeting(store, "Design review", 14)
    an_owed_promise(store, cfg, mira, text="Send the notes for the Design review")
    dated(store, "Cancel by Friday", 2, "renewal")
    kinds = [x.kind for x in lines_of(built(env, "morning"), "risk")]
    assert kinds == ["meeting_wait", "dated"]


# ---- the evening wrap-up -------------------------------------------------------------------------------------------

EVENING = datetime(2026, 10, 19, 18, 0, tzinfo=UTC)


def at(clock, when) -> None:
    clock.now = when


def test_done_today_is_credited_to_whoever_did_the_work(env):
    ws, cfg, store, clock = env
    other = someone(store, "Dev Fictional")
    mine = own(store, cfg, "Send the proposal", due=day(0))
    theirs = make(
        store, "action", text="Send the illustrations", owners=[{"person": other}], promised_to=[me(cfg)], due=day(0)
    )
    yesterdays = own(store, cfg, "Send the invoice", due=day(-1))
    unrelated = make(store, "action", text="Tidy their files", owners=[{"person": other}])
    at(clock, NOW - timedelta(days=1))
    update(store, "action", yesterdays, status="done", done_by=[me(cfg)])
    at(clock, NOW + timedelta(hours=3))
    update(store, "action", mine, status="done", done_by=[me(cfg)])
    at(clock, NOW + timedelta(hours=5))
    update(store, "action", theirs, status="done", done_by=[other], reported_by=other)
    update(store, "action", unrelated, status="done", done_by=[other])
    found = built(env, "evening", EVENING)
    done = lines_of(found, "done")
    assert [x.link[1] for x in done] == [mine, theirs]  # in the order the work was done, today's alone
    assert (done[0].you, done[0].person_name) == (True, None)
    assert (done[1].you, done[1].person, done[1].person_name) == (False, other, "Dev Fictional")
    assert yesterdays not in {x.link[1] for x in done} and unrelated not in {x.link[1] for x in done}


def test_the_moved_section_lists_only_what_was_moved_to_a_later_day_and_what_is_still_open_has_its_own(env):
    ws, cfg, store, clock = env
    shifted = own(store, cfg, "Edit the website", due=day(0))
    pulled_in = own(store, cfg, "Book the venue", due=day(4))
    still = own(store, cfg, "Print the estimate", due=day(0))
    later = own(store, cfg, "Plan the review", due=day(3))
    at(clock, NOW + timedelta(hours=2))
    update(store, "action", shifted, due=day(1))
    update(store, "action", pulled_in, due=day(2))  # earlier than it was: not put off
    found = built(env, "evening", EVENING)
    moved = {x.link[1]: x for x in lines_of(found, "moved")}
    assert set(moved) == {shifted}, "only what was put off to a later day is under Moved"
    assert moved[shifted].kind == "moved_ahead" and moved[shifted].day == day(1)
    carried = {x.link[1]: x for x in lines_of(found, "carried") if x.kind != "carried_late"}
    assert set(carried) == {still}, "what is due today and still open is its own section"
    assert carried[still].kind == "carried" and carried[still].day == day(0)
    assert later not in moved and later not in carried
    assert not found.quiet


def test_the_persons_own_overdue_todos_are_one_counted_line_and_never_nothing_carries_over(tmp_path):
    ws = init_workspace(tmp_path / "ws", git=False, you="Sam Fictional")
    cfg = ws.config(env=ZONE_UTC)
    clock = Clock()
    store = Store(ws.db_path, cfg=cfg, clock=clock)
    try:
        other = someone(store, "Dev Fictional")
        own(store, cfg, "Send the invoice", due=day(-1))
        own(store, cfg, "Book the van", due=day(-9))
        own(store, cfg, "Plan the review", due=day(3))
        make(store, "action", text="Tidy their files", owners=[{"person": other}], due=day(-4))
        held = own(store, cfg, "Order the frames", due=day(-2))
        update(store, "action", held, on_hold={"waiting_for": "the framer's price", "since": day(-1)})
        found = brief.build(ws, store, cfg, EVENING, "evening")
        (line,) = lines_of(found, "carried")
        assert (line.kind, line.count, line.person, line.link) == ("carried_late", 2, me(cfg), None)
        assert not found.quiet
        # The count is the to-dos list's own: the rows of the person's it marks overdue.
        rows = open_items.open_actions(store, cfg, EVENING.date(), now=EVENING)
        assert line.count == len([r for r in rows if r.state == "overdue" and me(cfg) in {o.person for o in r.owners}])
    finally:
        store.close()


def test_the_overdue_count_is_shown_whatever_the_most_a_section_lists_and_follows_the_side(env):
    ws, cfg, store, clock = env
    for n in range(cfg.steward.brief.max_lines + 2):
        own(store, cfg, f"Print estimate {n}", due=day(0))
    own(store, cfg, "Send the invoice", due=day(-1))
    lines = lines_of(built(env, "evening", EVENING), "carried")
    assert lines[-1].kind == "carried_late" and lines[-1].count >= 1
    # A side that none of them is on has nothing to count.
    named = store.read().list("project")[0].id
    scoped = brief.build(ws, store, cfg, EVENING, "evening", named)
    assert not [x for x in lines_of(scoped, "carried") if x.kind == "carried_late"]


def test_who_still_owes_the_person_and_which_answers_are_awaited_are_waited_on(env):
    ws, cfg, store, clock = env
    other = someone(store, "Dev Fictional")
    owed = make(
        store,
        "action",
        text="Send the third illustration",
        owners=[{"person": other}],
        promised_to=[me(cfg)],
        due=day(2),
    )
    asked = make(
        store,
        "question",
        to=other,
        title="Does the quote include travel?",
        status="sent",
        sent_at=(NOW - timedelta(days=3)).isoformat(),
    )
    found = built(env, "evening", EVENING)
    waiting = {x.link[1]: x for x in lines_of(found, "waiting")}
    assert (waiting[owed].kind, waiting[owed].person_name, waiting[owed].day) == ("waiting", "Dev Fictional", day(2))
    assert (waiting[asked].kind, waiting[asked].days) == ("waiting_answer", 3)


def test_a_wrap_up_with_nothing_moved_and_nobody_waited_on_is_quiet_though_work_was_done(tmp_path):
    ws = init_workspace(tmp_path / "ws", git=False, you="Sam Fictional")
    cfg = ws.config(env=ZONE_UTC)
    clock = Clock()
    store = Store(ws.db_path, cfg=cfg, clock=clock)
    try:
        assert brief.build(ws, store, cfg, EVENING, "evening").quiet  # nothing at all
        action = own(store, cfg, "Send the report", due=day(0))
        clock.now = NOW + timedelta(hours=4)
        update(store, "action", action, status="done", done_by=[me(cfg)])
        found = brief.build(ws, store, cfg, EVENING, "evening")
        assert found.quiet and [s.key for s in found.sections] == ["done"]
    finally:
        store.close()


# ---- the Monday briefing -------------------------------------------------------------------------------------------


def watched(store, name="Oren Fictional") -> str:
    """Someone the person only watches: what they promise is not a line on Today, so the briefing holds it."""
    return someone(store, name, stance="watch")


def test_the_monday_briefing_builds_no_rule_made_this_week_sections_the_week_ahead_card_is_its_place(env):
    ws, cfg, store, clock = env
    own(store, cfg, "Draft the proposal", due=day(2))
    found = built(env, "monday")
    assert found.form == "monday" and found.sections == [] and found.on_today == 0 and not found.quiet
    assert found.goals is not None  # the goals and the message stay; what happens in the week is the week ahead


def test_no_rule_proposes_goals_from_what_is_due_the_assistants_offer_does(env):
    """What matters in a week is the assistant's reading (`tests/test_week_goals.py`): with items due and no offer made
    yet the briefing proposes nothing, and says an offer can be asked for."""
    ws, cfg, store, clock = env
    for n in range(7):
        own(store, cfg, f"Finish part {n}", due=day(1 + n % 4))
    goals = built(env, "monday").goals
    assert (goals.first, goals.last) == (TODAY, TODAY + timedelta(days=4))
    assert not goals.confirmed and goals.goals == [] and goals.proposed == []
    assert (goals.offer, goals.can_offer) == ("none", True)
    assert (goals.fewest, goals.most) == (cfg.steward.brief.goals_min, cfg.steward.brief.goals_max)


def test_confirmed_goals_are_kept_for_the_week_and_read_by_the_morning_brief(env):
    from engine import week_plan

    ws, cfg, store, clock = env
    kept = ["Ship the proof", "Close the print order", "Plan the launch"]
    assert week_plan.set_goals(store, cfg, kept, NOW) == []
    monday = built(env, "monday")
    assert monday.goals.confirmed and monday.goals.goals == kept and monday.goals.proposed == []
    tuesday = built(env, "morning", NOW + timedelta(days=1))
    assert tuesday.goals is not None and tuesday.goals.goals == kept
    assert built(env, "morning", NOW + timedelta(days=7)).goals is None  # next week's brief has no goals yet


def test_a_morning_without_confirmed_goals_carries_none(env):
    assert built(env, "morning").goals is None


def test_the_message_section_asks_once_who_it_is_for_until_someone_is_marked_or_the_person_says_nobody(env):
    from tests.test_many_sides import add_side

    ws, cfg, store, clock = env
    job = add_side((ws, cfg, store), "Weekday job", kind="job")
    assert built(env, "monday").message is None, "nobody is on the job yet, so there is nobody to pick"
    someone(store, "Quinn Fictional", sides=[job])
    asking = built(env, "monday").message
    assert asking.state == "ask" and asking.to == () and asking.choices, "the people to pick from, not the person"
    assert me(cfg) not in asking.choices
    boss = someone(store, "Lena Fictional", stance="report_to", sides=[job])
    found = built(env, "monday")
    assert found.message.state == "none" and found.message.to == (boss,)


def test_saying_nobody_ends_the_question_for_every_later_week_and_undo_asks_again(env):
    from engine import week_plan
    from tests.test_many_sides import add_side

    ws, cfg, store, clock = env
    someone(store, "Quinn Fictional", sides=[add_side((ws, cfg, store), "Weekday job", kind="job")])
    week_plan.set_reports_to_nobody(store, cfg, NOW, True)
    assert built(env, "monday").message is None
    assert built(env, "monday", NOW + timedelta(days=7)).message is None, "once, not once a week"
    week_plan.set_reports_to_nobody(store, cfg, NOW, False)
    assert built(env, "monday").message.state == "ask"


# ---- the ten sample mornings, as cases of both fictional workspaces --------------------------------------------------

WORKSPACES = (DEMO_A, DEMO_B)
CASES = [pytest.param(ws, case, id=f"{ws.name}-{case['id']}") for ws in WORKSPACES for case in load_cases(ws)]


def test_each_workspace_has_all_ten_sample_mornings_as_cases_with_their_day_and_records():
    for ws in WORKSPACES:
        cases = load_cases(ws)
        assert {c["sample"] for c in cases} == set(range(1, 11)), ws.name
        assert all(c["received"] and c["now"] and c["form"] == "morning" for c in cases)
        assert all(c.get("given") for c in cases), "a case carries the records its day starts from"
        quiet = {c["sample"] for c in cases if c.get("quiet")}
        assert quiet == {5, 10}, "the samples that need nothing are the quiet ones"


def test_a_morning_with_two_items_moved_overnight_and_nothing_due_names_both_and_is_not_quiet(tmp_path):
    case = next(c for c in load_cases(DEMO_A) if c["id"] == "brief-11-two-items-moved-and-nothing-due")
    assert case["form"] == "morning" and not case.get("quiet")
    outcome = run_case(DEMO_A, case, tmp_path)
    assert outcome.problems == [], outcome.problems
    changed = next(s for s in outcome.made.sections if s.key == "changed")
    assert sorted(line.link[1] for line in changed.lines) == ["ACT-91", "ACT-92"]
    assert not outcome.made.quiet


@pytest.mark.parametrize(("ws", "case"), CASES)
def test_a_sample_morning_makes_the_brief_its_case_expects(ws, case, tmp_path):
    outcome = run_case(ws, case, tmp_path)
    assert outcome.problems == [], outcome.problems


def test_a_case_names_what_no_rule_makes_yet_and_only_that():
    for ws in WORKSPACES:
        for case in load_cases(ws):
            assert set(case.get("left") or []) <= set(LEFT)
    leftover = {
        f"{ws.name}-{case['sample']}": case.get("left")
        for ws in WORKSPACES
        for case in load_cases(ws)
        if case.get("left")
    }
    assert leftover == {}


def test_a_persons_own_action_does_not_make_an_overnight_requested_action_line(env):
    ws, cfg, store, _ = env
    asker = someone(store, "Quinn Fictional")
    event = make(store, "event", title="Schedule call", start="2026-10-20T10:00:00+00:00")
    own(store, cfg, "Move the call", said_by=asker, event=event)

    assert not [line for line in lines_of(built(env, "morning"), "changed") if line.kind == "requested_action"]


def test_the_scoring_is_exact_a_missing_extra_or_changed_line_and_a_wrong_order_are_each_a_problem(tmp_path):
    case = next(c for c in load_cases(DEMO_B) if c["sample"] == 2)
    good = run_case(DEMO_B, case, tmp_path).made
    assert score(good, case) == []
    short = {**case, "expect": {**case["expect"], "changed": []}}
    assert any("changed: 1 lines where 0" in p for p in score(good, short))
    more = {**case, "expect": {**case["expect"], "changed": [*case["expect"]["changed"], *case["expect"]["changed"]]}}
    assert any("changed: 1 lines where 2" in p for p in score(good, more))
    changed = {**case, "expect": {**case["expect"], "today": [{**case["expect"]["today"][0], "count": 5}]}}
    assert any("count is 1, expected 5" in p for p in score(good, changed))
    order = {**case, "expect": dict(reversed(list(case["expect"].items())))}
    assert any(p.startswith("sections") for p in score(good, order))
    quiet = {"id": "q", "quiet": True}
    assert score(good, quiet)  # a brief with lines is not a quiet day


def test_the_weekly_form_is_offered_from_the_first_day_it_is_opened_until_done_or_dismissed(env):
    """Offered whichever day of the week the app is first opened, so a Tuesday start doesn't skip the week's plan; a
    dismissal ends the offer for that week only and Undo gives it back."""
    from engine import week_plan

    ws, cfg, store, _ = env
    for offset in (1, 2, 4):  # Tuesday, Wednesday, Friday
        assert brief.available(cfg, at_clock(offset, "09:00")) == ["morning", "monday"]
    week_plan.set_offer_dismissed(store, cfg, at_clock(1, "09:00"), True)
    assert built(env, now=at_clock(2, "09:00")).forms == ["morning"]
    assert built(env, now=at_clock(0, "09:00")).forms == ["morning"], "dismissed on its own day too"
    assert built(env, now=at_clock(7, "09:00")).forms == ["monday", "morning"], "the next week's is offered again"
    week_plan.set_offer_dismissed(store, cfg, at_clock(1, "09:00"), False)
    assert built(env, now=at_clock(2, "09:00")).forms == ["morning", "monday"]


def test_dismissing_the_offer_over_the_routes_changes_only_what_is_offered(env):
    from fastapi.testclient import TestClient

    from api.app import create_app

    ws, cfg, store, _ = env
    store.close()
    cfg = ws.config(env=ZONE_UTC, flags={"server.base_path": "/", "storage.backups.automatic": False})
    app = create_app(ws, cfg, "brief-token", ui_dist=ws.root / "no-ui")
    with TestClient(app, headers={"Authorization": "Bearer brief-token"}) as client:
        assert client.post("/api/brief/weekly/dismiss").json() == {"ok": "dismissed"}
        weeks = [w for w in app.state.store.read().list("week_plan")]
        assert len(weeks) == 1 and weeks[0].data["offer_dismissed_at"] and weeks[0].data["goals"] == []
        assert client.post("/api/brief/weekly/undismiss").json() == {"ok": "offered"}
        assert app.state.store.read().list("week_plan")[0].data["offer_dismissed_at"] is None


# ---- what a waiting decision is about, and since the last brief (S-0058) ------------------------------------------


def test_the_count_of_what_needs_the_person_names_each_thing_by_its_subject_never_only_its_count(env):
    from engine.today_queue import queue

    ws, cfg, store, _ = env
    wanted = [q for q in queue(ws, store, cfg, NOW) if q.kind in brief.YES_KINDS]
    assert wanted, "the fixtures hold something that waits for the person's yes"
    (need,) = [x for x in lines_of(built(env, "morning"), "today") if x.change == "need"]
    assert need.subjects, "the line says what they are about"
    for subject in need.subjects:
        assert subject in {" ".join((q.text or q.subject or "").split()) for q in wanted}
    assert len(set(need.subjects)) == len(need.subjects)
    # Counts of late things and clashes carry no subjects.
    assert all(x.subjects == [] for x in lines_of(built(env, "morning"), "today") if x.change != "need")


def test_a_brief_opened_after_days_away_covers_everything_since_the_last_one(la_env):
    from tests.test_since_yesterday import MINE, SENDER
    from tests.test_since_yesterday import NOW as LA_NOW

    ws, cfg, store, _ = la_env
    tuesday = LA_NOW + timedelta(days=1)
    start = brief.overnight_start(cfg, tuesday).astimezone(UTC)
    old = start - timedelta(days=2)
    news_of(la_env, MINE, old, heard="Said while the laptop was shut", author=SENDER["full_name"], key="a")
    # Never shown before: only the overnight window.
    assert lines_of(brief.build(ws, store, cfg, tuesday, "morning"), "changed") == []
    # Shown on an earlier day: the brief reaches back to that showing.
    brief.mark_brief_seen(store, cfg, old - timedelta(days=1))
    assert [x.text for x in lines_of(brief.build(ws, store, cfg, tuesday, "morning"), "changed")] == [MINE["text"]]
    # Shown today for the first time: it keeps covering back to the earlier one, and looking again changes nothing.
    brief.mark_brief_seen(store, cfg, tuesday)
    brief.mark_brief_seen(store, cfg, tuesday + timedelta(hours=1))
    assert [x.text for x in lines_of(brief.build(ws, store, cfg, tuesday, "morning"), "changed")] == [MINE["text"]]
    # The next day it covers back to today's first showing, so what was already shown is gone.
    assert lines_of(brief.build(ws, store, cfg, tuesday + timedelta(days=1), "morning"), "changed") == []


def test_showing_the_brief_over_the_route_keeps_the_first_showing_of_the_day_only(env):
    from fastapi.testclient import TestClient

    from api.app import create_app

    ws, cfg, store, _ = env
    store.close()
    cfg = ws.config(env=ZONE_UTC, flags={"server.base_path": "/", "storage.backups.automatic": False})
    app = create_app(ws, cfg, "brief-token", ui_dist=ws.root / "no-ui")
    with TestClient(app, headers={"Authorization": "Bearer brief-token"}) as client:
        assert client.post("/api/brief/seen").json() == {"ok": "seen"}
        first = {r.data["screen"]: r.data["at"] for r in app.state.store.read().list("screen_look")}
        assert client.post("/api/brief/seen").json() == {"ok": "seen"}
        assert {r.data["screen"]: r.data["at"] for r in app.state.store.read().list("screen_look")} == first
        assert set(first) == {brief.BRIEF_LOOK}
        line = next(
            x
            for s in client.get("/api/brief", params={"form": "morning"}).json()["sections"]
            for x in s["lines"]
            if x["kind"] == "on_today" and x["change"] == "need"
        )
        assert line["subjects"]
