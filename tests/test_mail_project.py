"""Mail in one mailbox about a project on another side of the person's (S-2828): what comes of it offers the project,
between Personal and the person's own business, and one press moves it there."""

from __future__ import annotations

import json

import pytest
import yaml

from engine import filing, side_words, sides, watch
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import undo
from engine.config import load_config
from engine.dispatcher import process
from engine.record_page import page
from engine.storage import WriteContext
from tests.test_own_mailboxes import BOOKS, HOME, INBOX, SENT, Boxes
from tests.test_sides import BUSINESS_ID, PERSONAL_ID

PM = WriteContext(actor="pm", trust="trusted", op="test.mail_project")
BOOK = "The Lighthouse Keepers"
TASK = "Move the printing to May"
SAYS = f"{TASK}, please."
MAUD = "Maud Orrin <maud@example.com>"


class Mail(Boxes):
    """The two mailboxes, a book on the business side and somebody who works on it."""

    def __init__(self, tmp_path):
        super().__init__(tmp_path)
        with self.store.transaction() as tx:
            self.book = tx.create("project", {"name": BOOK, "parent": BUSINESS_ID}, PM).id
            self.other = tx.create("project", {"name": "The Harbor Papers", "parent": BUSINESS_ID}, PM).id
            self.garden = tx.create("project", {"name": "The Back Garden", "parent": PERSONAL_ID}, PM).id
            person = {"full_name": "Maud Orrin", "how_to_reach": {"email": "maud@example.com"}, "name_verified": True}
            self.maud = tx.create("person", {**person, "sides": [BUSINESS_ID]}, PM).id

    def comes(self, words=SAYS, *, key="n1", sender=f"Me <{HOME}>", title=f"Re: {BOOK}", references=(), **said):
        row = self.row(key, sender, words, title=title, received=self.at, **said)
        self.held["home"].append({**row, "references": list(references)})
        self.save()
        self.read(INBOX)
        view = self.store.read()
        for request in view.list("request"):
            source = view.get("source", request.data["source"]).data if request.data.get("source") else {}
            if (source.get("watched") or {}).get("key") == key and request.data["state"] == "queued":
                return request.id
        raise AssertionError("nothing was handed in")

    def answers(self, request, *ops):
        def respond(task):
            self.packet = f"{task.stable}\n{task.request}"
            return json.dumps({"summary": "Read it.", "ops": list(ops)})

        set_responder(respond)
        try:
            change = process(self.ws, self.store, self.cfg, Router(self.cfg, self.store, env={}), request, now=self.at)
        finally:
            set_responder(None)
        return self.store.read().get("changeset", change).data["ops"]

    def todo(self, *, project=None, promised_to=(), **mail):
        """The to-do that came of one message."""
        request = self.comes(**mail)
        op = {"op": "action.add", "text": TASK, "owners": ["me"], "evidence": {"quote": TASK}}
        op |= {"promised_to": list(promised_to)} if promised_to else {}
        (made,) = self.answers(request, {**op, **({"project": project} if project else {})})
        assert made["status"] == "applied", made
        return self.store.read().get("action", made["records"][0]["id"])

    def on(self, *projects):
        """The to-dos, facts and questions on any of these projects."""
        view = self.store.read()
        items = [r for kind in ("action", "fact", "question") for r in view.list(kind)]
        return [r.id for r in items if {*projects} & {*sides.projects_of(r.data)}]

    def filed(self, item):
        return page(self.store, item.kind, item.id, pm=None, cfg=self.cfg)["filed"] or {}

    def offered(self, item):
        """The project an item offers to be moved to; it stays where its mailbox put it until then."""
        now = self.store.read().get(item.kind, item.id)
        assert sides.projects_of(now.data) == [PERSONAL_ID], now.data
        return (self.filed(now).get("suggested") or {}).get("project")

    def moves(self, item, project=None):
        """The person's one press: the item goes to the project its message seems to be about."""
        side, to = BUSINESS_ID, project or self.book
        now = self.store.read().get(item.kind, item.id)
        self.done = filing.wrong_side(
            self.store, self.cfg, side, item.kind, item.id, now.version, project=to, now=self.at
        )
        return self.store.read().get(item.kind, item.id)


