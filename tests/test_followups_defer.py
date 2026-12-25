# ruff: noqa: F811
"""Defer keeps the same commitment, a reply that doesn't settle keeps it open, the next touch is proposed from the
dates, and nothing chases stale work (S-0966, B6b.1 to B6b.5; design 6.10, 7.5).

Dates and thresholds come from the settings; names and ids from the fixtures."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from engine import deferral, promises, suggestions
from engine.followups import sections
from engine.storage import Store, WriteContext
from engine.today_queue import queue
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_on_hold_and_follow_ups import api  # noqa: F401  (the fixture)

NOW = datetime(2026, 10, 9, 14, 0, tzinfo=UTC)
TODAY = NOW.date()
_WRITE = WriteContext(actor="pm", trust="trusted", op="test")


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()


def _set(store, kind, record_id, **changes):
    rec = store.read().get(kind, record_id)
    with store.transaction() as tx:
        tx.update(kind, record_id, changes, _WRITE, read_version=rec.version)


def sent_question(env, *, days_ago):
    """An open question to someone else, marked sent `days_ago` days before TODAY; returns its id and recipient."""
    _, cfg, store = env
    pm = cfg.workspace.user.person
    q = next(q for q in store.read().list("question") if q.data["status"] == "open" and q.data["to"] != pm)
    _set(store, "question", q.id, status="sent", sent_at=(NOW - timedelta(days=days_ago)).isoformat())
    return q.id, q.data["to"]


def told_action(env, *, days_ago, due=None):
    _, cfg, store = env
    pm = cfg.workspace.user.person
    a = next(
        a
        for a in store.read().list("action")
        if a.data["status"] == "open" and a.data.get("owners") and a.data["owners"][0]["person"] != pm
    )
    owner = a.data["owners"][0]["person"]
    _set(
        store,
        "action",
        a.id,
        told={owner: (TODAY - timedelta(days=days_ago)).isoformat()},
        due=due.isoformat() if due else None,
    )
    return a.id, owner


def section(env, person, day=TODAY):
    _, cfg, store = env
    return next(s for s in sections(store, cfg, day) if s.person == person)


def nudge_lines(env, person, now=NOW):
    ws, cfg, store = env
    return [x for x in queue(ws, store, cfg, now) if x.kind in ("nudge", "escalate") and x.person == person]


def defer(env, kind, item_id, days=5):
    _, cfg, store = env
    return deferral.defer(store, cfg, kind, item_id, TODAY + timedelta(days=days), TODAY, NOW)


# ---- B6b.1: Defer holds the same commitment until a chosen time ----


def test_a_deferred_sent_question_moves_to_later_keeping_its_sent_date_and_first_wait_and_is_not_chased(env):
    _, cfg, store = env
    wait = cfg.ui.followups.question_after_days
    q, person = sent_question(env, days_ago=wait + 2)
    before = section(env, person)
    row = next(x for x in before.questions if x["id"] == q)
    assert row["chase_due"] and nudge_lines(env, person)
    records = len(store.read().list("question"))
    made = defer(env, "question", q, days=4)
    after = section(env, person)
    assert q not in [x["id"] for x in after.questions]
    held = next(x for x in after.later if x["id"] == q)
    assert held["held_until"] == (TODAY + timedelta(days=4)).isoformat() and held["status"] == "sent"
    assert (held["sent"], held["waiting_since"], held["waiting_since_days"]) == (
        row["sent"],
        row["waiting_since"],
        row["waiting_since_days"],
    )
    assert not held["chase_due"] and held["deferral_signal"] == made
    assert not nudge_lines(env, person), "no nudge while it is put off"
    assert len(store.read().list("question")) == records, "no second record"
    assert store.read().get("signal", made).data["kind"] == "suggestion_dismissed", "the choice is a signal"


def test_a_deferred_question_comes_back_on_its_day_and_undo_brings_it_back_at_once(env):
    _, cfg, store = env
    q, person = sent_question(env, days_ago=cfg.ui.followups.question_after_days + 2)
    made = defer(env, "question", q, days=4)
    later = TODAY + timedelta(days=4)
    assert q in [x["id"] for x in section(env, person, later).questions], "its day has come"
    assert suggestions.take_back(store, made)
    again = section(env, person)
    assert q in [x["id"] for x in again.questions] and not again.later
    assert next(x for x in again.questions if x["id"] == q)["chase_due"]


def test_a_deferred_told_action_moves_to_later_actions_and_leaves_the_chase_until_its_day(env):
    _, cfg, store = env
    action, owner = told_action(env, days_ago=cfg.ui.followups.undated_after_days + 3)
    row = next(x for x in section(env, owner).actions if x["id"] == action)
    assert row["chase_due"]
    made = defer(env, "action", action, days=3)
    after = section(env, owner)
    assert action not in [x["id"] for x in after.actions]
    held = next(x for x in after.later_actions if x["id"] == action)
    assert held["held_until"] == (TODAY + timedelta(days=3)).isoformat() and not held["chase_due"]
    assert (held["told"], held["waiting_since"]) == (row["told"], row["waiting_since"])
    assert action not in [x.action for x in promises.waiting_on(store, cfg, TODAY)]
    assert not nudge_lines(env, owner)
    back = section(env, owner, TODAY + timedelta(days=3))
    assert action in [x["id"] for x in back.actions] and not back.later_actions
    assert suggestions.take_back(store, made)
    assert action in [x["id"] for x in section(env, owner).actions]


def test_only_something_sent_can_be_put_off_and_only_to_a_later_day(env):
    _, cfg, store = env
    open_q = next(q for q in store.read().list("question") if q.data["status"] == "open")
    with pytest.raises(deferral.DeferError):
        defer(env, "question", open_q.id)
    sent, _ = sent_question(env, days_ago=1)
    with pytest.raises(deferral.DeferError):
        defer(env, "question", sent, days=0)
    untold = next(a for a in store.read().list("action") if a.data["status"] == "open" and not a.data.get("told"))
    with pytest.raises(deferral.DeferError):
        defer(env, "action", untold.id)
    assert not [s for s in store.read().list("signal") if s.data["kind"] == "suggestion_dismissed"]


def test_a_promise_someone_made_can_be_put_off_though_nobody_was_ever_written_to(env):
    """They said they would send it: it is waited on from the start, so Put off works on its row and Undo takes it
    back. A promise of the person's own is not waited on, and stays refused."""
    _, cfg, store = env
    pm = cfg.workspace.user.person
    ids = [(a.id, a.data["owners"]) for a in store.read().list("action") if a.data["status"] == "open"]
    theirs, owners = next((i, o) for i, o in ids if o and o[0]["person"] != pm)
    owner = owners[0]["person"]
    words = {"told": {}, "promised_to": [pm], "basis": "said", "due": (TODAY - timedelta(days=1)).isoformat()}
    _set(store, "action", theirs, **words)
    assert promises.is_promise(store.read().get("action", theirs).data)
    assert theirs in [a["id"] for a in section(env, owner).actions]
    made = defer(env, "action", theirs)
    later = next(a for a in section(env, owner).later_actions if a["id"] == theirs)
    assert later["held_until"] and theirs not in [a["id"] for a in section(env, owner).actions]
    assert theirs not in [w.action for w in promises.waiting_on(store, cfg, TODAY)]
    assert suggestions.take_back(store, made)
    assert theirs in [a["id"] for a in section(env, owner).actions]
    _set(store, "action", theirs, owners=[{"person": pm}], promised_to=[owner])
    with pytest.raises(deferral.DeferError):
        defer(env, "action", theirs)


