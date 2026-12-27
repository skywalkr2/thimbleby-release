"""Work the assistant releases on its own keeps the person's hours (design 6.35, S1-3): a line the assistant or a rule
adds to Today whose cause came in outside working hours, or inside quiet hours, waits for the next working-hours
start and then arrives together under one "While you were away" row. A time the person chose, a stop, the person's
own note and their setup in progress are never held. Names, ids and texts come from the fixtures."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta

import pytest

from engine import release_hours
from engine.config.schema import StewardFile
from engine.reminders import QuietHours, WorkingHours, release_at
from engine.storage import Store, WriteContext
from engine.today_queue import held_for_hours, queue
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records

_TEST = WriteContext(actor="pm", trust="trusted", op="test.release-hours")
ZONE = {"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC"}
HOURS = {
    "COCKPIT__STEWARD__HOLD_OUTSIDE_HOURS": "true",
    "COCKPIT__STEWARD__REMINDERS__WORKING_START": "09:00",
    "COCKPIT__STEWARD__REMINDERS__WORKING_END": "17:30",
    "COCKPIT__STEWARD__REMINDERS__WORKING_FIRST_DAY": "monday",
    "COCKPIT__STEWARD__REMINDERS__WORKING_LAST_DAY": "friday",
    "COCKPIT__STEWARD__REMINDERS__QUIET_START": "21:00",
    "COCKPIT__STEWARD__REMINDERS__QUIET_END": "07:00",
    "COCKPIT__STEWARD__REMINDERS__LATE_AFTER_MINUTES": "5",
    # The cases below test working hours; the workspace's own life keeps them only when told to (design 6.35).
    "COCKPIT__WORKSPACE__PROJECT__PERSONAL_HOURS": "working",
}

MONDAY = datetime(2026, 10, 19, tzinfo=UTC)
FRIDAY = MONDAY + timedelta(days=4)


def at(day: datetime, hour: int, minute: int = 0) -> datetime:
    return day.replace(hour=hour, minute=minute)


def build(tmp_path, **env):
    # A workspace of its own with nothing in it, so every line below is one the case made.
    ws = init_workspace(tmp_path / "ws", git=False, you=fixture_records(DEMO_B, "person")[0]["full_name"])
    cfg = ws.config(env={**ZONE, **HOURS, **env})
    return ws, cfg, Store(ws.db_path, cfg=cfg)


@pytest.fixture
def env(tmp_path):
    ws, cfg, store = build(tmp_path)
    yield ws, cfg, store
    store.close()


def source(store, received: datetime) -> str:
    with store.transaction() as tx:
        return tx.create(
            "source",
            {
                "received_at": received.isoformat(),
                "kind": "watched:mailbox",
                "title": "A message",
                "content_hash": "0" * 64,
                "trust": "untrusted",
            },
            _TEST,
        ).id


def asks_go(store, received: datetime, *, origin: str = "input", created: datetime | None = None) -> str:
    """A run that waits for the person's go, made for an input that came in at `received`."""
    fields = {
        "task": "notes",
        "origin": origin,
        "state": "needs_you",
        "approval": "required",
        "created_at": (created or received).isoformat(),
    }
    if origin == "input":
        fields["source"] = source(store, received)
    with store.transaction() as tx:
        return tx.create("request", fields, _TEST).id


def asks_question(store, cfg, received: datetime, title: str = "Which printer?") -> str:
    """A decision for the person, raised from an input that came in at `received`."""
    origin = source(store, received)
    with store.transaction() as tx:
        return tx.create(
            "question",
            {"to": cfg.workspace.user.person, "title": title, "text": title, "kind": "decision", "source": origin},
            _TEST,
        ).id


def lines(env, now, kinds=None):
    """The queue's lines, leaving out the backup line and the no-account line: whether a backup works, and whether an AI
    account is set up, are about this computer, not about when work is held."""
    ws, cfg, store = env
    shown = queue(ws, store, cfg, now)
    return [x for x in shown if (x.kind in kinds if kinds is not None else x.kind not in ("backup", "no_account"))]


def keys(env, now, kinds=None):
    return [x.key for x in lines(env, now, kinds)]


# ---- an input that comes in at night waits ----------------------------------------------------------