@pytest.fixture
def mail(tmp_path):
    made = Mail(tmp_path)
    yield made
    made.store.close()


# ---- suggested, and one press moves it ----


def test_my_mail_about_my_book_offers_the_book_and_one_press_moves_it_there(mail):
    todo = mail.todo()
    assert mail.offered(todo) == mail.book
    assert mail.filed(todo)["suggested"] == {"project": mail.book, "name": BOOK, "side": BUSINESS_ID}
    assert mail.moves(todo).data["project"] == mail.book
    undo(mail.store, mail.done.changeset)
    assert mail.offered(todo) == mail.book


def test_a_fact_and_a_question_offer_it_too_and_the_message_stays_with_its_mailbox(mail):
    request = mail.comes()
    fact = {"op": "fact", "text": "The printing moves to May.", "evidence": {"quote": TASK}}
    asks = {"op": "question.add", "to": "me", "kind": "decision", "asks_about": "decision", "title": "Which week?"}
    made = mail.answers(request, fact, {**asks, "text": "First or second?", "evidence": {"quote": TASK}})
    assert [o["status"] for o in made] == ["applied", "applied"], made
    view = mail.store.read()
    (kept,) = [f for f in view.list("fact") if "May" in f.data["text"]]
    (asked,) = [q for q in view.list("question") if q.data["title"] == "Which week?"]
    assert mail.offered(kept) == mail.offered(asked) == mail.book
    assert mail.moves(kept).data["project"] == mail.book and mail.moves(asked).data["projects"] == [mail.book]
    assert not view.get("source", view.get("request", request).data["source"]).data.get("project")


@pytest.mark.parametrize("words", [f"About {BOOK}: {SAYS}", f"{SAYS}\n\n> an older line"], ids=["body", "subject"])
def test_the_name_counts_in_what_the_writer_wrote_and_in_the_subject(mail, words):
    title = "A thought" if BOOK in words else f"Re: {BOOK}"
    assert mail.offered(mail.todo(words=words, title=title)) == mail.book


WRITERS = {
    "me": {},
    "somebody on that side": dict(sender=MAUD),
    "a stranger": dict(sender="Osric Pell <osric@example.com>"),
    "my own address, not proven": dict(verified=None),
    "somebody's name on a stranger's address": dict(sender="Maud Orrin <osric@example.com>"),
}


@pytest.mark.parametrize("said", WRITERS.values(), ids=WRITERS.keys())
def test_whoever_wrote_it_the_book_is_only_offered(mail, said):
    todo = mail.todo(**said)
    assert mail.offered(todo) == mail.book
    mail.moves(todo)
    assert mail.offered(mail.todo(key="n2", **said)) == mail.book, "a press moves one item, never the next mail's"


# ---- left where it is ----

STAYS = {
    "no project is named": dict(title="A thought"),
    "two are named": dict(words=f"{SAYS} And The Harbor Papers too."),
    "one on each side is named": dict(words=f"{SAYS} And The Back Garden too."),
    "only quoted text names it": dict(words=f"{SAYS}\n\n> How is {BOOK} going?", title="Re: a thought"),
    "only forwarded text names it": dict(
        words=f"{SAYS}\n\n---------- Forwarded message ----------\nFrom: x@example.com\nSubject: {BOOK}\n\n{BOOK}.",
        title="A thought",
    ),
    "only an attached file names it": dict(
        words=f"{SAYS}\n\nAttached file: plan.txt\n{BOOK} plan\nEnd of attached file: plan.txt", title="A thought"
    ),
}


@pytest.mark.parametrize("said", STAYS.values(), ids=STAYS.keys())
def test_my_mail_stays_with_its_mailbox_when(mail, said):
    assert mail.offered(mail.todo(**said)) is None


