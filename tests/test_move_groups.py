"""Questions after a move are one group line under the move (design 7.7): one row inside for each thing to check,
the questions to other people counted and left to Follow-ups, a group of one a normal row that says what it came
after, and a second move of the same record closing what the first one asked, in the same change, so one group is left
for the latest and the old questions never come back (S-2417). Names and ids come from the fixtures."""

from __future__ import annotations

import pytest

from engine import follow_on
from engine.ai.adapters.stub import set_responder
from engine.applier import apply_as_person, undo
from engine.storage import Store, WriteContext
from engine.today_queue import queue
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, without_first_go
from tests.test_follow_on import (
    _PM,
    ASKED,
    NEW,
    NOW,
    OLD,
    PROJECT,
    ask_date,
    edit,
    follow_ons,
    make,
    pm_of,
    run,
    scripted,
)


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    without_first_go(ws.config_dir)
    cfg = ws.config(env={})
    store = Store(ws.db_path)
    yield ws, cfg, store
    store.close()
    set_responder(None)


def plan(pm, entry, **more):
    return {
        "op": "question.add",
        "would_change": {"what": "setting", "setting": "ui.today.stale_after_days"},
        "kind": "decision",
        "to": pm,
        "title": "Does the plan for the moved entry still hold?",
        "text": "Tied to it.",
        "project": PROJECT["id"],
        "matters_for": entry,
        **more,
    }


def moved_entry_with(env, extra=1):
    """A moved entry with one dated action on it, and the run's questions: to the person about the action's date, to the
    person about the plan, and one to someone else. Returns the entry and the run's request."""
    _, _, store = env
    pm = pm_of(env)
    entry = make(store, "event")
    action = make(store, "action", event=entry, due=OLD)
    for n in range(extra):
        make(store, "action", text=f"Check item {n}", event=entry)
    edit(env, "event", entry, start=NEW)
    (request,) = follow_ons(store)
    ops = [ask_date(pm, action), plan(pm, entry)]
    scripted({"summary": "Asked.", "ops": ops})
    run(env, request.id)
    return entry, request, action


def lines(env, kind=None):
    ws, cfg, store = env
    found = queue(ws, store, cfg, NOW)
    return [x for x in found if kind is None or x.kind == kind]


def test_two_questions_after_one_move_are_one_group_with_a_row_for_each(env):
    entry, request, _ = moved_entry_with(env)
    assert not [x for x in lines(env) if x.kind in ("decision", "question") and x.after_move]
    (group,) = lines(env, "moved")
    assert group.group == "decide" and group.count == 2 and len(group.questions) == 2
    assert group.text == "Printer sync" and group.due == NEW
    assert group.after_move["record"] == entry and group.after_move["earlier"] is False
    assert group.after_move["by"] == "pm" and group.after_move["request"] == request.id


def test_a_group_after_a_move_names_a_project_only_when_every_question_is_about_it(env):
    _, _, store = env
    moved_entry_with(env)
    (group,) = lines(env, "moved")
    first, second = (store.read().get("question", q) for q in group.questions)
    ctx = WriteContext("pm", "trusted", "test")
    with store.transaction() as tx:
        elsewhere = tx.create("project", {"name": "Another project"}, ctx).id
        tx.update("question", first.id, {"projects": [PROJECT["id"]]}, ctx, read_version=first.version)
        tx.update("question", second.id, {"projects": [PROJECT["id"]]}, ctx, read_version=second.version)
    (group,) = lines(env, "moved")
    assert group.project == PROJECT["id"]
    second = store.read().get("question", second.id)
    with store.transaction() as tx:
        tx.update("question", second.id, {"projects": [elsewhere]}, ctx, read_version=second.version)
    (group,) = lines(env, "moved")
    assert group.project is None


def test_a_move_to_an_earlier_day_says_so(env):
    _, _, store = env
    pm = pm_of(env)
    entry = make(store, "event", start=NEW)
    action = make(store, "action", event=entry, due=NEW)
    make(store, "action", text="Check the other item", event=entry)
    edit(env, "event", entry, start=OLD)
    (request,) = follow_ons(store)
    scripted({"summary": "Asked.", "ops": [ask_date(pm, action), plan(pm, entry)]})
    run(env, request.id)
    (group,) = lines(env, "moved")
    assert group.after_move["earlier"] is True and group.due == OLD


def test_a_group_of_one_is_a_normal_row_that_says_what_it_came_after(env):
    _, _, store = env
    pm = pm_of(env)
    entry = make(store, "event")
    action = make(store, "action", event=entry, due=OLD)
    edit(env, "event", entry, start=NEW)
    (request,) = follow_ons(store)
    scripted({"summary": "Asked.", "ops": [ask_date(pm, action)]})
    run(env, request.id)
    assert not lines(env, "moved")
    (row,) = [x for x in lines(env) if x.kind == "decision" and x.after_move]
    assert row.after_move["title"] == "Printer sync" and row.after_move["to"] == NEW