def test_an_input_at_23_00_adds_no_line_until_09_00_the_next_working_day_then_shows_with_the_away_group(env):
    _, _, store = env
    request = asks_go(store, at(MONDAY, 23))
    for now in (at(MONDAY, 23, 30), at(MONDAY + timedelta(days=1), 3), at(MONDAY + timedelta(days=1), 8, 59)):
        assert keys(env, now) == []
    tuesday = MONDAY + timedelta(days=1)
    found = lines(env, at(tuesday, 9, 1))
    assert [x.key for x in found] == ["away", f"go:{request}"]
    away = found[0]
    assert (away.kind, away.count) == ("away", 1) and datetime.fromisoformat(away.since) == at(tuesday, 9)
    # It says when the first of them came in, so Came in can show what arrived between.
    assert datetime.fromisoformat(away.at) == at(MONDAY, 23)


def test_an_input_at_10_00_shows_at_once_with_no_away_row(env):
    _, _, store = env
    request = asks_go(store, at(MONDAY, 10))
    assert keys(env, at(MONDAY, 10, 1)) == [f"go:{request}"]
    assert keys(env, at(MONDAY, 14)) == [f"go:{request}"]


def test_what_waited_arrives_together_in_its_order_under_one_row_that_counts_them(env):
    _, cfg, store = env
    first = asks_go(store, at(MONDAY, 22))
    question = asks_question(store, cfg, at(MONDAY, 23, 30))
    second = asks_go(store, at(MONDAY + timedelta(days=1), 5))
    assert keys(env, at(MONDAY + timedelta(days=1), 8)) == []
    found = lines(env, at(MONDAY + timedelta(days=1), 9, 30))
    # The row first, then the lines as Today ranks them (a decision before a run waiting for its go).
    assert [x.key for x in found] == ["away", f"question:{question}", f"go:{first}", f"go:{second}"]
    assert found[0].count == 3
    # One that arrived in hours the same morning joins the lines but is not one of those that waited.
    fresh = asks_go(store, at(MONDAY + timedelta(days=1), 9, 15))
    again = lines(env, at(MONDAY + timedelta(days=1), 9, 30))
    assert again[0].count == 3 and f"go:{fresh}" in [x.key for x in again]


def test_the_away_row_is_for_the_day_the_hours_started(env):
    _, _, store = env
    asks_go(store, at(MONDAY, 23))
    tuesday = MONDAY + timedelta(days=1)
    assert [x.kind for x in lines(env, at(tuesday, 16))] == ["away", "go"]
    assert [x.kind for x in lines(env, at(tuesday + timedelta(days=1), 10))] == ["go"]


def test_friday_nights_line_waits_until_monday(env):
    _, _, store = env
    request = asks_go(store, at(FRIDAY, 18))
    assert keys(env, at(FRIDAY, 19)) == []
    assert keys(env, at(FRIDAY + timedelta(days=1), 11)) == []
    assert keys(env, at(FRIDAY + timedelta(days=2), 11)) == []
    monday = FRIDAY + timedelta(days=3)
    assert keys(env, at(monday, 8, 59)) == []
    assert keys(env, at(monday, 9, 1)) == ["away", f"go:{request}"]


def test_a_decision_raised_from_a_message_that_came_in_at_night_waits_the_same_way(env):
    _, cfg, store = env
    question = asks_question(store, cfg, at(MONDAY, 21, 30))
    assert keys(env, at(MONDAY, 22)) == []
    assert f"question:{question}" in keys(env, at(MONDAY + timedelta(days=1), 9, 5))


def test_the_cause_is_the_inputs_received_time_not_when_it_was_taken_in(env):
    _, _, store = env
    # Received at 10:00, taken in at 22:00: its cause arrived in working hours, so it shows at once.
    request = asks_go(store, at(MONDAY, 10), created=at(MONDAY, 22))
    assert keys(env, at(MONDAY, 22, 5)) == [f"go:{request}"]
    # Received at 23:00 but taken in at 10:00 the next day: it waited, so it shows with the row.
    later = asks_go(store, at(MONDAY, 23), created=at(MONDAY + timedelta(days=1), 10))
    assert f"go:{later}" in keys(env, at(MONDAY + timedelta(days=1), 10, 5))


