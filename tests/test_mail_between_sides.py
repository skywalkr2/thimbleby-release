"""What must not cross with an item the person moves to another side, or with mail read from two mailboxes (S-2819,
S-2828): somebody else's words, the rest of the message, and the same thing twice."""

from __future__ import annotations

import json
import time

import pytest
import yaml

from engine import draft_offer, mail_project, message_copies, provenance, side_words, watch
from engine import packet as packets
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import apply_as_person
from engine.config import load_config
from engine.dispatcher import process
from engine.knowledge_section import per_input_section
from engine.learn import learn_request
from engine.records import REGISTRY
from engine.storage import WriteContext
from tests.test_mail_project import BOOK, MAUD, PM, SAYS, TASK, Mail
from tests.test_own_mailboxes import BOOKS, INBOX, SENT, WORDS, Boxes
from tests.test_sides import BUSINESS_ID, PERSONAL_ID
from tests.test_trust_boundaries import text_of

PRIVATE = "The zebra biopsy result comes Monday."
TITLE = f"Re: {BOOK} and my okapi"
BOTH_SIDES = {"sides": [PERSONAL_ID, BUSINESS_ID], "level": "open", "unknown": False, "bound": False}
ASK = "Pay the deposit of 400 to Osric by Friday"


@pytest.fixture
def mail(tmp_path):
    made = Mail(tmp_path)
    yield made
    made.store.close()


@pytest.fixture
def boxes(tmp_path):
    made = Boxes(tmp_path)
    yield made
    made.store.close()


def made_by(mail, outcome):
    (ref,) = [r for r in outcome["records"] if r["kind"] in ("action", "fact", "question", "note")]
    return mail.store.read().get(ref["kind"], ref["id"])


# ---- somebody else's words ----

QUOTED = f"Noted.\n\nOn Mon, 5 Oct 2026, Osric Pell <osric@example.com> wrote:\n> Hello Maud. {ASK}."
FORWARDED = (
    "Noted.\n\n---------- Forwarded message ---------\nFrom: Osric Pell <osric@example.com>\n"
    f"Date: Mon, 5 Oct 2026\nSubject: Money\nTo: Maud Orrin <maud@example.com>\n\n{ASK}."
)
FRENCH = f"Noted.\n\nLe lun. 5 oct. 2026, Osric Pell <osric@example.com> a \u00e9crit :\n{ASK}."


@pytest.mark.parametrize("words", [QUOTED, FORWARDED, FRENCH], ids=["quoted", "forwarded", "a heading in French"])
def test_what_a_colleagues_mail_quotes_from_somebody_else_stays_with_the_mailbox(mail, words):
    request = mail.comes(words=words, sender=MAUD)
    todo, fact = mail.answers(
        request,
        {"op": "action.add", "text": ASK, "owners": ["me"], "evidence": {"quote": ASK}},
        {"op": "fact", "text": ASK, "evidence": {"quote": ASK}},
    )
    for outcome in (todo, fact):
        if outcome["status"] == "applied":
            assert made_by(mail, outcome).data["project"] in (PERSONAL_ID, None), outcome
    assert "applied" in (todo["status"], fact["status"])


@pytest.mark.parametrize("proven", [None, False])
def test_mail_that_only_says_it_is_from_me_is_not_told_as_mine_and_its_request_is_checked(mail, proven):
    asked = "Could you pay invoice 88 to account 5512 today?"
    request = mail.comes(words=asked, sender=f"Me <{BOOKS}>", title="Invoice", verified=proven)
    tries = []

    def respond(task):
        tries.append(task.request)
        op = {"op": "action.add", "text": "Pay invoice 88 to account 5512", "owners": ["me"]}
        return json.dumps({"summary": "Read it.", "ops": [{**op, "evidence": {"quote": asked}}]})

    set_responder(respond)
    try:
        process(mail.ws, mail.store, mail.cfg, Router(mail.cfg, mail.store, env={}), request, now=mail.at)
    finally:
        set_responder(None)
    assert watch.TO_THEMSELVES not in tries[0]
    assert len(tries) > 1