# ---- B6b.2: Today, Follow-ups and the record agree ----


def test_todays_quiet_promise_snooze_and_follow_ups_put_off_the_same_item(env):
    _, cfg, store = env
    action, owner = told_action(env, days_ago=cfg.ui.followups.undated_after_days + 3)
    suggestions.snooze(store, cfg, f"quiet_promise:{action}", [action], TODAY + timedelta(days=3), NOW)
    after = section(env, owner)
    assert action in [x["id"] for x in after.later_actions] and action not in [x["id"] for x in after.actions]
    assert deferral.put_off(store.read(), TODAY)[action][0] == TODAY + timedelta(days=3)


# ---- B6b.3: a reply that doesn't settle keeps it open ----


def news(store, action, **entry):
    rec = store.read().get("action", action)
    _set(store, "action", action, news=[*(rec.data.get("news") or []), entry])


def test_an_action_whose_latest_news_is_a_non_answer_says_still_waiting_with_the_quote_and_source(env):
    _, cfg, store = env
    action, owner = told_action(env, days_ago=4)
    assert next(x for x in section(env, owner).actions if x["id"] == action)["still_waiting"] is None
    said = (TODAY - timedelta(days=1)).isoformat()
    news(store, action, on=said, text="Thanked us, no date", quote="Thanks, will look", source="SRC-1", non_answer=True)
    row = next(x for x in section(env, owner).actions if x["id"] == action)
    assert row["still_waiting"] == {
        "on": said,
        "source": "SRC-1",
        "source_title": None,
        "text": "Thanked us, no date",
        "quote": "Thanks, will look",
    }
    news(store, action, on=TODAY.isoformat(), text="Part delivered", delivered=True, non_answer=False)
    assert next(x for x in section(env, owner).actions if x["id"] == action)["still_waiting"] is None