def test_quiet_hours_inside_the_working_day_hold_a_line_until_they_end(tmp_path):
    ws, cfg, store = build(
        tmp_path, COCKPIT__STEWARD__REMINDERS__QUIET_START="12:00", COCKPIT__STEWARD__REMINDERS__QUIET_END="13:00"
    )
    try:
        request = asks_go(store, at(MONDAY, 12, 30))
        assert keys((ws, cfg, store), at(MONDAY, 12, 45)) == []
        assert keys((ws, cfg, store), at(MONDAY, 13, 1)) == ["away", f"go:{request}"]
    finally:
        store.close()


# ---- what is never held ----------------------------------------------------------


def test_the_persons_own_note_at_night_shows_at_once(env):
    _, _, store = env
    request = asks_go(store, at(MONDAY, 23), origin="pm")
    assert keys(env, at(MONDAY, 23, 1)) == [f"go:{request}"]


def test_a_stop_line_shows_at_once_at_night(env):
    from engine.worker import RESTART_NEEDED

    _, _, store = env
    with store.transaction() as tx:
        tx.create(
            "request",
            {
                "task": "notes",
                "origin": "input",
                "state": "queued",
                "waiting": RESTART_NEEDED,
                "created_at": at(MONDAY, 23).isoformat(),
            },
            _TEST,
        )
    assert keys(env, at(MONDAY, 23, 30)) == ["restart"]


def test_the_persons_own_setup_lines_are_never_held(env, tmp_path):
    from engine.dispatcher import FIRST_GO

    _, cfg, store = env
    # The go is asked for only once there is an AI account to do the work, so this workspace gets the demo's account.
    cfg.ai = init_workspace(tmp_path / "demo", template=DEMO_B, git=False).config(env={}).ai
    with store.transaction() as tx:
        tx.create(
            "request",
            {
                "task": "notes",
                "origin": "input",
                "state": "needs_you",
                "waiting": FIRST_GO,
                "approval": "required",
                "created_at": at(MONDAY, 23).isoformat(),
            },
            _TEST,
        )
    assert keys(env, at(MONDAY, 23, 30)) == ["first_go"]


# ---- a time the person chose is kept ----------------------------------------------------------


def remind(store, cfg, when: datetime, text: str = "Call the printer") -> str:
    # The to-do has a date well after the reminder, so neither "Needs a date" nor a due line is among the lines.
    data = {
        "text": text,
        "owners": [{"person": cfg.workspace.user.person}],
        "due": (when + timedelta(days=60)).date().isoformat(),
        "remind_at": when.isoformat(),
    }
    with store.transaction() as tx:
        return tx.create("action", data, _TEST).id


def test_a_reminder_the_person_set_for_06_30_fires_at_06_30_before_working_hours(tmp_path):
    ws, cfg, store = build(tmp_path, COCKPIT__STEWARD__REMINDERS__QUIET_END="06:00")
    try:
        action = remind(store, cfg, at(MONDAY, 6, 30))
        found = lines((ws, cfg, store), at(MONDAY, 6, 31))
        assert [(x.kind, x.actions) for x in found] == [("reminder", [action])]
    finally:
        store.close()


def test_a_reminder_set_for_a_weekend_day_is_kept_as_chosen(env):
    _, cfg, store = env
    saturday = at(MONDAY + timedelta(days=5), 10)
    action = remind(store, cfg, saturday)
    found = lines(env, saturday + timedelta(minutes=1))
    assert [(x.kind, x.actions) for x in found] == [("reminder", [action])]


def test_only_quiet_hours_hold_a_reminder_the_person_set(env):
    _, cfg, store = env
    remind(store, cfg, at(MONDAY, 21, 30))
    assert keys(env, at(MONDAY, 22)) == []
    (digest,) = lines(env, at(MONDAY + timedelta(days=1), 7, 1))
    assert digest.kind == "reminder_digest"