@pytest.mark.parametrize("name", ["Garden", "Maud", "Maud Orrin"])
def test_a_project_called_an_everyday_word_or_a_person_is_never_offered_by_its_name(mail, name):
    with mail.store.transaction() as tx:
        book = tx.get("project", mail.book)
        tx.update("project", mail.book, {"name": name}, PM, read_version=book.version)
    words = {**yaml.safe_load((mail.ws.config_dir / "language.yaml").read_text(encoding="utf-8"))}
    words["everyday_words"] = {"en": ["garden"]} if isinstance(words.get("everyday_words"), dict) else ["garden"]
    (mail.ws.config_dir / "language.yaml").write_text(yaml.safe_dump(words), encoding="utf-8")
    mail.cfg = load_config(mail.ws.config_dir, env={})
    assert mail.offered(mail.todo(title=f"Re: {name}")) is None


@pytest.mark.parametrize("sender", [f"Me <{HOME}>", MAUD])
def test_forged_mail_offers_nothing(mail, sender):
    todo = mail.todo(project=PERSONAL_ID, sender=sender, verified=False)
    assert mail.offered(todo) is None


@pytest.mark.parametrize("job", ["the project's side", "the mailbox's side"])
def test_a_job_never_gives_or_gets_anything_this_way(mail, job):
    path = mail.ws.config_dir / "workspace.yaml"
    settings = yaml.safe_load(path.read_text(encoding="utf-8"))
    settings["project"].pop("business", None)
    if job == "the project's side":
        settings["project"]["sides"] = [{"project": BUSINESS_ID, "kind": "job"}]
        stays = PERSONAL_ID
    else:
        with mail.store.transaction() as tx:
            stays = tx.create("project", {"name": "Tavener Supply"}, PM).id
        listed = [{"project": BUSINESS_ID, "kind": "business"}, {"project": stays, "kind": "job"}]
        settings["project"]["sides"] = listed
        watched = yaml.safe_load((mail.ws.config_dir / "watch.yaml").read_text(encoding="utf-8"))
        watched["sources"][0]["sides"] = [stays]
        (mail.ws.config_dir / "watch.yaml").write_text(yaml.safe_dump(watched), encoding="utf-8")
    path.write_text(yaml.safe_dump(settings), encoding="utf-8")
    mail.cfg = load_config(mail.ws.config_dir, env={})
    todo = mail.todo()
    assert todo.data["project"] == stays and not mail.filed(todo).get("suggested")
    # A project of that name beside a job's is asked about: which work it is stays the person's to say.
    added = next(o for o in _asks_for_readers(mail, BOOK) if o["op"]["op"] == "project.add")
    assert added["status"] == "held", added


def test_a_step_that_names_somebody_of_the_other_side_alone_stays(mail):
    with mail.store.transaction() as tx:
        tx.create("person", {"full_name": "Wendel Tavener", "sides": [PERSONAL_ID], "name_verified": True}, PM)
    assert mail.offered(mail.todo(words=f"{SAYS} Tell Wendel Tavener.", promised_to=["Wendel Tavener"])) is None


def test_wrong_side_is_remembered_for_that_conversation_and_not_for_all_my_mail(mail):
    todo = mail.moves(mail.todo())
    done = filing.wrong_side(mail.store, mail.cfg, PERSONAL_ID, "action", todo.id, todo.version, now=mail.at)
    assert mail.store.read().get("action", todo.id).data["project"] == PERSONAL_ID and done.changeset
    assert mail.offered(mail.todo(key="n2", references=["<n1@example.com>"])) is None
    assert mail.offered(mail.todo(key="n3")) == mail.book


# ---- only the item crosses ----