def test_a_non_answer_before_the_last_chase_is_not_shown(env):
    _, cfg, store = env
    action, owner = told_action(env, days_ago=4)
    news(store, action, on=(TODAY - timedelta(days=6)).isoformat(), text="Thanks", non_answer=True)
    row = next(x for x in section(env, owner).actions if x["id"] == action)
    assert row["still_waiting"] is None


def reply_request(store, question, *, state="done", dismissed=False, day=TODAY):
    with store.transaction() as tx:
        source = tx.create(
            "source",
            {
                "received_at": datetime(day.year, day.month, day.day, 9, tzinfo=UTC).isoformat(),
                "kind": "pasted",
                "title": "Their reply",
                "content_hash": "h",
                "trust": "untrusted",
            },
            _WRITE,
        )
        return tx.create(
            "request",
            {
                "task": "x",
                "state": state,
                "dismissed": dismissed,
                "answers": question,
                "source": source.id,
                "origin": "pm",
                "created_at": NOW.isoformat(),
            },
            _WRITE,
        ).id, source.id


def test_a_question_whose_reply_was_read_and_left_it_open_says_still_waiting(env):
    _, cfg, store = env
    q, person = sent_question(env, days_ago=3)
    reply_request(store, q, state="queued")
    assert next(x for x in section(env, person).questions if x["id"] == q)["still_waiting"] is None, "not read yet"
    reply_request(store, q, dismissed=True)
    assert next(x for x in section(env, person).questions if x["id"] == q)["still_waiting"] is None
    _, source = reply_request(store, q)
    heard = next(x for x in section(env, person).questions if x["id"] == q)["still_waiting"]
    assert heard["source"] == source and heard["on"] == TODAY.isoformat() and heard["source_title"] == "Their reply"
    _set(store, "question", q, status="answered", answer="Friday")
    assert q not in [x["id"] for x in section(env, person).questions]


# ---- B6b.4: the next touch from dates and evidence ----


def test_the_next_touch_names_the_day_the_rule_says_and_what_it_rests_on(env):
    _, cfg, store = env
    wait = cfg.ui.followups.question_after_days
    q, person = sent_question(env, days_ago=1)
    row = next(x for x in section(env, person).questions if x["id"] == q)
    assert row["next_touch"] == (TODAY - timedelta(days=1) + timedelta(days=wait)).isoformat()
    assert str(wait) in row["next_touch_why"] and "No word since" in row["next_touch_why"]
    _set(store, "question", q, sent_at=(NOW - timedelta(days=wait + 2)).isoformat())
    due = next(x for x in section(env, person).questions if x["id"] == q)
    assert due["chase_due"] and due["next_touch"] == TODAY.isoformat()