def test_work_held_until_an_event_that_ends_at_night_waits_for_working_hours():
    working = WorkingHours(time(9), time(17, 30), (0, 1, 2, 3, 4))
    quiet = QuietHours(time(21), time(7))
    meeting_ends = at(MONDAY, 22, 15)
    assert release_at(meeting_ends, UTC, quiet, working) == at(MONDAY + timedelta(days=1), 9)
    assert release_at(at(MONDAY, 11), UTC, quiet, working) == at(MONDAY, 11)
    assert release_at(at(FRIDAY, 18), UTC, quiet, working) == at(FRIDAY + timedelta(days=3), 9)


# ---- the setting ----------------------------------------------------------


def test_the_setting_turns_holding_off(tmp_path):
    ws, cfg, store = build(tmp_path, COCKPIT__STEWARD__HOLD_OUTSIDE_HOURS="false")
    try:
        request = asks_go(store, at(MONDAY, 23))
        assert keys((ws, cfg, store), at(MONDAY, 23, 30)) == [f"go:{request}"]
    finally:
        store.close()


def test_holding_is_on_by_default():
    assert StewardFile().hold_outside_hours is True


def test_a_line_with_a_day_but_no_moment_of_arrival_is_never_held(env):
    from engine import release_hours

    assert release_hours._moment("2026-10-19") is None
    assert release_hours._moment("lena") is None
    assert release_hours._moment(at(MONDAY, 23).isoformat()) == at(MONDAY, 23)
    # A promise, an overdue day or a send line is built from days passing, so it shows whenever the person looks.
    assert not {"promise", "overdue", "send", "nudge", "reminder", "restart", "paused"} & release_hours.HELD_KINDS


def test_work_the_person_gave_their_go_to_shows_when_it_is_done_even_at_night(env):
    _, _, store = env
    request = asks_go(store, at(MONDAY, 23))
    with store.transaction() as tx:
        cur = tx.get("request", request)
        tx.update("request", request, {"approval": "granted"}, _TEST, read_version=cur.version)
    assert [x.request for x in lines(env, at(MONDAY, 23, 30))] == [request]


# ---- what is held is told, with when it arrives (S-0527) --------------------------------------------


def test_what_is_held_is_counted_with_when_the_first_arrives_and_the_count_ends_when_it_arrives(env):
    from engine.today_queue import held_for_hours

    ws, cfg, store = env
    asks_go(store, at(MONDAY, 23))
    tuesday = MONDAY + timedelta(days=1)
    count, until = held_for_hours(ws, store, cfg, at(MONDAY, 23, 30))
    assert count == 1 and until == at(tuesday, 9)
    assert held_for_hours(ws, store, cfg, at(tuesday, 9, 1)) == (0, None)


def test_nothing_is_counted_held_in_working_hours_or_with_holding_off(env, tmp_path):
    from engine.today_queue import held_for_hours

    ws, cfg, store = env
    asks_go(store, at(MONDAY, 10))
    assert held_for_hours(ws, store, cfg, at(MONDAY, 10, 1)) == (0, None)
    off_ws, off_cfg, off_store = build(tmp_path / "off", COCKPIT__STEWARD__HOLD_OUTSIDE_HOURS="false")
    try:
        asks_go(off_store, at(MONDAY, 23))
        assert held_for_hours(off_ws, off_store, off_cfg, at(MONDAY, 23, 30)) == (0, None)
    finally:
        off_store.close()


# ---- each side keeps its own hours (S-1119) ---------------------------------------------------------


def _side_workspace(tmp_path, *, work_hours: str | None = None, personal_hours: str | None = None):
    """A workspace with Personal and one work side, and a question on each raised at the same moment."""
    import json

    ws = init_workspace(tmp_path / "ws", git=False, you=fixture_records(DEMO_B, "person")[0]["full_name"])
    cfg = ws.config(env={**ZONE, **HOURS})
    store = Store(ws.db_path, cfg=cfg)
    personal = cfg.workspace.project.personal
    with store.transaction() as tx:
        work = tx.create("project", {"name": "Work side", "status": "Active"}, _TEST).id
    entry = {"project": work, "kind": "job", **({"hours": work_hours} if work_hours else {})}
    env = {**ZONE, **HOURS, "COCKPIT__WORKSPACE__PROJECT__SIDES": json.dumps([entry])}
    env["COCKPIT__WORKSPACE__PROJECT__PERSONAL_HOURS"] = personal_hours or "any"
    cfg = ws.config(env=env)
    store.close()
    store = Store(ws.db_path, cfg=cfg)
    return ws, cfg, store, personal, work


