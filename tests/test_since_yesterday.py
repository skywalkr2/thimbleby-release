"""What changed since yesterday (design 6.32 "Dependability", 6.35): everything the assistant or a rule did to the
person's records since the start of the previous day on their clock (or since they last looked, whichever is later),
newest first, one entry per record, each with what was done, the record's words, the reason with the quote and who said
it, whether the person has seen it, and the change and op for Undo. The person's own changes and held items are not
listed. One Today line, "Look over what changed since yesterday", counts what is unseen; opening the list marks it
seen. Names, ids and texts come from the fixtures."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import since_yesterday
from engine.applier import Context, Inputs, apply_changeset, undo
from engine.names import People
from engine.ops import CHANGESET
from engine.records import REGISTRY
from engine.storage import Store, WriteContext
from engine.today_queue import queue
from engine.watch import refresh
from engine.workspace import init_workspace
from tests.batch_lines import every_batch
from tests.conftest import DEMO_B, fixture_records
from tests.test_set_aside import LISTS, mail
from tests.test_set_aside import make as make_mail

_TEST = WriteContext(actor="pm", trust="trusted", op="test.since-yesterday")
TOKEN = "since-yesterday-token"
ZONE = "America/Los_Angeles"
# 9:00 AM on October 19 in Los Angeles. The previous day began at 7:00 UTC on October 18.
NOW = datetime(2026, 10, 19, 16, 0, tzinfo=UTC)
START = datetime(2026, 10, 18, 7, 0, tzinfo=UTC)
BEFORE = datetime(2026, 10, 18, 6, 30, tzinfo=UTC)  # 11:30 PM on October 17 there: the day before yesterday
ADDED_AT = datetime(2026, 10, 18, 15, 0, tzinfo=UTC)
CLOSED_AT = datetime(2026, 10, 18, 19, 0, tzinfo=UTC)
MOVED_AT = datetime(2026, 10, 19, 1, 0, tzinfo=UTC)
ASIDE_AT = datetime(2026, 10, 19, 8, 0, tzinfo=UTC)
OWN_AT = datetime(2026, 10, 19, 9, 0, tzinfo=UTC)
PEOPLE = fixture_records(DEMO_B, "person")
ACTIONS = fixture_records(DEMO_B, "action")
ME = next(p for p in PEOPLE if p["id"] == "PER-1")
SENDER = next(p for p in PEOPLE if p["role"] == "Editor")
ENV = {"COCKPIT__WORKSPACE__USER__TIMEZONE": ZONE}


def an_action(owner: str) -> dict:
    return next(a for a in ACTIONS if a.get("status", "open") == "open" and a["owners"][0]["person"] == owner)


MINE = an_action(ME["id"])  # the person's own open action
THEIRS = next(a for a in ACTIONS if a.get("status", "open") == "open" and a["owners"][0]["person"] != ME["id"])
FLOOR_PLAN = "Send the floor plan to the venue"
FLOOR_QUOTE = "I will send the floor plan to the venue this week"
CLOSE_QUOTE = f"{THEIRS['text'].lower()} this morning, it is done"
MOVE_QUOTE = f"{MINE['text'].lower()} by October 30 instead"


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env=ENV)
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()


def a_source(store, *, author: str, by_you: bool = False, key: str = "k") -> str:
    with store.transaction() as tx:
        return tx.create(
            "source",
            {
                "received_at": NOW.isoformat(),
                "kind": "watched:mailbox",
                "title": "A message",
                "content_hash": "0" * 64,
                "trust": "untrusted",
                "watched": {
                    "source": "inbox",
                    "key": f"<{key}@example.com>",
                    "change": "new",
                    "author": author,
                    "by_you": by_you,
                    "by_us": False,
                },
            },
            _TEST,
        ).id


def apply_at(
    env,
    ops,
    at,
    *,
    quote_in: str,
    author: str | None = None,
    by_you: bool = False,
    origin="input",
    key="k",
    source=None,
):
    """Apply ops at a given moment as the assistant does for an input that says `quote_in` (a message from `author`),
    or as the person's own note. Returns the changeset's id."""
    ws, cfg, store = env
    if source is None and origin == "input":
        source = a_source(store, author=author or SENDER["full_name"], by_you=by_you, key=key)
    with store.transaction() as tx:
        fields = {"task": "notes", "origin": origin, "state": "done", "created_at": at.isoformat()}
        request = tx.create("request", {**fields, **({"source": source} if source else {})}, _TEST).id
    own = origin == "pm"
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        tuple(store.plugins.ops),
        Inputs(request, source, quote_in, "", "trusted" if own else "untrusted"),
        actor="pm" if own else "assistant",
        confirmed_by_pm=own,
    )
    changeset = CHANGESET.validate_python({"ops": ops}, context={"op_models": store.plugins.ops})
    return apply_changeset(changeset, [], ctx, run=None, now=at)


def add_op(text=FLOOR_PLAN, quote=FLOOR_QUOTE, **more) -> dict:
    return {"op": "action.add", "text": text, "owners": [ME["id"]], "evidence": {"quote": quote}, **more}


def close_op(action: dict = THEIRS, quote=CLOSE_QUOTE) -> dict:
    return {"op": "action.close", "id": action["id"], "evidence": {"quote": quote}}


def move_op(action: dict = MINE, quote=MOVE_QUOTE) -> dict:
    return {"op": "action.move", "id": action["id"], "due": "2026-10-30", "evidence": {"quote": quote}}


def entries(env, now=NOW):
    ws, cfg, store = env
    return since_yesterday.build(ws, store.read(), cfg, People(store, cfg), now)


def acts(plan) -> list[tuple[str, str]]:
    return [(e.act, e.title) for e in plan.entries]


def line_of(env, now=NOW):
    ws, cfg, store = env
    return next((x for x in queue(ws, store, cfg, now) if x.kind == "since_yesterday"), None)


def a_day(env):
    """The day the brief describes: a promise added, one closed by an input, one moved, mail set aside and a change the
    person made themselves, with one more promise added the evening before the window began. Returns the changesets."""
    ws, cfg, store = env
    apply_at(
        env,
        [add_op("Order the flowers for the launch", "I will order the flowers for the launch")],
        BEFORE,
        quote_in="I will order the flowers for the launch",
        key="before",
    )
    made = {
        "added": apply_at(env, [add_op()], ADDED_AT, quote_in=f"Hello. {FLOOR_QUOTE}. Thanks.", key="added"),
        "closed": apply_at(
            env,
            [close_op()],
            CLOSED_AT,
            quote_in=f"Sent {CLOSE_QUOTE}.",
            author=ME["full_name"],
            by_you=True,
            key="closed",
        ),
        "moved": apply_at(
            env,
            [move_op()],
            MOVED_AT,
            quote_in=f"Moving to {MOVE_QUOTE}.",
            author=ME["full_name"],
            by_you=True,
            key="moved",
        ),
    }
    own = next(
        a
        for a in ACTIONS
        if a["id"] not in (MINE["id"], THEIRS["id"])
        and a.get("status", "open") == "open"
        and a["owners"][0]["person"] == ME["id"]
    )
    drop = {"op": "action.drop", "id": own["id"], "reason": "Not needed", "evidence": {"quote": own["text"]}}
    made["own"] = apply_at(env, [drop], OWN_AT, quote_in=own["text"], origin="pm")
    return made


# ---- the list -------------------------------------------------------------------------------------------------------


def test_the_list_holds_what_the_assistant_did_newest_first_with_quotes_and_reporters_and_not_the_persons_own(env):
    made = a_day(env)
    plan = entries(env)
    assert [(e.act, e.title) for e in plan.entries] == [
        ("moved", MINE["text"]),
        ("closed", THEIRS["text"]),
        ("added", FLOOR_PLAN),
    ]
    moved, closed, added = plan.entries
    assert (added.quote, added.said_by, added.said_by_name, added.because) == (
        FLOOR_QUOTE,
        SENDER["id"],
        SENDER["full_name"],
        "said",
    )
    assert (closed.quote, closed.said_by, closed.by_you) == (CLOSE_QUOTE, ME["id"], True)
    assert (moved.quote, moved.day) == (MOVE_QUOTE, "2026-10-30")
    assert [(e.changeset, e.op) for e in plan.entries] == [(made["moved"], 0), (made["closed"], 0), (made["added"], 0)]
    assert all(e.record is not None and e.record[0] == "action" for e in plan.entries)
    assert (plan.since, plan.until) == (START, NOW)
    assert made["own"] not in {e.changeset for e in plan.entries}


def test_a_reader_that_only_counts_gets_the_same_entries_without_working_out_who_said_each(env, monkeypatch):
    """Today's line counts and dates the entries and never names who said them, so it asks for them unnamed: the same
    entries, in the same order, and the work of naming each speaker is never done (S-1174)."""
    a_day(env)
    named = entries(env)
    assert any(e.said_by_name for e in named.entries)

    def never(*args, **kwargs):
        raise AssertionError("who said it was worked out for a reader that does not use it")

    monkeypatch.setattr(since_yesterday, "_who", never)
    ws, cfg, store = env
    plain = since_yesterday.build(ws, store.read(), cfg, People(store, cfg), NOW, with_names=False)
    blank = {"said_by": None, "said_by_name": None, "by_you": False}
    assert plain.entries == [replace(e, **blank) for e in named.entries]
    assert plain.counts() == named.counts()


def test_a_set_aside_mail_is_listed_with_the_rules_reason_and_undo_that_puts_it_back(tmp_path):
    ws, _, store = make_mail(tmp_path, [mail("by-rule", f"a@{LISTS}", bulk=True)])
    cfg = ws.config(env=ENV)
    try:
        refresh(ws, store, cfg, "m", ASIDE_AT)
        (entry,) = since_yesterday.build(ws, store.read(), cfg, People(store, cfg), NOW).entries
        snapshot = next(s for s in store.read().list("snapshot"))
        assert (entry.act, entry.because, entry.undo) == ("set_aside", "sorting", "set_aside")
        assert entry.title == snapshot.data["title"] and entry.reason and entry.snapshot == snapshot.id
        assert entry.version == snapshot.version and not entry.seen
    finally:
        store.close()


def test_since_yesterday_and_the_set_aside_list_count_the_same_set_aside_mail(tmp_path):
    """A mail the person confirmed, or that left its mailbox, is no longer on Handled for you's Set aside list, so Since
    yesterday does not count it either: "1 message set aside since yesterday" opens a list that holds it."""
    from engine import handled
    from engine import set_aside as folder

    ws, _, store = make_mail(tmp_path, [mail(f"by-rule-{n}", f"a@{LISTS}", bulk=True) for n in range(3)])
    cfg = ws.config(env=ENV)
    try:
        refresh(ws, store, cfg, "m", ASIDE_AT)
        kept, confirmed, gone = sorted(s.id for s in store.read().list("snapshot"))
        folder.confirm_items(store, [confirmed], NOW)
        snap = store.read().get("snapshot", gone)
        with store.transaction() as tx:
            tx.update("snapshot", gone, {"gone": True}, _TEST, read_version=snap.version)
        found = since_yesterday.build(ws, store.read(), cfg, People(store, cfg), NOW)
        listed = {e.snapshot for e in found.entries if e.act == "set_aside"}
        on_the_tab = {row["id"] for row in handled.rows(ws, store, cfg, "set_aside", NOW)}
        assert listed == on_the_tab == {kept}
        assert {e.snapshot for e in found.unseen if e.act == "set_aside"} == {kept}
    finally:
        store.close()


def test_mail_set_aside_alone_makes_no_line_on_today_because_it_is_not_a_change_to_the_work(tmp_path):
    ws, _, store = make_mail(tmp_path, [mail(f"by-rule-{n}", f"a@{LISTS}", bulk=True) for n in range(3)])
    cfg = ws.config(env=ENV)
    try:
        refresh(ws, store, cfg, "m", ASIDE_AT)
        found = since_yesterday.build(ws, store.read(), cfg, People(store, cfg), NOW)
        assert [e.act for e in found.unseen] == ["set_aside"] * 3  # the list still has them, for its summary row
        assert next((x for x in queue(ws, store, cfg, NOW) if x.kind == "since_yesterday"), None) is None
    finally:
        store.close()


def test_a_change_a_rule_closed_before_the_assistant_read_it_is_listed_as_closed_by_a_rule(tmp_path):
    from tests.test_silent_closes import closed_by_a_rule

    ws, cfg, store, request = closed_by_a_rule(tmp_path)
    try:
        cfg = ws.config(env=ENV)
        created = store.read().get("request", request).data["created_at"]
        found = since_yesterday.build(
            ws, store.read(), cfg, People(store, cfg), datetime.fromisoformat(str(created)) + timedelta(hours=1)
        )
        (entry,) = found.entries
        assert (entry.act, entry.because, entry.undo, entry.request) == ("closed", "rule", "closer_look", request)
        assert entry.reason and "spacing" in entry.reason and not entry.seen
    finally:
        store.close()


def test_a_repeat_of_an_open_promise_is_listed_as_merged_into_it(env):
    """Only an exact repeat of one input is folded by a rule (P110 J4); a like promise from another input is the
    assistant's call."""
    ws, cfg, store = env
    owed = {"promised_to": [SENDER["id"]]}
    read_once = a_source(store, author=SENDER["full_name"], key="first")
    first = apply_at(env, [add_op(**owed)], ADDED_AT - timedelta(days=3), quote_in=FLOOR_QUOTE, source=read_once)
    again = apply_at(env, [add_op(**owed)], ADDED_AT, quote_in=FLOOR_QUOTE, source=read_once)
    (action,) = [a for a in store.read().list("action") if a.data["text"] == FLOOR_PLAN]
    (entry,) = entries(env).entries
    assert (entry.act, entry.title, entry.record, entry.changeset) == (
        "merged",
        FLOOR_PLAN,
        ("action", action.id),
        again,
    )
    assert first != again