def test_an_action_next_touch_rests_on_its_due_date_window(env):
    _, cfg, _ = env
    rule = cfg.ui.followups
    due = TODAY + timedelta(days=rule.action_due_within_days + 10)
    action, owner = told_action(env, days_ago=1, due=due)
    row = next(x for x in section(env, owner).actions if x["id"] == action)
    assert row["next_touch"] == (due - timedelta(days=rule.action_due_within_days)).isoformat()
    assert "Due" in row["next_touch_why"]


def test_something_unsent_or_deferred_has_no_next_touch(env):
    _, cfg, store = env
    q, person = sent_question(env, days_ago=1)
    defer(env, "question", q)
    assert next(x for x in section(env, person).later if x["id"] == q)["next_touch"] is None


# ---- B6b.5: nothing chases stale work ----


def test_a_dropped_sent_question_is_not_chased(env):
    _, cfg, store = env
    q, person = sent_question(env, days_ago=cfg.ui.followups.question_after_days + 5)
    assert nudge_lines(env, person)
    _set(store, "question", q, status="dropped")
    after = [s for s in sections(store, cfg, TODAY) if s.person == person]
    assert not [x for s in after for x in (*s.questions, *s.later) if x["id"] == q]
    assert all(s.nudge is None or q not in s.nudge.question_ids for s in after)
    assert not [x for x in nudge_lines(env, person) if q in x.questions]


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_a_done_or_dropped_action_is_not_chased(env, status):
    _, cfg, store = env
    action, owner = told_action(env, days_ago=cfg.ui.followups.undated_after_days + 5)
    assert [x for x in nudge_lines(env, owner) if action in x.actions]
    _set(store, "action", action, status=status)
    after = [s for s in sections(store, cfg, TODAY) if s.person == owner]
    assert not [a for s in after for a in (*s.actions, *s.later_actions) if a["id"] == action]
    assert all(s.nudge is None or action not in s.nudge.action_ids for s in after)
    assert not [x for x in nudge_lines(env, owner) if action in x.actions]
    assert action not in [x.action for x in promises.waiting_on(store, cfg, TODAY)]


def test_a_deferred_item_before_its_time_yields_no_nudge_line_and_no_waiting_row_needing_a_chase(env):
    _, cfg, store = env
    action, owner = told_action(env, days_ago=cfg.ui.followups.undated_after_days + 5)
    q, qperson = sent_question(env, days_ago=cfg.ui.followups.question_after_days + 5)
    defer(env, "action", action)
    defer(env, "question", q)
    for person, item in ((owner, action), (qperson, q)):
        s = section(env, person)
        assert s.nudge is None or item not in (*s.nudge.action_ids, *s.nudge.question_ids)
        assert not [x for x in (*s.actions, *s.questions) if x["id"] == item and x["chase_due"]]
        assert not [x for x in nudge_lines(env, person) if item in (*x.actions, *x.questions)]


# ---- through the routes: Defer from Follow-ups holds the item on Today and Follow-ups, with Undo ----


