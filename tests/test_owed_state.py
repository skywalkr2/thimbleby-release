"""What someone owes has one state (design 6.9, 6.10, 6.33; S-2125): to send, waiting, due a follow-up, paused, put
off or answered. Each test follows the steps of a person who met two lists that disagreed, and reads the row, the
message, the follow-up, Today and Top priorities together. Names and ids come from the
fixtures, days from the settings."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from engine import owed, promises
from engine.answer_state import answer_states
from engine.applier import apply_as_person
from engine.blocked import hold_ends
from engine.called_off import call_off, new_date
from engine.dispatcher import undo_changeset
from engine.followups import actions_to_send, follow_up, mark_followed_up, mark_sent, put_on_hold, sections, waiting_on
from engine.storage import Store, WriteContext
from engine.today import zone
from engine.today_queue import queue
from engine.top_priorities import top_priorities
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_since_yesterday import apply_at

NOW = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)
TODAY = NOW.date()
_PM = WriteContext(actor="pm", trust="trusted", op="test.owed")


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={"COCKPIT__UI__TODAY__TOP_PRIORITIES_LINES": "50"})
    cfg.ui.today.fold_sends_from = 0  # one line for each person
    store = Store(ws.db_path, cfg=cfg, clock=lambda: NOW.isoformat(timespec="seconds"))
    yield ws, cfg, store
    store.close()


def make(store, kind, **data) -> str:
    with store.transaction() as tx:
        return tx.create(kind, data, _PM).id


def change(store, action_id, **changes) -> None:
    with store.transaction() as tx:
        tx.update("action", action_id, changes, _PM, read_version=tx.get("action", action_id).version)


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


@pytest.fixture
def them(env) -> str:
    return make(env[2], "person", full_name="Quinn Fictional")


def told(store, person, *, ago: int, due: int | None = None, text="Send the revised plan", **more) -> str:
    data = {"text": text, "owners": [{"person": person}], "due": None if due is None else day(due), **more}
    return make(store, "action", told={person: day(-ago)}, **data)


def news(on: int, text="On track, will be with you Wednesday", **more) -> dict:
    return {"on": day(on), "text": text, **more}


def held_ending(store, item_id: str, name="action.close") -> str:
    """An input the assistant read says the item is over, and its ending waits for the person's yes."""
    op = {"op": name, "id": item_id, "evidence": {"quote": "It is done."}}
    outcome = {"index": 0, "op": op, "status": "held", "label": "x", "group": "g", "records": []}
    at = {"created_at": NOW.isoformat()}
    with store.transaction() as tx:
        request = tx.create("request", {"task": "extract", "origin": "input", "state": "review", **at}, _PM)
        fields = {"request": request.id, "summary": "Over.", "ops": [outcome], "status": "held", "trust": "untrusted"}
        made = tx.create("changeset", {**fields, "reviewed": False, **at}, _PM)
        tx.update("request", request.id, {"changeset": made.id}, _PM, read_version=request.version)
    return made.id


def row(env, person, item, now=NOW):
    _, cfg, store = env
    section = next(s for s in sections(store, cfg, now.date()) if s.person == person)
    return section, next(
        x for x in (*section.actions, *section.questions, *section.later, *section.later_actions) if x["id"] == item
    )


def everywhere(env, person, item, now=NOW) -> dict[str, bool]:
    """Whether each place says the item is to send, or is due a follow-up: the row, the message or the follow-up it
    would be in, Today's lines, the promise rule, the to-dos marker and Top priorities."""
    ws, cfg, store = env
    section, found = row(env, person, item, now)
    lines = [x for x in queue(ws, store, cfg, now) if item in (*x.actions, *x.questions)]
    nudge = section.nudge
    listed = [t.why for x in top_priorities(store, cfg, now).lines for t in x.things if t.id == item]
    return {
        "row sends": bool(found.get("to_send", found.get("status") == "open" and not found["held_until"])),
        "message": (found.get("text") or found.get("title")) in section.message,
        "today sends": any(x.kind == "send" for x in lines),
        "marker": item in actions_to_send(store, cfg, now.date()),
        "row chases": found["chase_due"],
        "follow-up": nudge is not None and item in (*nudge.action_ids, *nudge.question_ids),
        "today chases": any(x.kind in ("nudge", "escalate") for x in lines),
        "promise rule": item in {x.action for x in promises.waiting_on(store, cfg, now.date())},
        "priorities": bool(listed),
    }


CHASED = {"row chases", "follow-up", "today chases", "promise rule", "priorities"}
SENT = {"row sends", "message", "today sends", "marker", "priorities"}


def says(env, person, item, now=NOW) -> set[str]:
    return {k for k, v in everywhere(env, person, item, now).items() if v}


# ---- finding 0: someone who has just given a real update, or whose finish waits for a yes ----