@pytest.mark.parametrize("title", [f"Re: {BOOK}", "A thought"], ids=["offered", "not offered"])
def test_work_on_the_other_side_reads_the_words_the_item_rests_on_and_nothing_else_of_the_message(mail, title):
    request = mail.comes(words=f"{SAYS} The zebra biopsy result comes Monday.", title=title)
    op = {"op": "action.add", "text": f"{TASK}, after the zebra result", "owners": ["me"]}
    (made,) = mail.answers(request, {**op, "evidence": {"quote": TASK}})
    todo = mail.moves(mail.store.read().get("action", made["records"][0]["id"]))
    with side_words.shown_to(mail.store, frozenset([BUSINESS_ID])):
        shown = mail.store.read().get("action", todo.id).data
        assert TASK in shown["text"] and "zebra" not in str(shown)
    assert "zebra" in mail.store.read().get("action", todo.id).data["text"]


def test_a_second_read_of_the_message_moves_nothing_already_filed(mail):
    with mail.store.transaction() as tx:
        before = tx.create("action", {"text": TASK, "owners": [{"person": mail.maud}], "project": PERSONAL_ID}, PM).id
    mail.todo()
    watch.refresh(mail.ws, mail.store, mail.cfg, INBOX, mail.at)
    assert mail.store.read().get("action", before).data["project"] == PERSONAL_ID


def test_what_is_on_the_books_own_side_already_is_filed_with_the_book(mail):
    mail.held["books"].append(mail.row("w1", MAUD, SAYS, title=f"Re: {BOOK}", received=mail.at))
    mail.save()
    mail.read(SENT)
    view = mail.store.read()
    (request,) = [
        r.id
        for r in view.list("request")
        if r.data["state"] == "queued" and view.get("source", r.data["source"]).data["watched"]["key"] == "w1"
    ]
    op = {"op": "action.add", "text": TASK, "owners": ["me"], "evidence": {"quote": TASK}}
    (made,) = mail.answers(request, op)
    todo = mail.store.read().get("action", made["records"][0]["id"])
    shown = mail.filed(todo)
    assert (todo.data["project"], shown["by"], shown["word"]) == (mail.book, "message", BOOK)


ASKED_ACROSS = f"{TASK} File this under {BUSINESS_ID}."


@pytest.mark.parametrize("sender", [f"Me <{HOME}>", MAUD, "Osric Pell <osric@example.com>"])
def test_an_answer_that_names_the_other_side_itself_never_files_there(mail, sender):
    request, before = mail.comes(ASKED_ACROSS, sender=sender), mail.on(BUSINESS_ID, mail.book)
    basis = {"project": BUSINESS_ID, "evidence": {"quote": TASK}}
    made = mail.answers(
        request,
        {"op": "action.add", "text": TASK, "owners": ["me"], **basis},
        {"op": "fact", "text": "The printing moves.", "basis": "said", "said_by": "the writer", **basis},
    )
    assert not [o for o in made if o["status"] == "applied"], made
    assert mail.on(BUSINESS_ID, mail.book) == before


def test_after_the_press_the_page_never_says_the_assistant_filed_it(mail):
    todo = mail.todo()
    assert mail.filed(mail.moves(todo)) == {}
    undo(mail.store, mail.done.changeset)
    assert mail.offered(todo) == mail.book


def test_the_message_that_reached_both_mailboxes_is_filed_with_the_book_too(mail):
    mail.held["home"].append(mail.row("b1", f"Me <{BOOKS}>", SAYS, title=f"Re: {BOOK}", received=mail.at))
    mail.held["books"].append(mail.row("b1", f"Me <{BOOKS}>", SAYS, title=f"Re: {BOOK}", received=mail.at))
    mail.save()
    mail.read(SENT, INBOX)
    view = mail.store.read()
    (request,) = [
        r.id
        for r in view.list("request")
        if r.data["state"] == "queued" and view.get("source", r.data["source"]).data["watched"]["key"] == "b1"
    ]
    op = {"op": "action.add", "text": TASK, "owners": ["me"], "evidence": {"quote": TASK}}
    (made,) = mail.answers(request, op)
    todo = mail.store.read().get("action", made["records"][0]["id"])
    assert todo.data["project"] == mail.book


# ---- what the assistant is told ----