def test_news_on_a_promise_is_listed_as_news_heard_with_what_was_heard(env):
    ws, cfg, store = env
    op = {
        "op": "action.news",
        "id": THEIRS["id"],
        "text": "The proofs are at the printer",
        "evidence": {"quote": CLOSE_QUOTE},
    }
    apply_at(env, [op], ADDED_AT, quote_in=CLOSE_QUOTE)
    (entry,) = entries(env).entries
    assert (entry.act, entry.title, entry.detail) == ("news", THEIRS["text"], "The proofs are at the printer")


def test_a_promise_added_then_closed_is_one_entry_the_newest(env):
    ws, cfg, store = env
    apply_at(env, [add_op()], ADDED_AT, quote_in=FLOOR_QUOTE, key="a")
    (action,) = [a for a in store.read().list("action") if a.data["text"] == FLOOR_PLAN]
    quote = f"{FLOOR_PLAN.lower()} is done"
    apply_at(
        env,
        [close_op({"id": action.id}, quote)],
        CLOSED_AT,
        quote_in=quote,
        author=ME["full_name"],
        by_you=True,
        key="b",
    )
    (entry,) = entries(env).entries
    assert (entry.act, entry.title) == ("closed", FLOOR_PLAN)


def test_a_promise_waiting_for_an_owner_and_an_op_released_from_held_are_not_listed(env):
    ws, cfg, store = env
    apply_at(env, [{**add_op(), "owners": []}], ADDED_AT, quote_in=FLOOR_QUOTE)
    held = apply_at(env, [close_op()], CLOSED_AT, quote_in=CLOSE_QUOTE)
    assert [o["status"] for o in store.read().get("changeset", held).data["ops"]] == ["held"]
    assert entries(env).entries == []  # the held close has its own line
    from engine.applier import release

    release(store, cfg, held, 0)  # the person kept it: their own decision
    assert entries(env).entries == []