def test_someone_who_sent_real_news_this_morning_is_followed_up_nowhere_until_the_day_has_passed(env, them):
    _, cfg, store = env
    action = told(store, them, ago=6, due=2)
    assert says(env, them, action) == CHASED
    change(store, action, news=[news(0)])
    assert says(env, them, action) == set()
    _, found = row(env, them, action)
    # The next touch rests on the news, never on "no word since" the day they were told.
    assert found["next_touch"] == day(3) and "No word" not in found["next_touch_why"]
    assert found["next_step"].startswith("Follow up on")
    # The day they gave came and went: it is due again on every list.
    assert says(env, them, action, NOW + timedelta(days=3)) == CHASED


def test_a_reply_that_did_not_answer_quiets_every_list_once_and_a_second_brings_it_back(env, them):
    _, cfg, store = env
    action = told(store, them, ago=6, due=-1, news=[news(0, "I will look into it", non_answer=True)])
    window = cfg.ui.followups.action_due_within_days
    assert says(env, them, action) == set()
    assert says(env, them, action, NOW + timedelta(days=window)) == CHASED
    change(store, action, news=[news(-1, "Later", non_answer=True), news(0, "Soon", non_answer=True)])
    assert says(env, them, action) == CHASED
    assert "2 times" in row(env, them, action)[1]["next_touch_why"]


def test_news_from_before_the_last_follow_up_does_not_quiet_what_was_asked_since(env, them):
    _, cfg, store = env
    wait = cfg.ui.followups.question_after_days
    action = told(store, them, ago=wait, due=1, news=[news(-wait - 1)])
    assert says(env, them, action) == CHASED


@pytest.mark.parametrize("ending", ["action.close", "action.move"])
def test_an_ending_waiting_for_the_persons_yes_keeps_it_from_being_followed_up(env, them, ending):
    _, cfg, store = env
    action = told(store, them, ago=6, due=2)
    change_id = held_ending(store, action, ending)
    assert says(env, them, action) == set()
    _, found = row(env, them, action)
    assert "yes or no" in found["next_step"] and found["next_touch"] is None
    # Answered with no, the item is due again.
    with store.transaction() as tx:
        cs = tx.get("changeset", change_id)
        ops = [{**cs.data["ops"][0], "status": "rejected"}]
        tx.update("changeset", change_id, {"ops": ops, "status": "rejected"}, _PM, read_version=cs.version)
    assert says(env, them, action) == CHASED


def test_a_question_whose_answer_waits_for_a_yes_is_not_followed_up(env, them):
    _, cfg, store = env
    sent = (NOW - timedelta(days=9)).isoformat()
    asked = make(store, "question", to=them, title="Which hall?", status="sent", sent_at=sent)
    assert says(env, them, asked) == CHASED - {"promise rule"}
    held_ending(store, asked, "question.done")
    assert says(env, them, asked) == set()
    assert answer_states(store.read()) == {}


# ---- finding 1: a pause until a day ----


def test_a_to_do_paused_until_a_day_is_back_on_every_list_on_that_day(env, them):
    _, cfg, store = env
    paused = told(store, them, ago=8, due=-3)
    control = told(store, them, ago=8, due=-3, text="Book the van")
    put_on_hold(store, paused, "the holiday", until=TODAY + timedelta(days=2), now=NOW, here=zone(cfg))
    assert says(env, them, control) == CHASED
    assert says(env, them, paused) == set()
    assert row(env, them, paused)[1]["next_step"] == "Waiting for the holiday."
    before, after = NOW + timedelta(days=1), NOW + timedelta(days=2)
    assert says(env, them, paused, before) == set()
    assert says(env, them, paused, after) == says(env, them, control, after) == CHASED
    assert row(env, them, paused, after)[1]["on_hold"] is None


def test_a_pause_that_ended_no_longer_pulls_or_counts_its_blocker(env, them):
    _, cfg, store = env
    me = cfg.workspace.user.person
    asked = make(store, "question", to=them, title="Which hall?", status="sent", sent_at=NOW.isoformat())
    hold = {
        "waiting_for": "the hall",
        "since": day(0),
        "on": asked,
        "until": hold_ends(TODAY + timedelta(days=1), zone(cfg)),
    }
    make(store, "action", text="Lay out the hall", owners=[{"person": me}], due=day(-1), on_hold=hold)
    assert row(env, them, asked)[1]["chase_due"] and row(env, them, asked)[1]["holds_up"] == 1
    later = row(env, them, asked, NOW + timedelta(days=1))[1]
    assert not later["chase_due"] and later["holds_up"] == 0


# ---- finding 2: a question that blocks a to-do ----


def blocked_by(env, blocker: str) -> str:
    _, cfg, store = env
    mine = make(store, "action", text="Lay out the hall", owners=[{"person": cfg.workspace.user.person}], due=day(-1))
    put_on_hold(store, mine, on=blocker, now=NOW)
    return mine