def _ask_on(store, cfg, project: str, title: str, received: datetime) -> str:
    origin = source(store, received)
    with store.transaction() as tx:
        return tx.create(
            "question",
            {
                "to": cfg.workspace.user.person,
                "title": title,
                "text": title,
                "kind": "decision",
                "source": origin,
                "projects": [project],
            },
            _TEST,
        ).id


def test_a_personal_line_caused_on_a_friday_evening_shows_at_once_and_a_work_sides_waits_until_monday(tmp_path):
    ws, cfg, store, personal, work = _side_workspace(tmp_path)
    try:
        caused = at(FRIDAY, 19)  # the owner's case: a weekend ahead, outside the working hours
        mine = _ask_on(store, cfg, personal, "Which holiday?", caused)
        theirs = _ask_on(store, cfg, work, "Which printer?", caused)
        shown = {x.key for x in queue(ws, store, cfg, at(FRIDAY, 19, 30))}
        assert f"question:{mine}" in shown and f"question:{theirs}" not in shown
        monday = FRIDAY + timedelta(days=3)
        assert f"question:{theirs}" not in {x.key for x in queue(ws, store, cfg, at(monday, 8, 59))}
        assert f"question:{theirs}" in {x.key for x in queue(ws, store, cfg, at(monday, 9, 1))}
    finally:
        store.close()


def test_both_sides_still_wait_through_quiet_hours(tmp_path):
    ws, cfg, store, personal, work = _side_workspace(tmp_path, work_hours="any")
    try:
        caused = at(FRIDAY, 22)  # inside quiet hours (21:00 to 07:00)
        mine = _ask_on(store, cfg, personal, "Which holiday?", caused)
        theirs = _ask_on(store, cfg, work, "Which printer?", caused)
        for now in (at(FRIDAY, 22, 30), at(FRIDAY + timedelta(days=1), 6, 59)):
            assert not {f"question:{mine}", f"question:{theirs}"} & {x.key for x in queue(ws, store, cfg, now)}
        later = {x.key for x in queue(ws, store, cfg, at(FRIDAY + timedelta(days=1), 7, 1))}
        assert {f"question:{mine}", f"question:{theirs}"} <= later
    finally:
        store.close()


def test_a_work_side_set_to_any_time_shows_at_once_and_personal_set_to_working_hours_waits(tmp_path):
    ws, cfg, store, personal, work = _side_workspace(tmp_path, work_hours="any", personal_hours="working")
    try:
        caused = at(FRIDAY, 19)
        mine = _ask_on(store, cfg, personal, "Which holiday?", caused)
        theirs = _ask_on(store, cfg, work, "Which printer?", caused)
        shown = {x.key for x in queue(ws, store, cfg, at(FRIDAY, 19, 30))}
        assert f"question:{theirs}" in shown and f"question:{mine}" not in shown
    finally:
        store.close()


def _ask_on_no_side(store, cfg, title: str, received: datetime) -> str:
    origin = source(store, received)
    with store.transaction() as tx:
        return tx.create(
            "question",
            {"to": cfg.workspace.user.person, "title": title, "text": title, "kind": "decision", "source": origin},
            _TEST,
        ).id


def test_a_line_with_no_side_follows_personals_hours_when_personal_is_the_only_side_and_the_workspaces_hours_otherwise(
    tmp_path,
):
    """With no work side, a line with no side shows at once on a Friday evening; with a work side
    it waits for the workspace's working hours, as before."""
    ws = init_workspace(tmp_path / "only", git=False, you=fixture_records(DEMO_B, "person")[0]["full_name"])
    cfg = ws.config(env={**ZONE, **HOURS, "COCKPIT__WORKSPACE__PROJECT__PERSONAL_HOURS": "any"})
    store = Store(ws.db_path, cfg=cfg)
    try:
        assert cfg.workspace.project.sides == []
        loose = _ask_on_no_side(store, cfg, "Which holiday?", at(FRIDAY, 19))
        assert f"question:{loose}" in {x.key for x in queue(ws, store, cfg, at(FRIDAY, 19, 30))}
    finally:
        store.close()
    ws2, cfg2, store2, _personal, _work = _side_workspace(tmp_path / "both")
    try:
        loose2 = _ask_on_no_side(store2, cfg2, "Which printer?", at(FRIDAY, 19))
        assert f"question:{loose2}" not in {x.key for x in queue(ws2, store2, cfg2, at(FRIDAY, 19, 30))}
        monday = FRIDAY + timedelta(days=3)
        assert f"question:{loose2}" in {x.key for x in queue(ws2, store2, cfg2, at(monday, 9, 1))}
    finally:
        store2.close()