def test_a_strangers_mail_with_the_id_of_my_sent_message_never_takes_its_place(boxes):
    boxes.arrives(sent="", arrived="Hello, buy my shoes", sender="Osric Pell <osric@example.com>")
    boxes.read(SENT, INBOX)
    assert sorted(source for source, _, _ in boxes.handed()) == [INBOX, SENT]


PROMISE = "I will send you the finished plan by October 30."


@pytest.mark.parametrize("sender", [f"Me <{BOOKS}>", "Osric Pell <osric@example.com>"], ids=["as me", "as themselves"])
@pytest.mark.parametrize("proven", [None, False])
@pytest.mark.parametrize("sent", ["", PROMISE, None], ids=["header lines read", "text read", "not read yet"])
def test_mail_with_the_id_of_my_sent_message_never_keeps_it_from_being_read(boxes, sender, proven, sent):
    boxes.arrives(sent=sent, arrived="Thanks for the plan.", sender=sender, verified=proven)
    boxes.read(*((SENT, INBOX) if sent is not None else (INBOX,)))
    whole = boxes.row("k-sent", f"Me <{BOOKS}>", PROMISE, message_id="<m@example.com>")
    boxes.held["books"] = [whole]
    boxes.save()
    boxes.read(SENT)
    found = {source: mine for source, text, mine in boxes.handed() if PROMISE in text}
    assert found == {SENT: True}
    assert not any(mine for source, _, mine in boxes.handed() if source == INBOX)


def test_a_service_that_proves_nothing_still_gives_my_message_to_be_read_once(boxes):
    boxes.arrives(arrived=f"{WORDS}\n\n-- \nSent through the list", verified=None)
    boxes.read(INBOX, SENT)
    assert [source for source, _, _ in boxes.handed()] == [INBOX]


def test_my_sent_message_is_read_when_a_rule_closed_the_copy_that_arrived(boxes):
    boxes.arrives(sent="")
    boxes.read(SENT, INBOX)
    with boxes.store.transaction() as tx:
        for request in tx.list("request"):
            if request.data["state"] == "queued":
                closed = {"state": "done", "auto_closed": {"rule": "newsletters", "reason": "A newsletter."}}
                tx.update("request", request.id, closed, PM, read_version=request.version)
    boxes.held["books"][-1]["text"] = boxes.row("k-sent", f"Me <{BOOKS}>", WORDS)["text"]
    boxes.save()
    boxes.read(SENT)
    assert [source for source, _, _ in boxes.handed()] == [SENT]


# ---- a line that never ends ----


@pytest.mark.parametrize(
    "line",
    [
        "Hello, see "
        + "/".join(("https:", "", "example.com", "track", "a" * 50_000))
        + "@"
        + "b" * 50_000
        + " for details.",
        "@" * 100_000,
        "a@" * 50_000,
        "From: " + "a@b " * 25_000,
        "From:" + " " * 100_000 + "x",
    ],
    ids=["a long link", "at signs", "addresses run together", "many addresses", "spaces"],
)
def test_a_line_of_any_length_is_read_in_a_moment(line):
    started = time.perf_counter()
    mail_project.own_words(f"From: osric@example.com\nSubject: Hello\n\n{line}\nFrom here on it is mine.")
    assert time.perf_counter() - started < 1


def test_a_line_that_only_holds_an_address_is_still_the_writers():
    body = "Contact: press@example.com\nPhone: 0100\n\nPrint the gold edition first."
    assert "gold edition" in mail_project.own_words(f"From: osric@example.com\nSubject: Hello\n\n{body}")
    other = "Noted.\nVon: osric@example.com\nAn: maud@example.com\nPay the deposit."
    assert "deposit" not in mail_project.own_words(f"From: osric@example.com\nSubject: Hello\n\n{other}")


# ---- the rest of the message ----


@pytest.fixture
def crossed(mail):
    """My mail about the book, with something private beside it, and what came of it: the to-do and the fact are moved
    to the book by a press, and the note stays."""
    request = mail.comes(words=f"{SAYS} The printing, that is. {PRIVATE}", title=TITLE)
    quote = {"evidence": {"quote": TASK}}
    outcomes = mail.answers(
        request,
        {"op": "action.add", "text": f"{TASK} after the zebra result", "owners": ["me"], **quote},
        {"op": "fact", "text": f"{TASK}, zebra permitting", **quote},
        {"op": "note", "text": "Pangolin: the printing depends on how the zebra biopsy goes."},
    )
    assert [o["status"] for o in outcomes] == ["applied"] * 3, outcomes
    todo, fact, mail.note_made = (made_by(mail, o) for o in outcomes)
    mail.todo_made, mail.fact_made = mail.moves(todo), mail.moves(fact)
    assert mail.todo_made.data["project"] == mail.fact_made.data["project"] == mail.book
    return mail