def make_sent(store, question):
    with store.transaction() as tx:
        sent = {"status": "sent", "sent_at": "2026-10-20T09:00:00+00:00"}
        tx.update("question", question.id, sent, WriteContext("pm", "trusted", "test"), read_version=question.version)


def test_questions_the_run_asked_other_people_are_counted_in_the_group_not_listed_in_it(env):
    _, _, store = env
    pm = pm_of(env)
    entry = make(store, "event")
    action = make(store, "action", event=entry, due=OLD)
    make(store, "action", text="Cover the freight plan", event=entry)
    edit(env, "event", entry, start=NEW)
    (request,) = follow_ons(store)
    sent_to = make(store, "action", text="Review the proof", event=entry, told={ASKED: OLD})
    correction = {
        "op": "question.add",
        "would_change": {"what": "setting", "setting": "ui.today.stale_after_days"},
        "kind": "question",
        "to": ASKED,
        "title": "The sync moved: is the proof still on time?",
        "text": f"The sync moved from {OLD} to {NEW}.",
        "links": [{"label": PROJECT["links"][0]["label"], "url": PROJECT["links"][0]["url"]}],
        "project": PROJECT["id"],
        "matters_for": sent_to,
    }
    scripted({"summary": "Asked.", "ops": [ask_date(pm, action), plan(pm, entry), correction]})
    run(env, request.id)
    (group,) = lines(env, "moved")
    # Written, and in Follow-ups for the person to send: nobody else has been asked yet.
    assert group.count == 2 and len(group.after_move["to_ask"]) == 1 and group.after_move["others"] == []
    (written,) = [q for q in store.read().list("question") if q.data["to"] == ASKED and q.data["status"] == "open"]
    make_sent(store, written)
    (group,) = lines(env, "moved")
    assert len(group.after_move["others"]) == 1 and group.after_move["to_ask"] == []


def test_a_second_move_of_the_same_entry_leaves_one_group_for_the_latest(env):
    entry, request, action = moved_entry_with(env)
    _, _, store = env
    edit(env, "event", entry, start="2026-10-26")
    latest = [r for r in follow_ons(store) if r.id != request.id][0]
    pm = pm_of(env)
    scripted(
        {
            "summary": "Asked.",
            "ops": [ask_date(pm, action, title="Move it again?"), plan(pm, entry, title="Plan again?")],
        }
    )
    run(env, latest.id)
    (group,) = lines(env, "moved")
    assert group.after_move["request"] == latest.id and group.due == "2026-10-26"
    assert {q for q in group.questions} and len(group.questions) == 2


def asked_by(store, request_id):
    """The questions a run filed, by id."""
    view = store.read()
    return [view.get("question", q) for q, (_, r) in view.creations("question").items() if r == request_id]


def second_questions(env, latest, entry, action):
    pm = pm_of(env)
    scripted({"summary": "Asked.", "ops": [ask_date(pm, action), plan(pm, entry)]})
    run(env, latest.id)


def test_a_second_move_closes_the_first_ones_questions_in_the_same_change_and_undo_asks_them_again(env):
    entry, request, _ = moved_entry_with(env)
    _, _, store = env
    first = asked_by(store, request.id)
    assert [q.data["status"] for q in first] == ["open", "open"]

    again = edit(env, "event", entry, start="2026-10-26")
    for q in asked_by(store, request.id):
        assert q.data["status"] == "dropped" and q.data["dropped_reason"] == follow_on.REPLACED
        assert any(e["changeset"] == again and e["field"] == "status" for e in store.read().ledger(record_id=q.id))
    assert not store.read().list("signal"), "nobody corrected anything, so nothing is learned from it"
    assert not lines(env, "moved")

    undo(store, again)
    assert [q.data["status"] for q in asked_by(store, request.id)] == ["open", "open"]
    assert all(q.data["dropped_reason"] is None for q in asked_by(store, request.id))
    (group,) = lines(env, "moved")
    assert group.due == NEW and group.after_move["request"] == request.id


def test_answering_the_latest_moves_questions_never_brings_back_the_earlier_ones(env):
    entry, request, action = moved_entry_with(env)
    _, cfg, store = env
    edit(env, "event", entry, start="2026-10-26")
    latest = [r for r in follow_ons(store) if r.id != request.id][0]
    # The same words about the new day are asked: the first ones were replaced, not answered or turned down.
    second_questions(env, latest, entry, action)
    asked = asked_by(store, latest.id)
    assert len(asked) == 2 and all(q.data["status"] == "open" for q in asked)

    with store.transaction() as tx:
        for q in asked:
            tx.update("question", q.id, {"status": "answered", "answer": "Yes"}, _PM, read_version=q.version)
    assert not lines(env, "moved")
    assert not [x for x in lines(env) if x.after_move]


