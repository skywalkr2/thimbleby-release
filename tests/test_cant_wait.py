"""The words of a message that say it can't wait (S-3231): copied by the assistant, there in the message or let go with
the to-do kept, never from a program, a list or on somebody else's to-do; who says so; and nothing else follows."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from engine import merged_todo, person_same
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.dispatcher import process
from engine.forget_reach import FORGOTTEN_QUOTE
from engine.intake import hand_in
from engine.names import People
from engine.people_forget import forget_person
from engine.today_queue import held_for_hours, queue
from tests.test_reply_lines import (
    _TEST,
    ASKER,
    MY_ADDRESS,
    NOW,
    address_of,
    env,  # noqa: F401
    mail,
    me,
    named,
)
from tests.test_undated_todo import owner

ASK = "Please call the printer about the paper"
URGENT = "I need this as soon as you can"
BODY = f"{ASK}. {URGENT}.\n\nThanks"
STRANGER = ("Wren Harrow", "wren.harrow@example.com")


def tell(env, *answers, text: str | None = None, sender=None, extra=(), note: str = "", body: str = BODY):  # noqa: F811
    """Hand in a message (or only a note) and let the assistant give each answer in turn; the to-dos made and how many
    times it was asked."""
    ws, cfg, store = env
    before = {a.id for a in store.read().list("action")}
    if text is None and not note:
        text = mail(
            sender or named(ASKER, address_of(ASKER)), [("The person", MY_ADDRESS)], "The paper", body, extra=extra
        )
    asked: list[str] = []

    def respond(task) -> str:
        asked.append(task.request)
        return json.dumps({"summary": "One to-do.", "ops": [answers[min(len(asked), len(answers)) - 1]]})

    set_responder(respond)
    handed = hand_in(ws, store, pasted=text or "", note=note, now=NOW)
    process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=NOW)
    return [a for a in store.read().list("action") if a.id not in before], asked


def add(cfg, words: str | None = URGENT, *, owner: str | None = None, quote: str = ASK, **more) -> dict:
    return {
        "op": "action.add",
        "text": "Call the printer about the paper",
        "owners": [owner or me(cfg)],
        "evidence": {"quote": quote},
        **({"cant_wait": words} if words else {}),
        **more,
    }


def urgent_lines(env):  # noqa: F811
    ws, cfg, store = env
    return [x for x in queue(ws, store, cfg, NOW) if x.kind == "todo_now" and x.state == "urgent"]


def test_the_words_are_kept_with_who_says_so_and_the_to_do_has_its_line(env):  # noqa: F811
    (todo,), asked = tell(env, add(env[1]))
    kept = todo.data["cant_wait"]
    assert (kept["quote"], kept["by"], kept["sender"]) == (URGENT, ASKER["id"], None)
    assert kept["source"] == todo.data["source"] and todo.data["due"] is None and len(asked) == 1
    (line,) = urgent_lines(env)
    assert (list(line.actions), line.person) == ([todo.id], ASKER["id"])


def test_words_the_message_does_not_have_go_back_once_and_are_then_let_go_with_the_to_do_kept(env):  # noqa: F811
    (todo,), asked = tell(env, add(env[1], "answer me this very minute"))
    assert todo.data["cant_wait"] is None and todo.data["text"] and urgent_lines(env) == []
    assert len(asked) > 1 and "cant_wait" in asked[1]


def test_the_words_copied_right_on_the_second_try_are_kept(env):  # noqa: F811
    (todo,), _ = tell(env, add(env[1], "answer me this very minute"), add(env[1]))
    assert todo.data["cant_wait"]["quote"] == URGENT


@pytest.mark.parametrize(
    "extra",
    [("Auto-Submitted: auto-generated",), ("List-Id: Offers <offers.example.com>",), ("Precedence: bulk",)],
)
def test_words_from_a_program_or_a_list_are_let_go_and_the_to_do_is_kept(env, extra):  # noqa: F811
    (todo,), asked = tell(env, add(env[1]), extra=extra)
    assert todo.data["cant_wait"] is None and urgent_lines(env) == [] and len(asked) == 1


@pytest.mark.parametrize("message", [{"bulk": True}, {"automatic": "generated"}])
def test_the_mail_services_own_marks_let_the_words_go_too(env, message):  # noqa: F811
    ws, cfg, store = env
    text = mail(named(ASKER, address_of(ASKER)), [("The person", MY_ADDRESS)], "The paper", BODY)
    handed = hand_in(ws, store, pasted=text, now=NOW)
    with store.transaction() as tx:
        source = tx.get("source", handed.source)
        watched = {"watched": {"source": "lists", "key": "m1", "change": "new"}}
        tx.update("source", source.id, watched, _TEST, read_version=source.version)
        seen = {"source": "lists", "key": "m1", "title": "The paper", "content_hash": source.data["content_hash"]}
        tx.create("snapshot", {**seen, "seen_at": NOW, "message": message}, _TEST)
    before = {a.id for a in store.read().list("action")}
    set_responder(lambda task: json.dumps({"summary": "One to-do.", "ops": [add(cfg)]}))
    process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=NOW)
    (todo,) = [a for a in store.read().list("action") if a.id not in before]
    assert todo.data["cant_wait"] is None


def test_on_somebody_elses_to_do_the_words_are_let_go(env):  # noqa: F811
    theirs = owner()  # someone of the person's own team, whose to-dos are tracked
    body = f"{theirs['full_name']}, please call the printer about the paper. {URGENT}."
    quote = f"{theirs['full_name']}, please call the printer"
    (todo,), _ = tell(env, add(env[1], owner=theirs["id"], quote=quote), body=body)
    assert todo.data["cant_wait"] is None and [o["person"] for o in todo.data["owners"]] == [theirs["id"]]


def test_a_sender_nobody_knows_is_named_by_their_address(env):  # noqa: F811
    (todo,), _ = tell(env, add(env[1]), sender=STRANGER)
    assert (todo.data["cant_wait"]["by"], todo.data["cant_wait"]["sender"]) == (None, STRANGER[1])
    assert urgent_lines(env)[0].sender == STRANGER[1]


@pytest.mark.parametrize("whose", ["somebody on file", "the user", "an address as a name"])
def test_a_stranger_who_writes_under_a_known_name_is_never_shown_as_that_person(env, whose):  # noqa: F811
    cfg, store = env[1], env[2]
    mine = store.read().get("person", me(cfg)).data["full_name"]
    name = {"somebody on file": ASKER["full_name"], "the user": mine}.get(whose, address_of(ASKER))
    (todo,), _ = tell(env, add(cfg), sender=(name, "x@example.net"))
    assert (todo.data["cant_wait"]["by"], todo.data["cant_wait"]["sender"]) == (None, "x@example.net")
    (line,) = urgent_lines(env)
    assert (line.person, line.sender) == (None, "x@example.net")


def test_what_a_stranger_says_somebody_on_file_said_names_nobody(env):  # noqa: F811
    op = {**add(env[1]), "said_by": ASKER["id"]}
    (strange,), _ = tell(env, op, sender=STRANGER)
    assert (strange.data["cant_wait"]["by"], strange.data["cant_wait"]["sender"]) == (None, None)


def test_mail_from_the_persons_own_mailbox_and_their_own_note_are_theirs(env):  # noqa: F811
    cfg = env[1]
    (mailed,), _ = tell(env, add(cfg), sender=("Me", MY_ADDRESS))
    assert mailed.data["cant_wait"]["by"] == me(cfg)
    note = f"{ASK} again, I need it as soon as I can."
    (noted,), _ = tell(
        env,
        add(cfg, "I need it as soon as I can", quote=f"{ASK} again", text="Call the printer a second time"),
        note=note,
    )
    assert (noted.data["cant_wait"]["by"], noted.data["cant_wait"]["source"]) == (me(cfg), "note")


@pytest.mark.parametrize(
    "body",
    [
        f"{ASK}.\n\nOn Mon, 12 Oct 2026 at 09:00, Marco Orrin <marco.orrin@example.com> wrote:\n> {URGENT}.\n",
        f"{ASK}.\n\n-- \nMaud\n{URGENT}\n",
    ],
    ids=["an older message", "a signature"],
)
def test_words_only_an_older_message_or_a_signature_has_make_no_line(env, body):  # noqa: F811
    (todo,), _ = tell(env, add(env[1]), body=body)
    assert todo.data["cant_wait"] is None and urgent_lines(env) == []


def test_what_a_message_says_at_night_waits_with_the_rest_of_it(env):  # noqa: F811
    ws, cfg, store = env
    cfg = ws.config(env={"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC", "COCKPIT__STEWARD__HOLD_OUTSIDE_HOURS": "true"})
    (todo,), _ = tell(env, add(cfg))
    source = store.read().get("source", todo.data["source"])
    night = NOW.replace(hour=23, minute=0)
    with store.transaction() as tx:
        tx.update("source", source.id, {"received_at": night.isoformat()}, _TEST, read_version=source.version)
        for request in tx.find("request", {"source": source.id}):  # it came from a mailbox, not from the person
            tx.update("request", request.id, {"origin": "input"}, _TEST, read_version=request.version)

    def shown(now):
        return [x.actions for x in queue(ws, store, cfg, now) if x.kind == "todo_now" and x.state == "urgent"]

    assert shown(night + timedelta(minutes=5)) == []
    count, until = held_for_hours(ws, store, cfg, night + timedelta(minutes=5))
    assert count and until > night
    assert shown(until + timedelta(minutes=1)) == [[todo.id]]


def test_at_night_it_waits_with_the_question_about_it_and_is_counted_once(env):  # noqa: F811
    """S-3274"""
    ws, cfg, store = env
    cfg = ws.config(env={"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC", "COCKPIT__STEWARD__HOLD_OUTSIDE_HOURS": "true"})
    (todo,), _ = tell(env, add(cfg))
    source = store.read().get("source", todo.data["source"])
    night = NOW.replace(hour=23, minute=0)
    asked = {
        "title": "Which paper is it?",
        "kind": "decision",
        "to": me(cfg),
        "status": "open",
        "source": source.id,
        "resolves": {"kind": "decision", "action": todo.id},
    }
    with store.transaction() as tx:
        tx.update("source", source.id, {"received_at": night.isoformat()}, _TEST, read_version=source.version)
        for request in tx.find("request", {"source": source.id}):
            tx.update("request", request.id, {"origin": "input"}, _TEST, read_version=request.version)
    later = night + timedelta(minutes=5)
    alone, _ = held_for_hours(ws, store, cfg, later)
    with store.transaction() as tx:
        tx.create("question", asked, _TEST)
    about = [x for x in queue(ws, store, cfg, later) if todo.id in x.actions or x.kind in ("decision", "question")]
    assert about == []
    count, until = held_for_hours(ws, store, cfg, later)
    assert count == alone and any(todo.id in x.actions or x.question for x in queue(ws, store, cfg, until))


def test_a_strangers_words_come_after_what_the_person_has_to_do_today(env):  # noqa: F811
    ws, cfg, store = env
    (strange,), _ = tell(env, add(cfg), sender=STRANGER)
    mine = {
        "text": "Water the plants",
        "owners": [{"person": me(cfg)}],
        "status": "open",
        "due": NOW.date().isoformat(),
    }
    with store.transaction() as tx:
        due = tx.create("action", mine, _TEST)
    order = [x.actions[0] for x in queue(ws, store, cfg, NOW) if x.kind == "todo_now"]
    assert order.index(due.id) < order.index(strange.id)


def test_it_is_not_counted_among_the_to_dos_to_give_a_date_and_moves_nothing_else(env):  # noqa: F811
    ws, cfg, store = env
    (plain,), _ = tell(env, add(cfg, None))
    (todo,), _ = tell(env, add(cfg, quote="call the printer about the paper", text="Order the paper"))
    counted = [a for x in queue(ws, store, cfg, NOW) if x.kind == "needs_date" for a in x.actions]
    assert todo.id not in counted
    same = {k for k in plain.data if plain.data[k] != todo.data[k]} - {"id", "text", "evidence", "source", "cant_wait"}
    assert same == set(), "the words change nothing but themselves"


def test_joining_two_to_dos_keeps_the_words_of_the_one_that_has_them(env):  # noqa: F811
    cfg, store = env[1], env[2]
    (plain,), _ = tell(env, add(cfg, None))
    (todo,), _ = tell(env, add(cfg, text="Ring the printer about the paper"))
    view = store.read()
    people = People(store, cfg)
    assert merged_todo.taken(view, cfg, people, plain, todo)["cant_wait"] == todo.data["cant_wait"]
    assert "cant_wait" not in merged_todo.taken(view, cfg, people, todo, plain)


def test_forgetting_who_said_it_takes_the_words_and_the_name(env):  # noqa: F811
    ws, cfg, store = env
    (todo,), _ = tell(env, add(cfg))
    forget_person(
        ws, store, cfg, ASKER["id"], read_version=store.read().get("person", ASKER["id"]).version, summary="Forgotten"
    )
    kept = store.read().get("action", todo.id).data["cant_wait"]
    assert URGENT not in json.dumps(kept)
    assert kept["quote"] == FORGOTTEN_QUOTE


def test_who_says_so_follows_when_two_entries_of_one_person_are_joined(env):  # noqa: F811
    ws, cfg, store = env
    (todo,), _ = tell(env, add(cfg))
    assert todo.data["cant_wait"]["by"] == ASKER["id"]
    other = next(p.id for p in store.read().list("person") if p.id not in {ASKER["id"], me(cfg)})
    person_same.join(ws, store, cfg, other, ASKER["id"])
    assert store.read().get("action", todo.id).data["cant_wait"]["by"] == other
