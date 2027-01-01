"""A follow-up to somebody else reads right to them (design 7.5): the assistant's "you" is the person, so in a message
the person sends it is "me"; a promise with a day is asked about by that day; a new promise is left alone; and the
message goes from the mailbox of the side it is about. Names are made up."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from engine import add_todo, send_accounts, to_you
from engine.endings import called_off_line
from engine.followups import sections
from engine.storage import WriteContext
from tests import test_promise_lines
from tests.test_promise_lines import NOW, me, other

env = test_promise_lines.env
TODAY = NOW.date()
_ASSISTANT = WriteContext(actor="assistant", trust="trusted", op="action.add")
_PM = WriteContext(actor="pm", trust="trusted", op="action.add")


@pytest.mark.parametrize(
    ("kept", "said"),
    [
        ("Send you the floor plan", "Send me the floor plan"),
        ("Send you the plan you asked for", "Send me the plan I asked for"),
        ("Tell you what you need for your visit", "Tell me what I need for my visit"),
        ("Let you have the keys", "Let me have the keys"),
        ("Say whether you are coming", "Say whether I am coming"),
        ("Look at what you’re sending", "Look at what I'm sending"),
        ("Send Ana the thank you card", "Send Ana the thank you card"),
        ("Reply to “can you come”", "Reply to “can you come”"),
        ("Write to you@example.com", "Write to you@example.com"),
        ("Send you the plan once you confirm the room", "Send me the plan once I confirm the room"),
        ("Tell you how you get there", "Tell me how I get there"),
        ("Make sure you arrive on time", "Make sure I arrive on time"),
        ("Send Ana and you the plan", "Send Ana and me the plan"),
        ("Reply to 'can't you come' and tell you", "Reply to 'can't you come' and tell me"),
        ("Send the YOU magazine back", "Send the YOU magazine back"),
        ("Check you out of the hotel", "Check me out of the hotel"),
        ("Confirm you Friday", "Confirm me Friday"),
        ("Confirm you agree", "Confirm I agree"),
    ],
)
def test_the_assistants_words_to_the_person_are_turned_round_for_somebody_else(env, kept, said):
    assert to_you.to_them(env[1], kept) == said


def promised(env, text: str, *, due: date | None, made: date, ctx: WriteContext = _ASSISTANT) -> str:
    _, cfg, store = env
    store.clock = lambda: f"{made}T09:00:00+00:00"
    data = {
        "text": text,
        "owners": [{"person": other(cfg)}],
        "due": due.isoformat() if due else None,
        "promised_to": [me(cfg)],
        "basis": "said",
    }
    with store.transaction() as tx:
        return tx.create("action", data, ctx).id


def theirs(env, on: date = TODAY):
    _, cfg, store = env
    return next(s for s in sections(store, cfg, on) if s.person == other(cfg))


def test_a_follow_up_says_me_where_the_to_do_says_you_and_asks_whether_the_day_given_stands(env):
    promised(env, "Send you the floor plan", due=TODAY + timedelta(days=2), made=TODAY - timedelta(days=6))
    text = theirs(env).nudge.text
    words = env[1].language.messages
    assert "Send me the floor plan" in text and "Send you" not in text
    assert words.nudge_promise_ask_one not in text  # they have said the day
    assert words.nudge_promise_ask_dated_one.split("{")[0] in text


def test_a_follow_up_about_several_promises_says_each_day_and_asks_once(env):
    for n, thing in enumerate(("floor plan", "price list"), 1):
        promised(env, f"Send you the {thing}", due=TODAY + timedelta(days=n), made=TODAY - timedelta(days=6))
    text = theirs(env).nudge.text
    words = env[1].language.messages
    assert text.count(words.nudge_due.split("{")[0]) == 2 and words.nudge_promise_ask_dated in text


def test_a_promise_past_its_day_or_with_none_is_still_asked_when_to_expect_it(env):
    promised(env, "Send you the floor plan", due=TODAY - timedelta(days=2), made=TODAY - timedelta(days=9))
    assert env[1].language.messages.nudge_promise_ask_one in theirs(env).nudge.text


def test_words_the_person_typed_go_out_as_they_typed_them(env):
    promised(env, "Tell the printer you agree", due=TODAY - timedelta(days=2), made=TODAY - timedelta(days=9), ctx=_PM)
    assert "Tell the printer you agree" in theirs(env).nudge.text


@pytest.mark.parametrize("words", ["Send Ana the hours you worked last week", "Bring the ladder you borrowed"])
def test_a_to_do_typed_in_the_app_goes_out_as_typed_in_every_message(env, words):
    _, cfg, store = env
    item, _ = add_todo.add(store, cfg, text=words, owners=[other(cfg)])
    view = store.read()
    assert to_you.to_them(cfg, words) != words  # the assistant's own would be turned round
    assert to_you.item_words(view, cfg, item, words) == words
    assert words in called_off_line(view, cfg, view.get("action", item))


def test_a_to_do_of_the_assistants_the_person_reworded_goes_out_in_their_words(env):
    _, cfg, store = env
    item = promised(env, "Send you the floor plan", due=None, made=TODAY)
    version = store.read().get("action", item).version
    fields = {"text": "Tell the printer you agree"}
    op = {"op": "record.edit", "record": {"kind": "action", "id": item}, "fields": fields, "read_version": version}
    add_todo.apply_as_person(store, cfg, [op], "Reworded a to-do")
    assert to_you.item_words(store.read(), cfg, item, fields["text"]) == fields["text"]


@pytest.mark.parametrize("words", ["Send me the hours you worked last week", "Tell my printer when you are free"])
def test_a_to_do_in_the_persons_own_voice_speaks_to_whoever_reads_it(env, words):
    promised(env, words, due=TODAY - timedelta(days=2), made=TODAY - timedelta(days=9))
    assert words in theirs(env).nudge.text


@pytest.mark.parametrize(
    ("kept", "said"),
    [
        ("Send you part I of the report", "Send me part I of the report"),
        ("Bring you volume I", "Bring me volume I"),
        ("Send you the My Garden book", "Send me the My Garden book"),
        ("Send you the list I need", "Send you the list I need"),
        ("My Friday is free if you want it", "My Friday is free if you want it"),
    ],
)
def test_a_name_that_holds_i_or_my_is_nobody_speaking(env, kept, said):
    _, cfg, store = env
    made = promised(env, kept, due=TODAY, made=TODAY)
    assert to_you.item_words(store.read(), cfg, made, kept) == said


def test_a_step_the_person_said_yes_to_is_still_the_assistants_words(env):
    _, cfg, store = env
    store.clock = lambda: f"{TODAY - timedelta(days=9)}T09:00:00+00:00"
    with store.transaction() as tx:
        kept = {"request": "REQ-1", "status": "applied", "trust": "trusted", "created_at": store.clock(), "ops": []}
        change = tx.create(
            "changeset", {**kept, "run": "RUN-1"}, WriteContext(actor="engine", trust="trusted", op="x")
        ).id
    let_in = WriteContext(actor="pm", trust="trusted", op="action.add", changeset=change)
    item = promised(env, "Send you the floor plan", due=None, made=TODAY - timedelta(days=9), ctx=let_in)
    assert to_you.item_words(store.read(), cfg, item, "Send you the floor plan") == "Send me the floor plan"


def test_the_next_time_of_a_repeating_to_do_is_in_the_words_of_whoever_wrote_it(env):
    """S-3163: the person ends one and the app makes the next, which makes nobody the author of its words."""
    _, cfg, store = env
    weekly = {"rule": "FREQ=WEEKLY", "phrase": "every week", "start": TODAY.isoformat()}

    def next_of(words, ctx):
        item = promised(env, words, due=TODAY, made=TODAY - timedelta(days=9), ctx=ctx)
        with store.transaction() as tx:
            tx.update("action", item, {"repeat": weekly}, ctx, read_version=tx.get("action", item).version)
        for _ in range(2):  # and the one after that
            ended = store.read().get("action", item)
            op = {"op": "action.close", "id": item}
            add_todo.apply_as_person(store, cfg, [op], "Done")
            chain = {"occurrence_of": ended.data.get("occurrence_of") or ended.id}
            (item,) = [a.id for a in store.read().find("action", chain) if a.data["status"] == "open"]
        return to_you.item_words(store.read(), cfg, item, words)

    assert next_of("Send you the floor plan", _ASSISTANT) == "Send me the floor plan"
    assert next_of("Tell the printer you agree", _PM) == "Tell the printer you agree"


def test_a_note_that_something_is_called_off_is_turned_round_too(env):
    _, cfg, store = env
    item = promised(env, "Send you the floor plan", due=None, made=TODAY)
    view = store.read()
    line = called_off_line(view, cfg, view.get("action", item))
    assert "Send me the floor plan" in line


def test_nobody_is_followed_up_on_the_day_they_promised_and_the_day_after_it_was_due_they_are(env):
    wait = env[1].ui.followups.question_after_days
    promised(env, "Send you the floor plan", due=TODAY + timedelta(days=4), made=TODAY)
    assert theirs(env).nudge is None
    assert theirs(env, TODAY + timedelta(days=wait)).nudge is not None


def test_a_promise_for_tomorrow_is_followed_up_once_tomorrow_has_passed(env):
    promised(env, "Send you the floor plan", due=TODAY + timedelta(days=1), made=TODAY)
    assert theirs(env, TODAY + timedelta(days=1)).nudge is None
    assert theirs(env, TODAY + timedelta(days=2)).nudge is not None


def test_a_message_goes_from_the_mailbox_of_the_side_it_is_about(monkeypatch):
    source = lambda n, sides: SimpleNamespace(id=n, sides=sides, account=f"{n}@example.com", settings={})  # noqa: E731
    own, shop, both = source("own", ["S-1"]), source("shop", ["S-2"]), source("both", ["S-1", "S-3"])
    monkeypatch.setattr(send_accounts, "_mail_sources", lambda _store, _cfg: [own, both, shop])
    pick = lambda *on: send_accounts.side_account(None, None, list(on))  # noqa: E731
    assert pick("S-2") == "shop@example.com" and pick("S-1", "S-1") == "own@example.com"
    # A mailbox that serves other sides as well, a message about two sides or none: no side decides it.
    assert pick("S-3") is None and pick("S-1", "S-2") is None and pick(None) is None and pick() is None