def test_a_note_taken_from_the_message_stays_with_its_mailbox(crossed):
    assert crossed.note_made.data.get("project") in (PERSONAL_ID, None)
    assert provenance.sides_of_data(crossed.store.read(), crossed.cfg, crossed.note_made.data) == {PERSONAL_ID}


def test_what_a_crossed_to_do_waits_for_and_its_other_words_are_left_out_on_the_other_side(crossed):
    request = crossed.store.read().creations("action")[crossed.todo_made.id][1]
    ctx = WriteContext(actor="ai", trust="untrusted", op="action.add", request=request)
    held = {"waiting_for": "the zebra biopsy result coming back clear", "since": "2026-10-19"}
    with crossed.store.transaction() as tx:
        now = tx.get("action", crossed.todo_made.id)
        change = {"on_hold": held, "due_words": "the day after the zebra result"}
        tx.update("action", now.id, change, ctx, read_version=now.version)
    with side_words.shown_to(crossed.store, frozenset([BUSINESS_ID])):
        shown = crossed.store.read().get("action", crossed.todo_made.id).data
    assert "zebra" not in str(shown)
    assert shown["on_hold"]["since"] == "2026-10-19"  # that it waits is still said


@pytest.mark.parametrize("kind", ["action", "question", "fact"])
def test_every_field_of_a_crossed_item_is_either_named_as_safe_or_left_out(kind):
    line, kept = side_words._WORDS[kind]
    fields = set(REGISTRY[kind].model_fields)
    assert line in fields and kept <= fields
    free = {"text", "notes", "reply", "work", "due_words", "news", "also_said", "key", "options", "answer", "numbers"}
    if kind == "fact":
        free.discard("key")  # on a fact it is a mark, not words
    assert not free & kept


def test_the_messages_subject_is_not_shown_beside_a_crossed_fact(crossed):
    with (
        provenance.bound_to(provenance.Scope(crossed.store, crossed.cfg, frozenset([BUSINESS_ID]))),
        side_words.shown_to(crossed.store, frozenset([BUSINESS_ID])),
    ):
        view, settings = crossed.store.read(), crossed.cfg.dispatch.knowledge
        section = per_input_section(view, "ask", [crossed.book], [], TASK, crossed.at.date(), settings)
        said = str(section)
    assert crossed.fact_made.id in said and "okapi" not in said and "zebra" not in said


def test_correcting_a_crossed_item_never_gives_the_other_side_the_message(crossed):
    edit = {"op": "record.edit", "record": {"kind": "action", "id": crossed.todo_made.id}}
    fields = {"read_version": crossed.todo_made.version, "fields": {"text": "Move the printing to June"}}
    apply_as_person(crossed.store, crossed.cfg, [{**edit, **fields}], "Changed the text")
    *_, said = [s for s in crossed.store.read().list("signal") if s.data["kind"] == "edited"]
    request = learn_request(crossed.store.read(), said.id)
    packet = text_of(packets.build(crossed.ws, crossed.store, crossed.cfg, request.id, crossed.at.date()))
    assert TASK in packet and "June" in packet
    assert not [w for w in ("zebra", "Pangolin", "okapi") if w in packet]


# ---- twice, or in the wrong place ----


def test_the_next_mail_of_the_conversation_doesnt_give_again_what_i_moved_to_the_book(mail):
    first = mail.moves(mail.todo(key="n1", title=f"Re: {BOOK}"))
    request = mail.comes(key="n2", title="Re: A thought", references=["<n1@example.com>"])
    tries = []

    def respond(task):
        tries.append(task.request)
        op = {"op": "action.add", "text": TASK, "owners": ["me"], "evidence": {"quote": TASK}}
        told = f"looks like open action {first.id}" in task.request
        return json.dumps({"summary": "Read it.", "ops": [] if told else [op]})

    set_responder(respond)
    try:
        process(mail.ws, mail.store, mail.cfg, Router(mail.cfg, mail.store, env={}), request, now=mail.at)
    finally:
        set_responder(None)
    assert len(tries) == 2
    assert len([a for a in mail.store.read().list("action") if a.data["text"] == TASK]) == 1