def test_what_is_held_is_counted_by_side_with_the_sides_name(tmp_path):
    from engine.today_queue import held_by_side

    ws, cfg, store, personal, work = _side_workspace(tmp_path)
    try:
        caused = at(FRIDAY, 19)
        _ask_on(store, cfg, personal, "Which holiday?", caused)
        _ask_on(store, cfg, work, "Which printer?", caused)
        _ask_on(store, cfg, work, "Which paper?", caused)
        monday = FRIDAY + timedelta(days=3)
        assert held_by_side(ws, store, cfg, at(FRIDAY, 19, 30)) == [(work, 2, at(monday, 9))]
    finally:
        store.close()


def test_the_side_hours_setting_is_saved_for_personal_and_for_a_work_side_and_undone(tmp_path):
    from engine import settings as config_screens
    from engine import sides as side_rules

    ws, _, store, personal, work = _side_workspace(tmp_path)
    cfg = ws.config(env=ZONE)
    try:
        config_screens.save(
            ws,
            cfg,
            store,
            changes={"workspace.project.sides": [{"project": work, "kind": "job"}]},
            reset=[],
            read_fingerprint=config_screens.fingerprint(ws.config_dir),
            env=ZONE,
            allow=("workspace.project.sides",),
        )
        cfg = ws.config(env=ZONE)
        assert cfg.workspace.project.sides[0].hours == "working" and cfg.workspace.project.personal_hours == "any"
        saved = side_rules.set_hours(ws, store, cfg, work, "any", env=ZONE)
        assert [c["key"] for c in saved.changes] == ["workspace.project.sides"]
        cfg = ws.config(env=ZONE)
        assert cfg.workspace.project.sides[0].hours == "any" and cfg.workspace.project.sides[0].kind == "job"
        change = saved.changes[0]
        config_screens.save(
            ws,
            cfg,
            store,
            changes={change["key"]: change["before"]},
            reset=[],
            read_fingerprint=saved.fingerprint,
            env=ZONE,
            allow=("workspace.project.sides",),
        )
        assert ws.config(env=ZONE).workspace.project.sides[0].hours == "working"
        kept = side_rules.set_hours(ws, store, ws.config(env=ZONE), personal, "working", env=ZONE)
        assert [c["key"] for c in kept.changes] == ["workspace.project.personal_hours"]
        assert ws.config(env=ZONE).workspace.project.personal_hours == "working"
    finally:
        store.close()


def test_asking_only_for_what_is_held_gives_what_the_whole_queue_holds_and_leaves_out_the_parts_that_cannot_hold(
    env, monkeypatch
):
    """The held lines are read without the parts of the queue whose lines are never held (S-1182): the same moments and
    sides as the whole queue's, and those parts are not run."""
    from engine import today_queue
    from engine.today_queue import _everything, held_by_side, held_for_hours

    ws, cfg, store = env
    asks_go(store, at(MONDAY, 23))
    asks_question(store, cfg, at(MONDAY, 22), "Which printer?")
    asks_go(store, at(MONDAY, 10), origin="pm")
    now = at(MONDAY, 23, 30)
    held: list = []
    sides_of: list = []
    _everything(ws, store, cfg, now, held_out=held, held_sides=sides_of)
    assert len(held) == 2
    for name in ("_day_lines", "_tie_lines", "_guest_lines", "_same_lines", "_attention_lines"):
        monkeypatch.setattr(today_queue, name, lambda *a, **k: pytest.fail("a part that cannot hold was run"))
    monkeypatch.setattr(today_queue, "sections", lambda *a, **k: pytest.fail("the follow-ups were read"))
    monkeypatch.setattr(today_queue.dated_facts, "coming", lambda *a, **k: pytest.fail("the dated facts were read"))
    count, until = held_for_hours(ws, store, cfg, now)
    assert (count, until) == (len(held), min(held))
    groups = held_by_side(ws, store, cfg, now)
    assert sum(n for _, n, _ in groups) == len(held)
    assert min(first for _, _, first in groups) == min(held)