# ---- the window -----------------------------------------------------------------------------------------------------


def test_the_window_starts_at_the_beginning_of_the_previous_day_on_the_persons_clock(env):
    ws, cfg, store = env
    assert since_yesterday.window_start(cfg, NOW, None) == START
    summer = datetime(2026, 3, 9, 16, 0, tzinfo=UTC)  # the clocks changed on March 8 in Los Angeles
    assert since_yesterday.window_start(cfg, summer, None) == datetime(2026, 3, 8, 8, 0, tzinfo=UTC)


def test_a_change_at_11_30_pm_the_day_before_yesterday_is_outside_and_just_after_midnight_is_inside(env):
    ws, cfg, store = env
    apply_at(
        env,
        [add_op("Order the flowers for the launch", "order the flowers")],
        BEFORE,
        quote_in="order the flowers",
        key="out",
    )
    apply_at(env, [add_op()], START + timedelta(minutes=30), quote_in=FLOOR_QUOTE, key="in")
    assert acts(entries(env)) == [("added", FLOOR_PLAN)]


def test_the_window_starts_at_the_last_look_when_that_is_later(env):
    a_day(env)
    ws, cfg, store = env
    since_yesterday.mark_seen(store, cfg, ADDED_AT + timedelta(minutes=1))
    assert [e.act for e in entries(env).entries] == ["moved", "closed"]
    since_yesterday.mark_seen(store, cfg, CLOSED_AT + timedelta(minutes=1))
    assert [e.act for e in entries(env).entries] == ["moved"]