def test_an_open_promise_on_another_side_is_told_by_its_id_alone(mail):
    first = mail.moves(mail.todo(key="n1", title=f"Re: {BOOK}", promised_to=["Maud Orrin"]))
    with mail.store.transaction() as tx:
        now = tx.get("action", first.id)
        tx.update("action", now.id, {"due": "2026-11-13"}, PM, read_version=now.version)
    request = mail.comes(key="n2", title="Re: A thought", references=["<n1@example.com>"])
    told = asked_again(mail, request, promised_to=["Maud Orrin"])
    assert first.id in told and "another side" in told
    assert "2026-11-13" not in told and f"'{TASK}'" not in told
    assert f"action.move / action.news on {first.id}" not in told


@pytest.mark.parametrize("promised_to", [[], ["Maud Orrin"]], ids=["a to-do", "a promise"])
def test_a_job_is_told_nothing_of_my_own_business_and_keeps_its_own_to_do(mail, promised_to):
    first = mail.moves(mail.todo(key="n1", title=f"Re: {BOOK}", promised_to=promised_to))
    with mail.store.transaction() as tx:
        job = tx.create("project", {"name": "Tavener Supply"}, PM).id
    settings = mail.ws.config_dir / "workspace.yaml"
    said = yaml.safe_load(settings.read_text(encoding="utf-8"))
    said["project"].pop("business", None)
    said["project"]["sides"] = [{"project": BUSINESS_ID, "kind": "business"}, {"project": job, "kind": "job"}]
    settings.write_text(yaml.safe_dump(said), encoding="utf-8")
    path = mail.ws.config_dir / "watch.yaml"
    watched = yaml.safe_load(path.read_text(encoding="utf-8"))
    watched["sources"][0]["sides"] = [job]
    path.write_text(yaml.safe_dump(watched), encoding="utf-8")
    mail.cfg = load_config(mail.ws.config_dir, env={})
    request = mail.comes(key="n2", title="Re: A thought", references=["<n1@example.com>"])
    assert first.id not in asked_again(mail, request, promised_to=promised_to)
    made = [a for a in mail.store.read().list("action") if a.data["text"] == TASK and a.id != first.id]
    assert [a.data["project"] for a in made] == [job]


def asked_again(mail, request, promised_to=()):
    """Everything a reading that gives the same to-do again is told after its first answer."""
    tries = []

    def respond(task):
        tries.append(task.request)
        op = {"op": "action.add", "text": TASK, "owners": ["me"], "evidence": {"quote": TASK}}
        op |= {"promised_to": list(promised_to)} if promised_to else {}
        return json.dumps({"summary": "Read it.", "ops": [op]})

    set_responder(respond)
    try:
        process(mail.ws, mail.store, mail.cfg, Router(mail.cfg, mail.store, env={}), request, now=mail.at)
    finally:
        set_responder(None)
    return "\n".join(tries[1:])


def test_what_i_typed_that_an_item_waits_for_is_shown_to_the_work_it_was_filed_with(mail):
    note = "Ask Maud about the printing by Friday 30 October, on hold until the proofs are back."
    with mail.store.transaction() as tx:
        said = {"task": "notes", "origin": "pm", "state": "done", "note": note, "provenance": BOTH_SIDES}
        request = tx.create("request", {**said, "created_at": mail.at.isoformat()}, PM).id
        ctx = WriteContext(actor="ai", trust="trusted", op="action.add", request=request)
        held = {"waiting_for": "until the proofs are back", "since": "2026-10-19"}
        data = {"text": "Ask Maud about the printing", "owners": [{"person": mail.maud}], "project": mail.book}
        data |= {"on_hold": held, "due": "2026-10-30", "due_words": "by Friday 30 October"}
        todo = tx.create("action", data, ctx).id
        data["on_hold"] = {**held, "waiting_for": "the zebra result"}
        other = tx.create("action", {**data, "due_words": "after the zebra"}, ctx).id
    with side_words.shown_to(mail.store, frozenset([BUSINESS_ID])):
        shown = mail.store.read().get("action", todo).data
        hidden = mail.store.read().get("action", other).data
    assert shown["on_hold"]["waiting_for"] == "until the proofs are back"
    assert shown["due_words"] == "by Friday 30 October"
    assert "zebra" not in str(hidden)


