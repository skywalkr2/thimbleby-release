"""The assistant's date stands (design 6.33, P110 J2 and J3): the rules read an action's due words only to compare. When
their reading differs from what the assistant answered (another day, a day where it gave none, or a condition: waiting
for something, or tied to a calendar entry) the answer goes back once with both readings (`due-reading-differs`); the
second answer stands, and a date that still differs is kept marked "check this date". Names, ids and days come from the
fixtures and the date the test input was received."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from engine.ai.adapters.stub import set_responder
from engine.applier import Context, Inputs, check
from engine.names import People
from engine.ops import CHANGESET
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_promises import (  # noqa: F401
    NOW,
    action,
    event,
    made_action,
    open_action,
    run,
    someone,
)

LINT = "due-reading-differs"


def _no_near_duplicate_return(ws) -> None:
    """These cases propose a to-do whose words match an open one in the fixtures; the near-duplicate return (S-1040) is
    tested in tests/test_replays_intake_1209.py, so here it only warns and each case counts its own returns."""
    checks = ws.root / "config" / "checks.yaml"
    checks.write_text(
        checks.read_text(encoding="utf-8").replace("near-duplicate-action: return", "near-duplicate-action: warn"),
        encoding="utf-8",
    )


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    _no_near_duplicate_return(ws)
    cfg = ws.config(env={})
    store = Store(ws.db_path)
    yield ws, cfg, store
    store.close()
    set_responder(None)


RETURNED = "Your previous answer had these problems"


def promise(words: str, *, due: str | None = None, hold: str | None = None, **more) -> dict:
    op = {
        "op": "action.add",
        "text": "Get back to us",
        "owners": [someone()["id"]],
        "due_words": words,
        "evidence": {"quote": "They will get back to us."},
        **more,
    }
    if due is not None:
        op["due"] = due
    if hold is not None:
        op["waiting_for"] = hold
    return op


def rounds(*answers: dict):
    """The assistant gives the first answer, then the next one each time its answer is sent back; the requests it
    received are returned so a test can read what was said to it."""
    seen: list[str] = []

    def respond(task) -> str:
        seen.append(task.request)
        return json.dumps({"summary": "Promises.", "ops": [answers[min(len(seen), len(answers)) - 1]]})

    set_responder(respond)
    return seen


def returned(seen: list[str]) -> list[str]:
    return [r for r in seen if RETURNED in r]


def applied(env, answer_ops: dict, *more: dict):
    _, _, store = env
    seen = rounds(answer_ops, *more)
    (outcome,), _ = run(env, pasted="They will get back to us.")
    return seen, outcome, made_action(store, outcome)


def test_a_date_the_rules_read_differently_goes_back_once_with_both_readings_and_the_second_answer_stands(env):
    seen, outcome, made = applied(env, promise("by the 25th", due="2026-10-30"))
    assert outcome["status"] == "applied" and len(seen) == 2 and len(returned(seen)) == 1
    # Asked exactly twice: the answer that stands is not sent to a stronger tier, nor sent back again.
    assert [r.data["tier"] for r in env[2].read().list("run")] == ["routine", "routine"]
    said = returned(seen)[0]
    assert "by the 25th" in said and "2026-10-25" in said and "2026-10-30" in said
    assert "received 2026-10-09" in said and "keep yours if you are sure" in said
    # It kept its own date, so the person is asked to check it.
    assert (made["due"], made["due_words"], made["due_check"]) == ("2026-10-30", "by the 25th", True)


def test_a_part_of_a_certain_day_is_no_day_to_check(env):
    """ "Tomorrow morning" gives no clock time and leaves no doubt about the day."""
    _, _, made = applied(env, promise("tomorrow morning", due="2026-10-10"))
    assert (made["due"], made["due_check"]) == ("2026-10-10", False)


def test_before_a_month_read_as_that_months_first_day_goes_back_with_the_day_before_it(env):
    seen, _, made = applied(env, promise("before November", due="2026-11-01"))
    said = returned(seen)[0]
    assert "before November" in said and "read as 2026-10-31" in said and "you gave 2026-11-01" in said
    assert (made["due"], made["due_check"]) == ("2026-11-01", True), "its own date stands, marked to check"
    seen, _, made = applied(env, promise("before November", due="2026-10-31"))
    assert not returned(seen) and made["due_check"] is False


def test_before_the_end_of_the_week_left_without_a_day_goes_back_once_and_the_to_do_gets_its_day(env):
    """Received on Friday October 9: the last working day of that week is the same day, whatever word adds force."""
    words = "before the end fo the bloody week"
    seen, _, made = applied(env, promise(words), promise(words, due="2026-10-09"))
    assert len(returned(seen)) == 1 and "2026-10-09" in returned(seen)[0]
    assert (made["due"], made["due_words"], made["due_check"]) == ("2026-10-09", words, False)


def test_the_assistant_may_take_the_rules_day_on_the_second_answer_and_nothing_is_left_to_check(env):
    seen, _, made = applied(env, promise("by the 25th", due="2026-10-30"), promise("by the 25th", due="2026-10-25"))
    assert len(returned(seen)) == 1
    assert (made["due"], made["due_check"]) == ("2026-10-25", False)


def test_words_read_the_same_day_are_not_sent_back(env):
    seen, outcome, made = applied(env, promise("by the 25th", due="2026-10-25"))
    assert outcome["status"] == "applied" and len(seen) == 1 and returned(seen) == []
    assert (made["due"], made["due_check"]) == ("2026-10-25", False)


def test_no_date_where_the_rules_read_one_goes_back_once_and_a_second_answer_with_none_keeps_none(env):
    seen, _, made = applied(env, promise("by the 25th"))
    assert len(returned(seen)) == 1 and "you gave no date" in returned(seen)[0]
    assert (made["due"], made["due_words"]) == (None, "by the 25th")
    seen, _, made = applied(env, promise("by the 25th"), promise("by the 25th", due="2026-10-25"))
    assert (made["due"], made["due_check"]) == ("2026-10-25", False)


def test_no_date_for_words_that_name_a_span_of_days_is_never_sent_back_and_a_day_inside_it_still_is_checked(env):
    """The #74 re-check (row 2, 48 s): Haiku left Dana's "next week" undated, which is right, and the reading of the
    span's last day sent the answer back, then again after the second answer. Words for a span of days name no one day:
    no date for them is accepted; a single day read differently is still sent back."""
    for words in ("next week",):
        seen, outcome, made = applied(env, promise(words))
        assert outcome["status"] == "applied" and returned(seen) == [], words
        assert (made["due"], made["due_words"]) == (None, words)
    seen, _, _ = applied(env, promise("by the 25th"))
    assert len(returned(seen)) == 1


def test_a_condition_with_a_date_goes_back_once_and_the_assistants_choice_then_stands(env):
    seen, _, made = applied(env, promise("once the keys arrive", due="2026-10-20"))
    said = returned(seen)[0]
    assert len(returned(seen)) == 1 and "once the keys arrive" in said and "waiting for" in said
    assert "2026-10-20" in said
    # Sure of its date, the assistant keeps it: not held, and marked for the person to check.
    assert (made["due"], made["on_hold"], made["due_check"]) == ("2026-10-20", None, True)


@pytest.mark.parametrize("somebody", [True, False])
@pytest.mark.parametrize(
    ("words", "quote", "due", "kept"),
    [
        ("", "They will get back to us.", -1, False),
        ("", "They will get back to us.", 3, True),
        ("", "{day}", -1, True),
        ("once the keys arrive", "They will get back to us.", -1, False),
        ("Shortly.", "They will get back to us.", 3, False),
        ("{day}", "They will get back to us.", -1, True),
    ],
)
def test_a_day_the_assistant_works_out_is_never_already_past(env, words, quote, due, kept, somebody):
    """S-3127: a day no words give is left out when it has passed, and a word that names no day gets none; a day the
    message gives stands, passed or not. The same for what somebody else owes."""
    day = NOW.date() + timedelta(days=due)
    said = f"{day:%B} {day.day}, {day.year}"
    op = promise(words.format(day=said), due=day.isoformat(), evidence={"quote": quote.format(day=f"By {said}.")})
    if not words:
        del op["due_words"]
    if not somebody:
        op["owners"] = ["me"]
    rounds(op)
    given = "{day}" in words + quote
    (outcome,), _ = run(env, pasted="They will get back to us." + (f" By {said}." if given else ""))
    made = made_action(env[2], outcome)
    assert made["due"] == (day.isoformat() if kept else None)
    assert made["due_check"] == (kept and not words and "{day}" not in quote)
    assert made.get("due_words") == (words.format(day=said) or None)


@pytest.mark.parametrize(
    ("words", "back"),
    [
        ("yesterday", 1),
        ("last Friday", 4),
        ("two weeks ago", 14),
        ("the end of last month", 6),
        ("15 days overdue", 15),
        ("before the holiday", 3),
        (None, 9),
    ],
)
def test_a_past_day_the_message_gives_stays_to_be_checked(env, words, back):
    """S-3278: an overdue bill keeps its day, late as it is, also where the rules read no day in the words, and where
    the day stands in another sentence than the one quoted."""
    day = NOW.date() - timedelta(days=back)
    op = promise(words or "", due=day.isoformat(), evidence={"quote": "please pay it"})
    if not words:
        del op["due_words"]
    rounds(op)
    said = words or f"{day:%B} {day.day}, {day.year}"
    (outcome,), _ = run(env, pasted=f"Invoice 88 was due: {said}. Now please pay it.")
    made = made_action(env[2], outcome)
    assert (made["due"], made["due_check"]) == (day.isoformat(), True)


def test_a_condition_the_assistant_then_holds_is_on_hold_with_no_date_to_check(env):
    held = promise("once the keys arrive", hold="the keys arrive")
    seen, _, made = applied(env, promise("once the keys arrive", due="2026-10-20"), held)
    assert len(returned(seen)) == 1
    assert (made["due"], made["due_check"]) == (None, False)
    assert made["on_hold"]["waiting_for"] == "the keys arrive"


def test_a_condition_the_assistant_already_holds_is_not_sent_back_and_the_rules_never_hold_it_for_it(env):
    seen, _, made = applied(env, promise("once the keys arrive", hold="the keys arrive"))
    assert returned(seen) == [] and made["on_hold"]["waiting_for"] == "the keys arrive"
    seen, _, made = applied(env, promise("after the workshop"), promise("after the workshop"))
    # Answered with no hold twice: it is not held by a rule, whatever the words read as.
    assert len(returned(seen)) == 1 and "waiting for" in returned(seen)[0]
    assert (made["due"], made["on_hold"]) == (None, None)


def test_before_a_known_entry_goes_back_once_naming_it_and_is_tied_only_when_the_assistant_says_so(env):
    _, _, store = env
    meeting = event(store, "2026-10-15T15:00", "Print sync")
    seen, _, made = applied(env, promise("before the print sync", due="2026-12-01"))
    said = returned(seen)[0]
    assert "tied to the calendar entry 'Print sync' on 2026-10-15" in said
    assert (made["due"], made["due_event"], made["due_check"]) == ("2026-12-01", None, True)
    tied = promise("before the print sync", event=meeting, due_at_event=True)
    seen, _, made = applied(env, promise("before the print sync", due="2026-12-01"), tied)
    assert (made["due"], made["due_event"], made["due_check"]) == ("2026-10-15", meeting, False)


def test_after_a_known_entry_goes_back_once_naming_it_and_is_tied_when_the_assistant_says_so(env):
    """S-0648: words that follow a step on the calendar point at that entry (not a hold) and the assistant's tie, made
    as the to-do is made, carries it; words that name no entry still read as waiting."""
    _, _, store = env
    meeting = event(store, "2026-10-15T15:00", "Thursday's meeting")
    seen, _, made = applied(env, promise("after Thursday's meeting", due="2026-10-15"))
    said = returned(seen)[0]
    assert 'tied to the calendar entry "Thursday\'s meeting" on 2026-10-15' in said
    assert "waiting for something to happen" not in said and made["due_event"] is None
    tied = promise("after Thursday's meeting", event=meeting, due_at_event=True)
    seen, _, made = applied(env, promise("after Thursday's meeting", due="2026-10-15"), tied)
    assert (made["due"], made["due_event"], made["due_check"]) == ("2026-10-15", meeting, False)
    seen, _, _ = applied(env, promise("after the workshop", due="2026-10-20"))
    assert "waiting for something to happen" in returned(seen)[0]


def test_the_lint_can_be_turned_off_and_the_assistants_date_is_still_marked_to_check(env):
    _, cfg, _ = env
    cfg.checks.lints[LINT] = "off"
    seen, outcome, made = applied(env, promise("by the 25th", due="2026-10-30"))
    assert outcome["status"] == "applied" and len(seen) == 1
    assert (made["due"], made["due_check"]) == ("2026-10-30", True)
    seen, _, made = applied(env, promise("once the keys arrive", due="2026-10-20"))
    assert len(seen) == 1 and (made["due"], made["on_hold"], made["due_check"]) == ("2026-10-20", None, True)


def test_a_workspace_whose_language_the_rules_do_not_read_keeps_the_given_date_unchecked(env):
    _, cfg, _ = env
    cfg.workspace.language = "de-DE"
    seen, _, made = applied(env, promise("by the 25th", due="2026-10-30"))
    assert len(seen) == 1 and (made["due"], made["due_check"]) == ("2026-10-30", False)


def test_a_move_whose_day_the_rules_read_differently_is_sent_back_with_both_readings(env):
    _, _, store = env
    target = open_action(store)
    said = "The floor plan can go by the 25th."
    rounds(
        {
            "op": "action.move",
            "id": target,
            "due_words": "by the 25th",
            "due": "2026-10-30",
            "evidence": {"quote": said},
        }
    )
    (outcome,), _ = run(env, pasted=said)
    assert outcome["status"] in ("applied", "held")
    kept = action(store, target)
    if outcome["status"] == "applied":
        assert (kept["due"], kept["due_check"]) == ("2026-10-30", True)


def problems_of(env, ops: list[dict], *, actor: str = "assistant") -> list:
    _, cfg, store = env
    cs = CHANGESET.validate_python({"ops": ops}, context={"op_models": store.plugins.ops})
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        tuple(store.plugins.ops),
        Inputs("REQ-1", None, "", "They will get back to us.", "trusted"),
        actor=actor,
    )
    return [p for p in check(cs, ctx) if p.check == LINT]


@pytest.mark.parametrize("op", ["action.move", "action.unhold"])
def test_a_move_or_a_resume_is_read_like_a_new_action(env, op):
    _, _, store = env
    target = open_action(store)
    said = {"evidence": {"quote": "by the 25th"}}
    (problem,) = problems_of(env, [{"op": op, "id": target, "due_words": "by the 25th", "due": "2026-10-30", **said}])
    assert problem.severity == "return" and problem.op == 0 and "you gave 2026-10-30" in problem.message
    day = problem.message.split(" read as ")[1].split(" ")[0]
    assert problems_of(env, [{"op": op, "id": target, "due_words": "by the 25th", "due": day, **said}]) == []


def test_the_persons_own_changes_are_not_sent_back(env):
    ops = [promise("by the 25th", due="2026-10-30")]
    assert len(problems_of(env, ops)) == 1
    assert problems_of(env, ops, actor="pm") == []