def test_defer_through_the_route_holds_the_item_on_todays_nudge_and_follow_ups_until_its_day_and_undo_brings_it_back(
    api,
):
    from tests.test_on_hold_and_follow_ups import _set as set_action
    from tests.test_on_hold_and_follow_ups import local_day, zone

    client, base, store, cfg = api
    today = local_day(datetime.now(UTC), zone(cfg))
    pm = cfg.workspace.user.person
    action = next(
        a
        for a in store.read().list("action")
        if a.data["status"] == "open" and a.data.get("owners") and a.data["owners"][0]["person"] != pm
    )
    owner = action.data["owners"][0]["person"]
    old = (today - timedelta(days=cfg.ui.followups.undated_after_days + 3)).isoformat()
    set_action(store, action.id, told={owner: old}, due=None)

    def waiting():
        mine = [s for s in client.get(f"{base}/followups").json() if s["person"] == owner]
        rows = [a for s in mine for a in s["actions"]]
        later = [a for s in mine for a in s["later_actions"]]
        lines = client.get(f"{base}/today/queue").json()
        nudged = [a for x in lines if x["key"] == f"nudge:{owner}" for a in x["actions"]]
        return [a["id"] for a in rows], later, nudged

    rows, later, nudged = waiting()
    assert action.id in rows and not later and action.id in nudged
    days = [d["days"] for s in client.get(f"{base}/followups").json() for d in s["defer_days"]]
    assert days and set(days) == set(cfg.steward.people.snooze_days) - {0}
    until = (today + timedelta(days=days[0])).isoformat()
    refused = client.post(f"{base}/actions/{action.id}/defer", json={"until": today.isoformat()})
    assert refused.status_code == 422
    done = client.post(f"{base}/actions/{action.id}/defer", json={"until": until})
    assert done.status_code == 200 and done.json()["until"] == until
    rows, later, nudged = waiting()
    assert action.id not in rows and action.id not in nudged
    assert [(a["id"], a["held_until"], a["deferral_signal"]) for a in later] == [
        (action.id, until, done.json()["signal"])
    ]
    assert client.post(f"{base}/suggestions/not-now/{done.json()['signal']}/undo").status_code == 200
    rows, later, nudged = waiting()
    assert action.id in rows and not later and action.id in nudged


# ---- The "To send" row seen on Later in the put-off journey: where it comes from ----


@pytest.mark.usefixtures("in_november")  # a working day: nobody is asked again on a day off
def test_on_the_put_off_journeys_seed_a_to_do_never_sent_and_overdue_is_not_put_off_and_routes_to_to_send(env):
    """Traces the row the put-off journey showed on Later under the person's "due soon" band: a to-do of theirs that was
    never sent and is overdue. It has no deferral, so it stays a To send row in `actions` (the band shows it on every
    tab, design 7.5 "Due soon, on every tab", with Show message opening To send); only the to-do actually put off is in
    `later_actions`, and when its deferral is taken back it returns to Waiting, never to To send."""
    from engine.followups import sections_by_side
    from engine.today import zone
    from tests.e2e_waiting import seed_waiting

    _, cfg, store = env
    seeded = seed_waiting(store, cfg)
    today = datetime.now(UTC).astimezone(zone(cfg)).date()
    guest = seeded["guest"]["id"]
    made = deferral.defer(
        store, cfg, "action", seeded["action"]["id"], today + timedelta(days=1), today, datetime.now(UTC)
    )

    mine = [s for s in sections_by_side(store, cfg, today) if s.person == guest]
    held = deferral.put_off(store.read(), today)
    never_sent = [a for s in mine for a in s.actions if a["to_send"] and a["due"] and a["due"] < today.isoformat()]
    assert never_sent, "the seed's person has an overdue to-do never sent (the row seen on Later)"
    for row in never_sent:
        assert row["id"] not in held and row["deferral_signal"] is None, "it has no active deferral"
        assert row["id"] not in [a["id"] for s in mine for a in s.later_actions], "it is not routed to Later"
        assert not row["told"], "it waits on the person to send it: To send"
    assert [a["id"] for s in mine for a in s.later_actions] == [seeded["action"]["id"]], (
        "only what was put off is on Later"
    )

    assert suggestions.take_back(store, made)
    back = [a for s in sections_by_side(store, cfg, today) if s.person == guest for a in s.actions]
    row = next(a for a in back if a["id"] == seeded["action"]["id"])
    assert not row["to_send"] and row["chase_due"], "taken back, it returns to Waiting on them, followed up now"
    after_day = [
        a for s in sections_by_side(store, cfg, today + timedelta(days=1)) if s.person == guest for a in s.actions
    ]
    assert not next(a for a in after_day if a["id"] == seeded["action"]["id"])["to_send"]