# ---- what the person hands in shows at once ------------------------------------------------------------------------


SATURDAY = MONDAY + timedelta(days=5)


def _from_hand_in(store, *, own: bool) -> str:
    """The source of something that came in on a Saturday, with the finished run that read it: the person's own hand-in,
    or an input that arrived by itself."""
    came = source(store, at(SATURDAY, 11))
    fields = {"task": "notes", "origin": "pm" if own else "input", "state": "done", "source": came}
    with store.transaction() as tx:
        run = tx.create("request", {**fields, "created_at": at(SATURDAY, 11).isoformat()}, _TEST)
        change = {"summary": "Read it", "request": run.id, "status": "applied", "trust": "trusted", "ops": []}
        made = tx.create("changeset", {**change, "created_at": at(SATURDAY, 11).isoformat()}, _TEST)
        tx.update("request", run.id, {"changeset": made.id}, _TEST, read_version=run.version)
    return came


def _makes(store, cfg, kind: str, came: str) -> None:
    """One line of a kind that can wait for working hours, made while reading `came`."""
    me = cfg.workspace.user.person
    todo = {"text": "Answer Ana", "owners": [{"person": me}], "source": came, "status": "open"}
    with store.transaction() as tx:
        if kind == "reply":
            reply = {**todo, "reply_owed": True, "evidence": {"quote": "When is it due?", "source": came}}
            tx.create("action", reply, _TEST)
        elif kind == "question":
            asked = {"to": me, "title": "Which printer?", "text": "Which printer?", "kind": "decision", "source": came}
            tx.create("question", asked, _TEST)
        elif kind == "owner":
            action = tx.create("action", {**todo, "owners": [], "status": "held"}, _TEST)
            asks = {"to": me, "title": "Whose is it?", "text": "Whose is it?", "kind": "question"}
            tx.create("question", {**asks, "resolves": {"kind": "owner", "action": action.id}}, _TEST)
        elif kind == "go":
            run = {"task": "notes", "origin": "input", "state": "needs_you", "approval": "required"}
            tx.create("request", {**run, "source": came, "created_at": at(SATURDAY, 11).isoformat()}, _TEST)
        elif kind == "unfiled":
            tx.create(
                "fact",
                {"text": "The hall is booked", "source": came},
                WriteContext(actor="assistant", trust="trusted", op="t"),
            )


@pytest.mark.parametrize("kind", ["reply", "question", "owner", "go", "unfiled"])
def test_what_comes_of_a_hand_in_shows_at_once_on_a_saturday_and_what_arrived_waits(env, kind):
    """S-2845: whatever kind of line it makes, and only for what the person handed in."""
    _, cfg, store = env
    _makes(store, cfg, kind, _from_hand_in(store, own=False))
    before = lines(env, at(SATURDAY, 11, 5))
    assert before == []
    _makes(store, cfg, kind, _from_hand_in(store, own=True))
    assert lines(env, at(SATURDAY, 11, 5)) != []


def test_what_is_held_can_be_shown_now_and_later_mail_still_waits(env):
    """S-2845: the person asks to see it; nothing is counted as having waited when the hours begin."""
    ws, cfg, store = env
    _makes(store, cfg, "question", _from_hand_in(store, own=False))
    noon = at(SATURDAY, 12)
    assert held_for_hours(ws, store, cfg, noon)[0] == 1 and lines(env, noon) == []
    release_hours.show_now(store, noon)
    assert held_for_hours(ws, store, cfg, noon)[0] == 0 and len(lines(env, noon)) == 1
    asks_question(store, cfg, at(SATURDAY, 13), "Which paper?")
    assert held_for_hours(ws, store, cfg, at(SATURDAY, 13, 5))[0] == 1
    after = lines(env, at(MONDAY + timedelta(days=7), 9, 1))
    assert [x.count for x in after if x.kind == "away"] == [1]