# ---- seen, and the Today line ---------------------------------------------------------------------------------------


def test_nothing_unseen_means_no_line_and_a_day_of_changes_is_one_line_with_counts(env):
    ws, cfg, store = env
    assert line_of(env) is None
    a_day(env)
    line = line_of(env)
    # The close the assistant read from the person's own sent mail is theirs, so it is listed as seen and not counted.
    assert (line.group, line.kind, line.count, line.key) == ("review", "since_yesterday", 2, "since_yesterday")
    assert line.outcome == {"added": 1, "moved": 1}


def test_on_the_day_the_app_is_set_up_the_line_never_speaks_of_yesterday(env, monkeypatch):
    """S-3120"""
    import engine.storage.store as storage

    ws, cfg, store = env
    a_day(env)
    for began, state in ((NOW, "first_day"), (NOW - timedelta(days=1), None), (None, None)):
        found = began.isoformat() if began else None
        monkeypatch.setattr(storage.Tx, "ledger_began", lambda _self, at=found: at)
        assert line_of(env).state == state


def test_two_unseen_entries_make_the_line_with_a_count_of_two(env):
    """The reviewer's two-entry case: two things done on the person's behalf are one line on Today that says two."""
    ws, cfg, store = env
    apply_at(env, [add_op()], ADDED_AT, quote_in=f"Hello. {FLOOR_QUOTE}. Thanks.", key="added")
    apply_at(
        env,
        [move_op()],
        MOVED_AT,
        quote_in=f"Moving to {MOVE_QUOTE}.",
        author=ME["full_name"],
        by_you=True,
        key="moved",
    )
    line = line_of(env)
    assert (line.kind, line.count) == ("since_yesterday", 2)


def test_a_to_do_the_review_lines_already_hold_is_not_counted_again_and_the_line_goes_when_that_was_all(env):
    """What a batch on Today holds to look over is not repeated in a second list (the reviewer's H1): while the batch
    waits, its new to-dos are left out of the line's count; once the person confirms it, the line counts them again."""
    ws, cfg, store = env
    changeset = apply_at(env, [add_op()], ADDED_AT, quote_in=f"Hello. {FLOOR_QUOTE}. Thanks.", key="added")
    request = store.read().get("changeset", changeset).data["request"]
    with store.transaction() as tx:
        waiting = tx.get("request", request)
        tx.update("request", request, {"state": "review", "changeset": changeset}, _TEST, read_version=waiting.version)
    lines = every_batch(ws, store, cfg, NOW)
    assert any(x.kind == "review" for x in lines)  # the batch Handled lists holds the to-do
    assert line_of(env) is None  # so no second line repeats it
    # With something else done, the line counts only what the review lines don't hold.
    # A close read from the person's own sent mail is theirs and never counted, so the other change here is a move.
    apply_at(
        env, [move_op()], MOVED_AT, quote_in=f"Moving to {MOVE_QUOTE}.", author=ME["full_name"], by_you=True, key="m"
    )
    line = line_of(env)
    assert (line.count, line.outcome) == (1, {"moved": 1})


def test_the_line_is_in_the_review_group_with_the_other_things_to_look_over_and_not_under_at_risk(env):
    ws, cfg, store = env
    a_day(env)
    lines = queue(ws, store, cfg, NOW)
    assert "since_yesterday" in [x.kind for x in lines if x.group == "review"]
    assert "since_yesterday" not in [x.kind for x in lines if x.group == "risk"]