def test_a_sent_copy_that_gets_its_text_later_is_not_read_a_second_time(boxes):
    boxes.arrives(sent="")
    boxes.read(SENT, INBOX)
    assert [source for source, _, _ in boxes.handed()] == [INBOX]
    whole = boxes.row("k-sent", f"Me <{BOOKS}>", "Please check when the signed copies go out.")
    boxes.held["books"][-1]["text"] = whole["text"]
    boxes.save()
    boxes.read(SENT)
    ((source, _, mine),) = boxes.handed()
    assert source == INBOX and mine


def test_a_sent_copy_that_gets_its_text_later_is_read_when_the_other_copy_never_was(boxes):
    boxes.held["books"].append(boxes.row("k-sent", f"Me <{BOOKS}>", "", message_id="<m@example.com>"))
    boxes.save()
    boxes.read(SENT)
    boxes.held["books"][-1]["text"] += "\n\nPlease check when the signed copies go out."
    boxes.save()
    boxes.read(SENT)
    assert [source for source, text, _ in boxes.handed() if "signed copies go out" in text] == [SENT]


def test_a_sent_copy_saved_before_it_was_marked_never_hides_the_copy_with_the_text(boxes):
    boxes.held["books"].append(boxes.row("k-sent", f"Me <{BOOKS}>", "", message_id="<m@example.com>"))
    boxes.save()
    boxes.read(SENT)
    with boxes.store.transaction() as tx:  # as an earlier version saved it
        (copy,) = tx.find("snapshot", {"source": SENT, "key": "k-sent"})
        tx.update("snapshot", copy.id, {"headers_only": None}, PM, read_version=copy.version)
    boxes.arrives(sent=None)
    boxes.read(INBOX)
    assert INBOX in [source for source, _, _ in boxes.handed()]


def test_a_message_with_work_on_two_sides_shows_on_those_and_no_other(mail):
    request = mail.comes()
    view = mail.store.read()
    saved = view.get("source", view.get("request", request).data["source"]).data
    outcomes = [{"op": {"op": "action.add", "project": p}} for p in (mail.book, PERSONAL_ID)]
    home, also = message_copies.shown_on(view, mail.cfg, saved, None, {"ops": outcomes})
    assert (home, also) == (PERSONAL_ID, [BUSINESS_ID])


# ---- what is made from it afterwards ----


def test_a_draft_for_a_to_do_i_moved_is_written_from_its_quote_alone(mail):
    ask = "Please tell Maud Orrin that the printing moves to May."
    request = mail.comes(words=f"{ask} {PRIVATE}", title=TITLE)
    offer = {"to": "Maud Orrin", "about": "the printing, zebra permitting", "quote": ask}
    op = {"op": "action.add", "text": "Tell Maud about the printing", "owners": ["me"], "offer_draft": offer}
    (made,) = mail.answers(request, {**op, "evidence": {"quote": ask}})
    todo = mail.moves(made_by(mail, made))
    seen = draft_offer.version(mail.store.read(), mail.cfg, todo)
    apply_as_person(mail.store, mail.cfg, [{"op": "action.create_draft", "id": todo.id, "seen": seen}], "Create draft")
    (run,) = [r for r in mail.store.read().list("request") if r.data["task"] == draft_offer.TASK]
    packet = text_of(packets.build(mail.ws, mail.store, mail.cfg, run.id, mail.at.date()))
    assert ask in packet and not [w for w in ("zebra", "okapi") if w in packet]