def test_undoing_the_latest_move_closes_what_it_asked(env):
    entry, request, action = moved_entry_with(env)
    _, _, store = env
    again = edit(env, "event", entry, start="2026-10-26")
    latest = [r for r in follow_ons(store) if r.id != request.id][0]
    second_questions(env, latest, entry, action)
    undo(store, again)
    assert {q.data["status"] for q in asked_by(store, latest.id)} == {"dropped"}
    (group,) = lines(env, "moved")
    assert group.after_move["request"] == request.id and group.due == NEW


def test_a_run_that_finishes_after_a_later_move_is_closed_at_the_next_look_and_an_ask_again_stays(env):
    """Its questions were filed about a day that was already replaced; so were those an earlier version only hid."""
    entry, request, _ = moved_entry_with(env)
    _, cfg, store = env
    edit(env, "event", entry, start="2026-10-26")
    with store.transaction() as tx:
        for q in asked_by(store, request.id):
            tx.update("question", q.id, {"status": "open", "dropped_reason": None}, _PM, read_version=q.version)
    assert not lines(env, "moved"), "left out of Today until they are closed"
    assert follow_on.settle_now(store) == 2
    assert {q.data["status"] for q in asked_by(store, request.id)} == {"dropped"}

    back = asked_by(store, request.id)[0].id
    apply_as_person(store, cfg, [{"op": "question.ask_again", "id": back}], "Asked again")
    assert follow_on.settle_now(store) == 0
    assert store.read().get("question", back).data["status"] == "open", "the person's own ask again is theirs"


def test_one_of_two_entries_moved_together_moving_again_closes_only_its_own_question(env):
    _, cfg, store = env
    pm = pm_of(env)
    kept, moved = make(store, "event"), make(store, "event", title="Press check")
    for entry in (kept, moved):
        for n in range(2):
            make(store, "action", text=f"Prepare {entry} part {n}", event=entry, due=OLD)
    ops = [
        {
            "op": "record.edit",
            "record": {"kind": "event", "id": entry},
            "fields": {"start": NEW},
            "read_version": store.read().get("event", entry).version,
        }
        for entry in (kept, moved)
    ]
    apply_as_person(store, cfg, ops, "Moved both")
    (request,) = follow_ons(store)
    titles = {kept: "Does the sync's plan still hold?", moved: "Is the press check still fine as planned?"}
    scripted({"summary": "Asked.", "ops": [plan(pm, entry, title=title) for entry, title in titles.items()]})
    run(env, request.id)
    assert len(asked_by(store, request.id)) == 2

    edit(env, "event", moved, start="2026-10-26")
    status = {q.data["matters_for"]: q.data["status"] for q in asked_by(store, request.id)}
    assert status == {kept: "open", moved: "dropped"}
    (row,) = [x for x in lines(env) if x.after_move]
    assert row.after_move["record"] == kept


# ---- each row's own answers (design 7.7) ----------------------------------------------------------------------


def test_each_row_of_a_group_carries_its_structured_answer_a_date_to_move_and_a_plan_that_holds(env):
    entry, _, action = moved_entry_with(env)
    (group,) = lines(env, "moved")
    rows = {r["question"]: r["check"] for r in group.after_move["rows"]}
    assert len(rows) == 2
    date_check = next(c for c in rows.values() if c["kind"] == "date")
    plan_check = next(c for c in rows.values() if c["kind"] == "plan")
    assert (date_check["action"], date_check["from_day"], date_check["to_day"]) == (action, OLD, NEW)
    assert date_check["version"] and date_check["text"]
    assert plan_check["record"] == entry


def test_a_question_that_names_nothing_to_move_or_confirm_has_no_structured_answer(env):
    _, _, store = env
    pm = pm_of(env)
    entry = make(store, "event")
    action = make(store, "action", event=entry, due=OLD)
    make(store, "action", text="Check the other item", event=entry)
    edit(env, "event", entry, start=NEW)
    (request,) = follow_ons(store)
    # An action with no day of its own is not asked to move: its question is an ordinary one.
    undated = make(store, "action", text="Plan the freight", event=entry)
    scripted(
        {"summary": "Asked.", "ops": [ask_date(pm, action), ask_date(pm, undated, title="Is the freight plan fine?")]}
    )
    run(env, request.id)
    rows = [x.after_move for x in lines(env) if x.after_move and x.kind != "moved"]
    group = lines(env, "moved")
    found = [r["check"] for g in group for r in g.after_move["rows"]] + [r["check"] for r in rows]
    assert any(c and c["kind"] == "date" and c["action"] == action for c in found)
    assert not any(c and c.get("action") == undated for c in found)


def test_a_group_of_one_row_carries_its_structured_answer_too(env):
    _, _, store = env
    pm = pm_of(env)
    entry = make(store, "event")
    action = make(store, "action", event=entry, due=OLD)
    edit(env, "event", entry, start=NEW)
    (request,) = follow_ons(store)
    scripted({"summary": "Asked.", "ops": [ask_date(pm, action)]})
    run(env, request.id)
    (row,) = [x for x in lines(env) if x.kind == "decision" and x.after_move]
    assert row.after_move["check"]["kind"] == "date" and row.after_move["check"]["to_day"] == NEW