def test_opening_the_list_marks_it_seen_the_line_goes_and_a_new_change_brings_it_back(env):
    ws, cfg, store = env
    a_day(env)
    shown = entries(env)
    # moved, closed (read from the person's own sent mail, so theirs and seen), added
    assert [e.seen for e in shown.entries] == [False, True, False]
    since_yesterday.mark_seen(store, cfg, shown.until)
    assert line_of(env) is None
    assert since_yesterday.looked_at(store.read(), ME["id"]) == NOW
    later = NOW + timedelta(hours=1)
    apply_at(
        env,
        [add_op("Order the flowers for the launch", "order the flowers")],
        later,
        quote_in="order the flowers",
        key="new",
    )
    line = line_of(env, later + timedelta(minutes=5))
    assert (line.count, line.outcome) == (1, {"added": 1})
    # A change that arrives after the list was drawn is not swallowed by marking what was drawn.
    since_yesterday.mark_seen(store, cfg, NOW)
    assert since_yesterday.looked_at(store.read(), ME["id"]) == NOW  # an older mark never moves the look back
    assert line_of(env, later + timedelta(minutes=5)).count == 1


def test_the_look_is_one_small_record_per_person_that_only_moves_forward(env):
    ws, cfg, store = env
    since_yesterday.mark_seen(store, cfg, NOW)
    since_yesterday.mark_seen(store, cfg, NOW + timedelta(hours=2))
    since_yesterday.mark_seen(store, cfg, NOW + timedelta(hours=1))
    (found,) = store.read().list("look")
    assert (found.data["person"], datetime.fromisoformat(str(found.data["at"]))) == (ME["id"], NOW + timedelta(hours=2))
    assert "look" in REGISTRY


def test_a_close_the_person_looked_over_is_listed_as_seen_and_no_longer_counts(env):
    from engine.dispatcher import looks_good

    made = a_day(env)
    ws, cfg, store = env
    looks_good(store, made["closed"])
    plan = entries(env)
    assert {e.act: e.seen for e in plan.entries} == {"moved": False, "closed": True, "added": False}
    assert line_of(env).outcome == {"added": 1, "moved": 1}


# ---- Undo -----------------------------------------------------------------------------------------------------------


def test_undo_from_a_row_restores_the_record_and_the_row_leaves_the_list(env):
    made = a_day(env)
    ws, cfg, store = env
    closed = next(e for e in entries(env).entries if e.act == "closed")
    assert store.read().get("action", THEIRS["id"]).data["status"] == "done"
    report = undo(store, closed.changeset, [closed.op])
    assert report.restored == [closed.op]
    assert store.read().get("action", THEIRS["id"]).data["status"] == "open"
    assert [e.act for e in entries(env).entries] == ["moved", "added"]
    assert closed.changeset == made["closed"]


# ---- what the line says is what was done then -----------------------------------------------------------------------


def by_hand(store, action_id: str, fields: dict, op: str = "action.edit", actor: str = "pm") -> None:
    with store.transaction() as tx:
        cur = tx.get("action", action_id)
        tx.update(
            "action", action_id, fields, WriteContext(actor=actor, trust="trusted", op=op), read_version=cur.version
        )


def test_a_move_keeps_the_day_it_gave_and_says_the_person_changed_it_since(env):
    ws, cfg, store = env
    cs = apply_at(env, [move_op()], MOVED_AT, quote_in=f"Moving to {MOVE_QUOTE}.", key="moved")
    (before,) = entries(env).entries
    assert (before.day, before.changed_since, before.undo) == ("2026-10-30", None, "changeset")
    by_hand(store, MINE["id"], {"due": "2027-01-20"})
    (entry,) = entries(env).entries
    assert (entry.act, entry.day) == ("moved", "2026-10-30"), "the day the assistant gave, not the one it has now"
    assert (entry.changed_since, entry.undo) == ("you", None)
    assert entry.record == ("action", MINE["id"]), "Open is still there"
    report = undo(store, cs, [entry.op])
    assert not report.restored, "the Undo that isn't offered would have been refused"
    # Put back to the day the assistant gave, it is what the line says again.
    by_hand(store, MINE["id"], {"due": "2026-10-30"})
    (again,) = entries(env).entries
    assert (again.changed_since, again.undo) == (None, "changeset")


def test_a_change_to_something_else_on_the_to_do_leaves_the_line_and_its_undo(env):
    _, _, store = env
    apply_at(env, [move_op()], MOVED_AT, quote_in=f"Moving to {MOVE_QUOTE}.", key="moved")
    by_hand(store, MINE["id"], {"notes": "Bring two copies"})
    (entry,) = entries(env).entries
    assert (entry.changed_since, entry.undo) == (None, "changeset")


def test_a_change_the_assistant_or_a_rule_made_since_is_not_said_to_be_the_persons(env):
    _, _, store = env
    apply_at(env, [move_op()], MOVED_AT, quote_in=f"Moving to {MOVE_QUOTE}.", key="moved")
    by_hand(store, MINE["id"], {"due": "2026-11-05"}, op="calendar.keep", actor="engine")
    from engine.closes import changesets_since

    # The rule's own later move is the newest thing done to it, so the older one is found through its change.
    (cs,) = changesets_since(store.read(), START)
    written = since_yesterday._written(store.read(), cs, 0, "action", MINE["id"])
    assert since_yesterday._changed_since(store.read(), store.read().get("action", MINE["id"]), written) == "other"