def test_after_a_follow_up_on_a_question_that_blocks_a_to_do_the_ordinary_wait_starts_again(env, them):
    ws, cfg, store = env
    sent = (NOW - timedelta(days=1)).isoformat()
    asked = make(store, "question", to=them, title="Which hall?", status="sent", sent_at=sent)
    assert says(env, them, asked) == set()
    blocked_by(env, asked)
    assert says(env, them, asked) == CHASED - {"promise rule"}
    assert "holds up" in row(env, them, asked)[1]["next_touch_why"]
    mark_followed_up(store, cfg, them, [asked], [], now=NOW)
    assert says(env, them, asked) == set()
    wait = cfg.ui.followups.question_after_days
    assert row(env, them, asked)[1]["next_touch"] == day(wait)
    assert says(env, them, asked, NOW + timedelta(days=wait - 1)) == set()
    assert says(env, them, asked, NOW + timedelta(days=wait)) == CHASED - {"promise rule"}
    # Nothing asks to go to someone else after one follow-up on the same day.
    assert not [x for x in queue(ws, store, cfg, NOW) if x.kind == "escalate" and asked in x.questions]


def test_after_a_follow_up_on_a_to_do_that_blocks_another_the_ordinary_wait_starts_again(env, them):
    _, cfg, store = env
    theirs = told(store, them, ago=1)
    blocked_by(env, theirs)
    assert says(env, them, theirs) == CHASED
    follow_up(store, theirs, them, now=NOW, here=zone(cfg))
    assert says(env, them, theirs) == set()
    wait = cfg.ui.followups.question_after_days
    assert row(env, them, theirs)[1]["next_touch"] == day(wait)
    assert says(env, them, theirs, NOW + timedelta(days=wait)) == CHASED


def test_what_holds_up_work_is_not_followed_up_early_while_news_or_a_pause_keeps_it_quiet(env, them):
    _, cfg, store = env
    theirs = told(store, them, ago=1, due=1, news=[news(0)])
    blocked_by(env, theirs)
    assert says(env, them, theirs) == set()
    change(store, theirs, news=[], on_hold={"waiting_for": "the printer", "since": day(0)})
    assert says(env, them, theirs) == set()


# ---- finding 6: paused before it was ever sent ----


def test_a_to_do_paused_because_its_event_was_called_off_is_not_sent_counted_or_in_the_message(env, them):
    _, cfg, store = env
    start = (NOW + timedelta(days=5)).isoformat()
    fair = make(store, "event", title="Trade fair", start=start)
    action = make(
        store,
        "action",
        text="Bring the samples to the fair",
        owners=[{"person": them}],
        due=day(5),
        due_event=fair,
    )
    other = make(store, "action", text="Book the van", owners=[{"person": them}])
    assert says(env, them, action) == SENT
    call_off(store, cfg, fair)
    assert says(env, them, action) == set()
    section, found = row(env, them, action)
    assert section.to_send == 1 and other in {a["id"] for a in section.actions if a["to_send"]}
    assert found["on_hold"] and found["next_step"] == f"Waiting for {found['on_hold']}." and not found["out"]
    # It is not "waiting on them" either: they were never asked.
    assert them not in waiting_on(store, cfg, TODAY)
    # Marking the message sent marks what it held and never the paused one.
    mark_sent(store, cfg, them, now=NOW)
    assert not store.read().get("action", action).data.get("told")
    new_date(store, cfg, fair, (NOW + timedelta(days=12)).isoformat())
    assert says(env, them, action) == SENT


# ---- the paths beside them: untrusted news, Undo ----


def test_news_from_an_outside_mail_quiets_the_item_and_undoing_it_brings_the_follow_up_back(env, them):
    _, cfg, store = env
    action = told(store, them, ago=6, due=2)
    said = "On track, will be with you Wednesday."
    op = {"op": "action.news", "id": action, "text": "On track", "reply": False, "evidence": {"quote": said}}
    done = apply_at(env, [op], NOW, quote_in=said)
    assert store.read().get("action", action).data["news"]
    assert says(env, them, action) == set()
    undo_changeset(store, done)
    assert says(env, them, action) == CHASED


def test_undoing_a_hold_brings_the_same_state_back(env, them):
    _, cfg, store = env
    action = told(store, them, ago=8, due=-3)
    words = "the holiday"
    op = {"op": "action.hold", "id": action, "waiting_for": words, "evidence": {"quote": words}}
    held = apply_as_person(store, cfg, [op], "Paused it", note=words)
    assert says(env, them, action) == set()
    undo_changeset(store, held)
    assert says(env, them, action) == CHASED


def test_the_state_is_one_of_six_and_names_its_reason_and_day(env, them):
    _, cfg, store = env
    paused = told(store, them, ago=8, on_hold={"waiting_for": "x", "since": day(0)})
    late = told(store, them, ago=8, due=-3)
    unsent = make(store, "action", text="Book the van", owners=[{"person": them}])
    view = store.read()
    rule = owed.Owing(view, cfg, cfg.workspace.user.person, TODAY, here=zone(cfg))
    states = {i: rule.action(view.get("action", i), them) for i in (paused, late, unsent)}
    assert [(states[i].state, states[i].why) for i in (paused, late, unsent)] == [
        (owed.PAUSED, "hold"),
        (owed.CHASE_DUE, "dated"),
        (owed.TO_SEND, "never_told"),
    ]
    assert states[late].day == TODAY - timedelta(days=8)