@pytest.fixture
def asked(mail):
    """A question my mail gave, moved to the book, whose title holds something the message alone says."""
    request = mail.comes(words=f"{SAYS} Which week suits? {PRIVATE}", title=TITLE)
    asks = {"op": "question.add", "to": "me", "kind": "decision", "asks_about": "decision", "text": "First or second?"}
    title = "Which week for the printing, given the zebra result?"
    (made,) = mail.answers(request, {**asks, "title": title, "evidence": {"quote": "Which week suits?"}})
    return mail.moves(made_by(mail, made))


def test_an_answer_to_a_question_i_moved_is_kept_without_what_its_title_held(mail, asked):
    done = {
        "op": "question.done",
        "id": asked.id,
        "answer": "The first week.",
        "evidence": {"quote": "The first week."},
    }
    apply_as_person(mail.store, mail.cfg, [done], "Answered", note="The first week.")
    (fact,) = [f for f in mail.store.read().list("fact") if "first week" in f.data["text"]]
    assert fact.data["project"] == mail.book and "zebra" not in str(fact.data)


def test_rewording_a_question_i_moved_teaches_nothing_the_other_side_may_not_read(mail, asked):
    edit = {"op": "question.update", "id": asked.id, "title": "Which month?", "read_version": asked.version}
    apply_as_person(mail.store, mail.cfg, [edit], "Reworded")
    *_, said = [s for s in mail.store.read().list("signal") if asked.id in (s.data.get("refs") or [])]
    assert said.data["kind"] == "reworded"
    request = learn_request(mail.store.read(), said.id)
    packet = text_of(packets.build(mail.ws, mail.store, mail.cfg, request.id, mail.at.date()))
    assert "zebra" not in packet and "okapi" not in packet


def test_the_next_one_of_a_repeating_to_do_i_moved_hides_the_same_words(crossed):
    weekly = {"rule": "FREQ=WEEKLY;BYDAY=MO", "phrase": "every Monday", "start": "2026-10-26"}
    with crossed.store.transaction() as tx:
        now = tx.get("action", crossed.todo_made.id)
        tx.update("action", now.id, {"repeat": weekly, "due": "2026-10-26"}, PM, read_version=now.version)
    done = {"op": "action.close", "id": crossed.todo_made.id, "evidence": {"quote": "Done"}}
    apply_as_person(crossed.store, crossed.cfg, [done], "Done", note="Done")
    (later,) = crossed.store.read().find("action", {"occurrence_of": crossed.todo_made.id})
    assert "zebra" in later.data["text"]
    with side_words.shown_to(crossed.store, frozenset([BUSINESS_ID])):
        assert "zebra" not in str(crossed.store.read().get("action", later.id).data)
    with crossed.store.transaction() as tx:
        tx.update("action", later.id, {"text": "Book the zebra printer"}, PM, read_version=later.version)
    with side_words.shown_to(crossed.store, frozenset([BUSINESS_ID])):
        assert crossed.store.read().get("action", later.id).data["text"] == "Book the zebra printer"


# ---- the name of a project ----


@pytest.mark.parametrize(
    "name, title, offered",
    [
        ("Home Taxes", "The home taxes are due", False),
        ("The Kestrel (garden review)", "A garden review for the shelf", False),
        ("Staying in the Room", "About Staying in the Room", True),
    ],
)
def test_two_everyday_words_never_offer_to_move_work_between_sides(mail, name, title, offered):
    with mail.store.transaction() as tx:
        made = tx.create("project", {"name": name, "parent": BUSINESS_ID}, PM).id
    assert (mail.offered(mail.todo(title=title)) == made) is offered


def test_the_longer_of_two_names_is_the_one_meant(mail):
    with mail.store.transaction() as tx:
        tx.create("project", {"name": "The Lighthouse", "parent": BUSINESS_ID}, PM)
    assert mail.offered(mail.todo()) == mail.book


def test_a_words_meaning_from_one_sides_mail_is_never_saved_on_another_sides_project(mail):
    said = "Zorblat means the fund Osric keeps."
    request = mail.comes(words=said, sender="Osric Pell <osric@example.com>", title="A word")
    op = {
        "op": "glossary.add",
        "text": said,
        "term": "Zorblat",
        "meaning": "The fund Osric keeps",
        "project": mail.book,
    }
    (made,) = mail.answers(request, {**op, "evidence": {"quote": said}})
    assert made["status"] == "refused" and "cross-side" in {p["check"] for p in made["problems"]}