def test_a_close_the_person_took_back_is_no_close_anywhere(env):
    from engine import closes
    from engine.open_items import reopen_in, take_back_reopen

    _, cfg, store = env
    said = {"quote_in": f"Sent {CLOSE_QUOTE}.", "author": ME["full_name"], "by_you": True, "key": "closed"}
    apply_at(env, [close_op()], CLOSED_AT, **said)
    assert [e.act for e in entries(env).entries] == ["closed"]
    with store.transaction() as tx:
        reopen_in(tx, cfg, tx.get("action", THEIRS["id"]))
    assert entries(env).entries == [], "an open to-do is not listed as closed"
    assert closes.collect(store.read()) == []
    take_back_reopen(store, THEIRS["id"])
    (entry,) = entries(env).entries
    assert (entry.act, entry.quote, entry.undo) == ("closed", CLOSE_QUOTE, "changeset"), "and it is one again"


def test_a_to_do_reopened_and_then_done_by_the_person_is_not_the_assistants_close(env):
    from engine import closes

    _, _, store = env
    said = {"quote_in": f"Sent {CLOSE_QUOTE}.", "author": ME["full_name"], "by_you": True, "key": "closed"}
    apply_at(env, [close_op()], CLOSED_AT, **said)
    by_hand(store, THEIRS["id"], {"status": "open"}, op="done.reopen")
    by_hand(store, THEIRS["id"], {"status": "done"}, op="done")
    assert entries(env).entries == [] and closes.collect(store.read()) == []


def test_a_to_do_that_followed_its_meeting_twice_is_listed_with_the_day_each_rule_gave(env):
    """The rule that keeps a to-do on its meeting's day writes no change, so its line reads its own ledger entry."""
    _, _, store = env
    by_hand(store, MINE["id"], {"due": "2026-10-27"}, op=since_yesterday.CALENDAR_RULE, actor="engine")
    now = datetime.fromisoformat(store.clock()) + timedelta(minutes=1)
    (entry,) = entries(env, now).entries
    assert (entry.act, entry.day, entry.changed_since) == ("moved", "2026-10-27", None)
    by_hand(store, MINE["id"], {"due": "2027-01-20"})
    (entry,) = entries(env, now + timedelta(minutes=1)).entries
    assert (entry.day, entry.changed_since) == ("2026-10-27", "you")


# ---- changes made by rules ------------------------------------------------------------------------------------------


def test_a_promise_whose_date_followed_its_meeting_is_listed_as_moved_by_a_rule(env):
    ws, cfg, store = env
    with store.transaction() as tx:
        event = tx.create(
            "event",
            {
                "title": "Walkthrough",
                "start": "2026-10-25T14:00:00+00:00",
                "end": "2026-10-25T15:00:00+00:00",
                "trust": "trusted",
            },
            # an entry the assistant made from what came in, so the mail that moves it applies (one the person made
            # would wait for their Keep)
            WriteContext(actor="assistant", trust="untrusted", op="test.since-yesterday"),
        ).id
        tx.update(
            "action",
            MINE["id"],
            {"due_event": event, "due": "2026-10-25"},
            _TEST,
            read_version=tx.get("action", MINE["id"]).version,
        )
    quote = "the walkthrough has moved to Tuesday, October 27, 3:00 pm UTC"
    op = {
        "op": "event.set",
        "id": event,
        "start": "2026-10-27T15:00:00+00:00",
        "end": "2026-10-27T16:00:00+00:00",
        "evidence": {"quote": quote},
    }
    cs = apply_at(env, [op], ADDED_AT, quote_in=f"Note: {quote}.", key="meeting")
    (entry,) = entries(env).entries
    assert (entry.act, entry.title, entry.because, entry.day) == ("moved", MINE["text"], "meeting", "2026-10-27")
    assert (entry.changeset, entry.op, entry.quote) == (cs, 0, None)


def test_a_reply_owed_the_assistant_closed_from_the_persons_sent_mail_is_listed_as_their_own_with_its_quote(tmp_path):
    from tests.test_reply_lines import ASKER, SUBJECT, end, make_reply, named, run_notes, sent
    from tests.test_reply_lines import NOW as REPLY_NOW

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env=ENV)
    store = Store(ws.db_path, cfg=cfg)
    try:
        with store.transaction() as tx:
            found = tx.get("person", ME["id"])
            reach = {**found.data.get("how_to_reach", {}), "email": "the.person@example.com"}
            tx.update("person", ME["id"], {"how_to_reach": reach}, _TEST, read_version=found.version)
        env = (ws, cfg, store)
        action = make_reply(env, received=REPLY_NOW - timedelta(hours=5), subject=SUBJECT)
        answer = "The interior proofs ship on November 3."
        source = sent(
            env,
            to=[named(ASKER, ASKER["how_to_reach"]["email"])],
            subject="Re: " + SUBJECT,
            received=REPLY_NOW - timedelta(hours=1),
            body=answer,
        )
        end(env)
        cs_id = run_notes(env, source, [{"op": "action.close", "id": action, "evidence": {"quote": answer}}])
        found = since_yesterday.build(ws, store.read(), cfg, People(store, cfg), REPLY_NOW + timedelta(hours=1))
        (entry,) = found.entries
        assert (entry.act, entry.because, entry.by_you, entry.record) == ("closed", "said", True, ("action", action))
        assert entry.changeset == cs_id and entry.quote == answer
        assert not store.read().get("changeset", cs_id).data.get("by_rule")
    finally:
        store.close()