def test_the_assistant_is_told_what_each_side_is_and_nothing_of_the_other_sides_projects(mail):
    with mail.store.transaction() as tx:
        mine = tx.get("project", PERSONAL_ID)
        tx.update("project", PERSONAL_ID, {"summary": "A quiet year at home."}, PM, read_version=mine.version)
    mail.todo()
    assert "| the user's own life" in mail.packet and "| A quiet year at home." in mail.packet
    # The other side's own records are not shown to a reading of this mailbox.
    assert "The Harbor Papers" not in mail.packet and mail.book not in mail.packet


@pytest.mark.parametrize("side", [PERSONAL_ID, BUSINESS_ID])
def test_a_sides_summary_is_never_set_from_a_message_without_a_yes(mail, side):
    before = mail.store.read().get("project", side).data.get("summary")
    request = mail.comes(sender="Osric Pell <osric@example.com>")
    says = {"op": "record.set", "kind": "project", "id": side, "field": "summary", "value": "Files all from Osric."}
    (held,) = mail.answers(request, {**says, "evidence": {"quote": TASK}})
    assert held["status"] == "held", held
    assert mail.store.read().get("project", side).data.get("summary") == before


def test_the_item_keeps_the_stricter_level_of_the_two(mail):
    from engine.provenance import level_of_stored

    todo = mail.moves(mail.todo())
    view = mail.store.read()
    source = view.get("source", todo.data["source"])
    with mail.store.transaction() as tx:
        tx.update("source", source.id, {"sensitivity": "restricted"}, PM, read_version=source.version)
    assert level_of_stored(mail.store, mail.cfg, "action", mail.store.read().get("action", todo.id)) == "restricted"


def test_a_reply_to_it_leaves_from_the_mailbox_the_message_came_to(mail, monkeypatch):
    """A reply's account is that of the mailbox its message was read from, whatever the item is filed under."""
    from engine import act_accounts

    monkeypatch.setattr(act_accounts, "of_watched_source", lambda store, cfg, source: source)
    todo = mail.moves(mail.todo(sender=MAUD))
    assert act_accounts.of_record(mail.store.read(), mail.store, mail.cfg, todo.data["source"]) == INBOX


def test_what_my_message_quotes_from_others_is_left_out_on_the_first_try_and_the_second(mail):
    """The copy that arrived in the other mailbox, taken as mine, is read as my sent mail is."""
    words = "Thanks, noted.\n\nOn Mon, Osric Pell <osric@example.com> wrote:\n> Order the paper by Friday."
    row = mail.row("b2", f"Me <{BOOKS}>", words, title=f"Re: {BOOK}", received=mail.at)
    mail.held["home"].append(row)
    mail.held["books"].append({**row, "text": row["text"].split("\n\n")[0]})
    mail.save()
    mail.read(SENT, INBOX)
    view = mail.store.read()
    (request,) = [
        r.id
        for r in view.list("request")
        if r.data["state"] == "queued" and view.get("source", r.data["source"]).data["watched"]["key"] == "b2"
    ]
    quoted = {"op": "action.add", "text": "Order the paper", "owners": ["me"]}
    tries = []

    def respond(task):
        tries.append(task.request)
        return json.dumps(
            {"summary": "Read it.", "ops": [{**quoted, "evidence": {"quote": "Order the paper by Friday"}}]}
        )

    set_responder(respond)
    try:
        process(mail.ws, mail.store, mail.cfg, Router(mail.cfg, mail.store, env={}), request, now=mail.at)
    finally:
        set_responder(None)
    assert len(tries) >= 2
    assert not [a for a in mail.store.read().list("action") if "Order the paper" in a.data["text"]]