# ---- the words ------------------------------------------------------------------------------------------------------


def test_the_words_of_the_list_and_the_line_come_from_the_wording_sheet():
    words = json.loads((Path(__file__).parent.parent / "web/src/wording/en.json").read_text(encoding="utf-8"))
    acts_ = ("added", "closed", "moved", "merged", "dropped", "set_aside", "news")
    for act in acts_:
        assert "{title}" in words[f"since.act.{act}"] and "{why}" in words[f"since.act.{act}"], act
        assert words[f"queue.since.count.{act}"].strip(), act
    for key in ("said", "said_you", "said_unknown", "reason", "rule", "sorting", "replied", "meeting", "nothing"):
        assert words[f"since.why.{key}"].strip(), key
    assert words["queue.since.title"] == "Look over what changed since yesterday"
    assert words["since.empty"] == "Nothing new since yesterday, or since you last looked."


# ---- the screen's API -----------------------------------------------------------------------------------------------


@pytest.fixture
def api(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env=ENV, flags={"server.base_path": "/", "storage.backups.automatic": False})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        client.ws, client.cfg, client.store = ws, cfg, app.state.store
        app.state.worker.now = lambda: NOW
        yield client


def test_after_a_day_of_promises_arriving_closing_and_moving_the_line_is_there_and_an_unseen_close_opens_from_it(api):
    env = (api.ws, api.cfg, api.store)
    made = a_day(env)
    line = next(x for x in api.get("/api/today/queue").json() if x["kind"] == "since_yesterday")
    assert (line["group"], line["count"], line["outcome"]) == ("review", 2, {"added": 1, "moved": 1})
    body = api.get("/api/since-yesterday").json()
    assert body["unseen"] == 2 and [e["act"] for e in body["entries"]] == ["moved", "closed", "added"]
    closed = next(e for e in body["entries"] if e["act"] == "closed")
    # Read from the person's own sent mail, the close is theirs: listed, seen, and never among the silent closes.
    assert closed["seen"] is True and closed["quote"] == CLOSE_QUOTE and closed["title"] == THEIRS["text"]
    assert (closed["changeset"], closed["op"], closed["undo"]) == (made["closed"], 0, "changeset")
    assert closed["record"] == {"kind": "action", "id": THEIRS["id"]}
    assert closed["said_by_name"] == ME["full_name"] and closed["by_you"] is True
    assert made["closed"] not in {c["changeset"] for c in api.get("/api/silent-closes").json()["closes"]}
    # Opening the list marks it seen, as of the moment it was drawn: the line goes.
    assert api.post("/api/since-yesterday/seen", json={"until": body["as_of"]}).status_code == 200
    assert not any(x["kind"] == "since_yesterday" for x in api.get("/api/today/queue").json())
    again = api.get("/api/since-yesterday").json()
    assert again["entries"] == [] and again["unseen"] == 0
    # Undo from a row restores the promise.
    done = api.post(f"/api/changesets/{closed['changeset']}/undo", json={"ops": [closed["op"]]})
    assert done.status_code == 200 and done.json()["restored"] == [0]
    assert api.store.read().get("action", THEIRS["id"]).data["status"] == "open"


def test_todays_count_is_what_the_list_it_opens_shows_while_a_batch_waits_with_new_to_dos(api):
    """A batch waits to be looked over with a new to-do, and one more change was made: the line counts the one change,
    and the list it opens holds that one and not the to-do the batch already shows. With only the batch, neither shows
    anything. Once the batch is looked over its to-do is listed, as seen."""
    env = (api.ws, api.cfg, api.store)
    held = apply_at(env, [add_op()], ADDED_AT, quote_in=f"Hello. {FLOOR_QUOTE}. Thanks.", key="added")
    request = api.store.read().get("changeset", held).data["request"]
    with api.store.transaction() as tx:
        waiting = tx.get("request", request)
        tx.update("request", request, {"state": "review", "changeset": held}, _TEST, read_version=waiting.version)

    def both():
        line = next((x for x in api.get("/api/today/queue").json() if x["kind"] == "since_yesterday"), None)
        rows = api.get("/api/since-yesterday").json()["entries"]
        return (line["count"] if line else 0), [(e["act"], e["seen"]) for e in rows]

    assert both() == (0, [])
    apply_at(
        env, [move_op()], MOVED_AT, quote_in=f"Moving to {MOVE_QUOTE}.", author=ME["full_name"], by_you=True, key="m"
    )
    assert both() == (1, [("moved", False)])
    with api.store.transaction() as tx:
        change = tx.get("changeset", held)
        tx.update("changeset", held, {"reviewed": True}, _TEST, read_version=change.version)
    assert both() == (1, [("moved", False), ("added", True)])


def test_an_empty_day_serves_an_empty_list(api):
    body = api.get("/api/since-yesterday").json()
    assert body["entries"] == [] and body["unseen"] == 0
    assert api.post("/api/since-yesterday/seen", json={"until": body["as_of"]}).status_code == 200


# ---- the reads the list makes (S-0834) -------------------------------------------------------------------------------


def _statements_of(store, call) -> list[str]:
    seen: list[str] = []
    store._conn.set_trace_callback(seen.append)
    try:
        call()
    finally:
        store._conn.set_trace_callback(None)
    return [s for s in seen if s.strip().upper() not in ("BEGIN", "ROLLBACK", "COMMIT")]


def test_the_reads_for_the_list_do_not_grow_with_the_changes_in_the_window(env):
    ws, cfg, store = env
    a_day(env)

    def count() -> int:
        def read() -> None:
            with store.read_scope():
                entries(env)

        return len(_statements_of(store, read))

    few = count()
    for number in range(12):
        said = f"Book the room number {number} for the launch"
        apply_at(env, [add_op(said, said)], ADDED_AT, quote_in=said, key=f"more-{number}")
    assert len(entries(env).entries) >= 15
    assert count() <= few + 2, f"{few} statements for a day of 3 changes, {count()} with 12 more"


def test_a_change_from_before_the_window_is_never_read_for_the_list(env):
    ws, cfg, store = env
    a_day(env)
    long_ago = START - timedelta(days=40)
    apply_at(
        env, [add_op("Plan the old trip", "I will plan the old trip")], long_ago, quote_in="I will plan the old trip"
    )
    reads: list[str] = []

    def read() -> None:
        with store.read_scope():
            entries(env)

    reads = _statements_of(store, read)
    assert not any("kind='changeset'" in s and "changeset_created" not in s for s in reads), reads
    assert "Plan the old trip" not in [e.title for e in entries(env).entries]


def test_the_closes_of_a_window_are_the_closes_of_all_time_made_in_it(env):
    from engine import closes

    ws, cfg, store = env
    a_day(env)
    apply_at(env, [add_op("Plan the old trip", "I will plan the old trip")], START - timedelta(days=40), quote_in="x")
    view = store.read()
    narrow = closes.collect(view, START, NOW)
    wide = [c for c in closes.collect(view) if c.when and START <= datetime.fromisoformat(c.when) <= NOW]
    assert [c.ref for c in narrow] == [c.ref for c in wide]
    with store.read_scope():
        scoped = [c.ref for c in closes.collect(store.read(), START, NOW)]
    assert scoped == [c.ref for c in narrow]


#: Mail the person sent, with the message it answers quoted below.
REPLY = """Subject: Re: The cover

{mine}

On Mon, Dec 28, 2026 at 9:14 AM {writer} wrote:
> We don't offer a full transfer of the rights.
> Kind regards
"""


def test_words_in_a_quoted_message_with_no_marks_are_credited_to_nobody(env):
    """S-3221: where the quoted lines carry no mark, the person may have typed between them, so no one is named."""
    ws, cfg, store = env
    with store.transaction() as tx:
        tx.create("person", {"full_name": "Maud Orrin", "how_to_reach": {"email": ["maud@example.com"]}}, _TEST)
    text = REPLY.format(mine="See below.", writer="Maud Orrin <maud@example.com>").replace("\n> ", "\n")
    source = a_source(store, author="me@example.com", by_you=True)
    (ws.sources_dir / f"{'0' * 64}.txt").write_text(text, encoding="utf-8", newline="")
    quote = "We don't offer a full transfer of the rights."
    news = {"op": "action.news", "id": THEIRS["id"], "text": "They don't offer it", "evidence": {"quote": quote}}
    apply_at(env, [news], NOW, quote_in=text, source=source)
    entry = next(e for e in entries(env).entries if e.quote and "transfer" in e.quote)
    assert (entry.by_you, entry.said_by) == (False, None)


@pytest.mark.parametrize(
    ("mine", "writer", "said"),
    [
        ("Thanks for telling me.", "The cover shop <hello@covers.example.com>", (False, None)),
        ("Thanks for telling me.", "{who} <{address}>", (False, "them")),
        ("So we don't offer a full transfer of the rights.", "The cover shop <hello@covers.example.com>", (True, "me")),
    ],
)
def test_words_quoted_below_my_reply_are_never_said_to_be_mine(env, mine, writer, said):
    ws, cfg, store = env
    with store.transaction() as tx:
        them = tx.create(
            "person", {"full_name": "Maud Orrin", "how_to_reach": {"email": ["maud@example.com"]}}, _TEST
        ).id
    text = REPLY.format(mine=mine, writer=writer.format(who="Maud Orrin", address="maud@example.com"))
    source = a_source(store, author="me@example.com", by_you=True)
    (ws.sources_dir / f"{'0' * 64}.txt").write_text(text, encoding="utf-8", newline="")
    quote = (
        "We don't offer a full transfer of the rights."
        if not said[0]
        else "we don't offer a full transfer of the rights"
    )
    apply_at(
        env,
        [{"op": "action.news", "id": THEIRS["id"], "text": "They don't offer it", "evidence": {"quote": quote}}],
        NOW,
        quote_in=text,
        source=source,
    )
    entry = next(e for e in entries(env).entries if e.quote and "transfer" in e.quote)
    assert (entry.by_you, entry.said_by) == (said[0], {"them": them, "me": ME["id"], None: None}[said[1]])