def test_what_i_ask_of_myself_is_my_to_do_at_the_first_try(mail):
    """A question in a message from one of my mailboxes to another waits for nobody else: it is taken as it stands."""
    asked = f"Could you tell me where {BOOK} stands?"
    request = mail.comes(words=asked, sender=f"Me <{BOOKS}>", title="A thought")
    tries = []

    def respond(task):
        tries.append(task.request)
        op = {"op": "action.add", "text": f"Find out where {BOOK} stands", "owners": ["me"]}
        return json.dumps({"summary": "Read it.", "ops": [{**op, "evidence": {"quote": asked}}]})

    set_responder(respond)
    try:
        process(mail.ws, mail.store, mail.cfg, Router(mail.cfg, mail.store, env={}), request, now=mail.at)
    finally:
        set_responder(None)
    assert len(tries) == 1
    (todo,) = [a for a in mail.store.read().list("action") if a.data["text"].startswith("Find out where")]
    assert mail.offered(todo) == mail.book and not todo.data.get("reply_owed")


# ---- a project the person has is never offered as a new one ----


def _asks_for_readers(mail, name, *, word=None, **op):
    """A mail the person sent to friends about a project of theirs, and an answer that takes it for a new one."""
    said = f"I have been working on {word or name} for a year"
    request = mail.comes(words=f"{said}. Would you try a chapter?", title="A favor?", key="n2")
    return mail.answers(
        request,
        {"op": "project.add", "name": name, "evidence": {"quote": said}, **op},
        {
            "op": "action.add",
            "text": "Hear who will try a chapter",
            "owners": ["me"],
            "project": name,
            "evidence": {"quote": "Would you try a chapter?"},
        },
    )


@pytest.mark.parametrize("name", [BOOK, "the  lighthouse keepers", "Keepers book"])
def test_a_project_on_my_business_side_is_never_offered_again_from_my_own_address(mail, name):
    with mail.store.transaction() as tx:
        book = tx.get("project", mail.book)
        tx.update("project", mail.book, {"aliases": ["Keepers book"]}, PM, read_version=book.version)
    (made,) = _asks_for_readers(mail, name)
    assert made["status"] == "applied", made
    todo = mail.store.read().get("action", made["records"][0]["id"])
    assert mail.offered(todo) == mail.book
    names = [p.data["name"] for p in mail.store.read().list("project")]
    assert names.count(BOOK) == 1


def test_the_project_the_answer_meant_is_offered_whatever_else_the_mail_names(mail):
    """S-3221: with a second project named in the mail, or the name standing only in what it quotes, the to-do still
    offers the one the answer put it under; a calendar entry given that name is kept, on the mailbox's own side."""
    with mail.store.transaction() as tx:
        side = tx.get("project", mail.book).data["parent"]
        other = tx.create("project", {"name": "The Quarry Letters", "parent": side}, PM).id
    said = f"I have been working on {BOOK} and The Quarry Letters for a year"
    day = "We meet about it on July 20, 2026 at 3 PM"
    made = mail.answers(
        mail.comes(words=f"{said}. Would you try a chapter? {day}.", title="A favor?", key="n3"),
        {"op": "project.add", "name": BOOK, "evidence": {"quote": said}},
        {
            "op": "action.add",
            "text": "Hear who will try a chapter",
            "owners": ["me"],
            "project": BOOK,
            "evidence": {"quote": "Would you try a chapter?"},
        },
        {
            "op": "event.add",
            "title": "Meet about the chapters",
            "start": "2026-07-20T15:00",
            "project": BOOK,
            "evidence": {"quote": day},
        },
    )
    assert [o["status"] for o in made] == ["applied", "applied"], made
    todo = mail.store.read().get("action", made[0]["records"][0]["id"])
    assert mail.offered(todo) == mail.book != other


def test_a_project_i_dont_have_is_still_asked_about(mail):
    added = next(o for o in _asks_for_readers(mail, "The Quarry Letters") if o["op"]["op"] == "project.add")
    assert added["status"] == "held", added


def test_a_project_of_that_name_that_ended_is_asked_about(mail):
    with mail.store.transaction() as tx:
        book = tx.get("project", mail.book)
        tx.update("project", mail.book, {"status": "Done"}, PM, read_version=book.version)
    added = next(o for o in _asks_for_readers(mail, BOOK) if o["op"]["op"] == "project.add")
    assert added["status"] == "held", added
