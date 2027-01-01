"""A message read late never undoes what a newer one said (S-3170): a to-do's day, its hold, its ending and a fact end
the same whichever message is read first, and nobody is asked about old news."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from engine import held_lapse
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import undo
from engine.dispatcher import process
from engine.facts import superseded_by
from engine.watch import refresh
from tests.test_deleted_booking_cancellation import two_sources
from tests.test_set_aside import NOW, mail

ORDERS = pytest.mark.parametrize("newest_first", [False, True], ids=["as sent", "newest first"])
WHO = "dana@printer.example.com"
#: Days ahead of the day the test runs, so none of them has passed whenever it does.
SOON, LATER, LAST = ((NOW + timedelta(days=n)).date().isoformat() for n in (9, 16, 20))


def said(day):
    """A day as a message writes it: "January 8"."""
    written = date.fromisoformat(day)
    return f"{written:%B} {written.day}"


def asks(quote, **op):
    return {**op, "evidence": {"quote": quote}}


class Mailbox:
    """A mailbox with one to-do on file from an early message, whose other messages are read when the test says so."""

    def __init__(self, tmp_path):
        self.ws, self.cfg, self.store = two_sources(tmp_path, [], [])
        self.now, self.held, self.packet = NOW + timedelta(days=1), [], ""

    def reads(self, key, hours, words, *ops, subject="Cover files", sender=WHO, sent="as is"):
        import yaml

        item = mail(key, sender, subject=subject, body=words, hours=hours)
        if sent != "as is":  # the day its own Date line gives, None when it gives none
            item["message"]["received"] = sent
        self.held.append(item)
        path = self.ws.config_dir / "watch.yaml"
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        config["sources"][0]["settings"]["items"] = self.held
        path.write_text(yaml.safe_dump(config), encoding="utf-8")
        self.cfg = self.ws.config(env={})
        self.now += timedelta(minutes=5)
        refresh(self.ws, self.store, self.cfg, "inbox", self.now)
        queued = [r for r in self.store.read().list("request") if r.data["state"] == "queued"]
        (request,) = [r.id for r in queued if r.data.get("source")]

        def respond(task):
            self.packet = task.request + "\n" + task.stable
            return json.dumps({"summary": "Read it.", "ops": list(ops)})

        set_responder(respond)
        try:
            change = process(self.ws, self.store, self.cfg, Router(self.cfg, self.store, env={}), request, now=self.now)
        finally:
            set_responder(None)
        return self.store.read().get("changeset", change).data["ops"]

    def both(self, newest_first, older, newer):
        """Read the two messages in one order; what became of the older one's steps."""
        if newest_first:
            self.reads(*newer)
            return self.reads(*older)
        done = self.reads(*older)
        self.reads(*newer)
        return done

    @property
    def me(self):
        return self.cfg.workspace.user.person

    def todo(self):
        ops = self.reads(
            "k0",
            90,
            "Please send the cover files.",
            asks("Please send the cover files.", op="action.add", text="Send the cover files", owners=[self.me]),
        )
        return ops[0]["records"][0]["id"]

    def get(self, record_id, kind="action"):
        return self.store.read().get(kind, record_id).data

    def waiting(self):
        changes = self.store.read().list("changeset")
        return [o["op"]["op"] for c in changes for o in c.data["ops"] if o["status"] == "held"]

    def nothing_asked(self):
        assert self.waiting() == []


@pytest.fixture
def box(tmp_path):
    made = Mailbox(tmp_path)
    yield made
    made.store.close()


def said_earlier(ops):
    (op,) = ops
    assert (op["status"], op["reason"], held_lapse.how_closed(op)) == ("undone", held_lapse.SAID_EARLIER, "earlier")


@ORDERS
@pytest.mark.parametrize("subject", ["Cover files", "Re: Cover files"], ids=["another message", "one conversation"])
def test_the_day_the_newest_message_gives_a_to_do_stands(box, newest_first, subject):
    todo = box.todo()
    old, new = f"Send the cover files by {said(SOON)}.", f"Send the cover files by {said(LAST)} instead."
    late = box.both(
        newest_first,
        ("k1", 50, old, asks(old, op="action.move", id=todo, due_words=f"by {said(SOON)}", due=SOON)),
        (
            "k2",
            10,
            new,
            asks(new, op="action.move", id=todo, due_words=f"by {said(LAST)}", due=LAST),
        ),
    )
    assert box.get(todo)["due"] == LAST
    box.nothing_asked()
    if newest_first:
        said_earlier(late)
        assert f"due {LAST}, set by a message of" in box.packet


@ORDERS
def test_a_hold_an_older_message_speaks_of_is_not_put_back(box, newest_first):
    todo = box.todo()
    old = "The cover files wait for the approval."
    new = "The approval for the cover files has arrived."
    late = box.both(
        newest_first,
        ("k1", 50, old, asks(old, op="action.hold", id=todo, waiting_for="the approval")),
        ("k2", 10, new, asks(new, op="action.unhold", id=todo)),
    )
    if newest_first:
        said_earlier(late)
        assert [n["text"] for n in box.get(todo)["news"]] == [new]  # kept, though nothing was on hold yet
    else:
        assert late[0]["status"] == "applied"
    assert not box.get(todo).get("on_hold")
    box.nothing_asked()


@ORDERS
def test_the_newest_number_is_the_fact_in_use_and_the_older_one_its_history(box, newest_first):
    old, new = "The print run is 300 copies.", "The print run is 500 copies, not 300."

    def fact(words, text, replaces=None):
        return asks(words, op="fact", text=text, **({"supersedes": replaces} if replaces else {}))

    first, second = ("k1", 50, old, "The print run is 300 copies"), ("k2", 10, new, "The print run is 500 copies")
    if newest_first:
        first, second = second, first
    made = box.reads(*first[:3], fact(*first[2:]))[0]["records"][0]["id"]
    then = box.reads(*second[:3], fact(*second[2:], replaces=made))[0]["records"][0]["id"]
    view = box.store.read()
    current = [f for f in (made, then) if superseded_by(view, f) is None]
    assert [view.get("fact", f).data["text"] for f in current] == ["The print run is 500 copies"]
    assert superseded_by(view, ({made, then} - set(current)).pop()) == current[0]
    box.nothing_asked()


@ORDERS
@pytest.mark.parametrize(
    "new, heard",
    [
        ("The cover files came damaged, please send them again.", "They came damaged: send them again."),
        ("The cover files look great, thank you.", "They look great."),
    ],
    ids=["says otherwise", "agrees"],
)
def test_an_ending_its_sender_wrote_about_again_later_is_asked_about_in_either_order(box, newest_first, new, heard):
    """The news may agree or not, which only the person can say: the to-do stays open and the question stays."""
    todo = box.todo()
    old = "We got the cover files, all done."
    late = box.both(
        newest_first,
        ("k1", 50, old, asks(old, op="action.close", id=todo)),
        ("k2", 10, new, asks(new, op="action.news", id=todo, text=heard)),
    )
    if newest_first:
        assert "wrote about it again" in late[0]["reason"]
    held_lapse.settle(box.store)
    assert box.get(todo)["status"] == "open"
    assert box.waiting() == ["action.close"]


@pytest.mark.parametrize("sender, asked", [(WHO, False), ("lee@post.example.org", True)], ids=["same", "another"])
def test_a_no_to_an_old_ending_holds_for_the_next_old_message_that_says_the_same(box, sender, asked):
    """S-3193: the person knew what was written later. Another sender's old message is its own question."""
    from engine.applier import decline_held

    todo = box.todo()
    for key, hours, who in (("n1", 10, WHO), ("n2", 9, "lee@post.example.org")):
        words = "The cover files came damaged, please send them again."
        box.reads(key, hours, words, asks(words, op="action.news", id=todo, text=f"Damaged ({key})."), sender=who)
    first = "We got the cover files, all done."
    (op,) = box.reads("k1", 50, first, asks(first, op="action.close", id=todo))
    assert op["status"] == "held"
    (change,) = [c for c in box.store.read().list("changeset") if c.data["status"] == "held"]
    decline_held(box.store, change.id, op["index"])
    again = "All the cover files have arrived, nothing more is needed."
    (op,) = box.reads("k3", 40, again, asks(again, op="action.close", id=todo), sender=sender, subject="Files")
    assert box.get(todo)["status"] == "open"
    assert (op["status"] == "held") is asked, op
    if not asked:
        assert op["reason"] == held_lapse.SAID_NO


def test_an_ending_older_than_the_to_dos_new_day_is_still_old_news(box):
    todo = box.todo()
    old, new = "We got the cover files, all done.", f"Send the new cover files by {said(LATER)}."
    box.reads("k2", 10, new, asks(new, op="action.move", id=todo, due_words=f"by {said(LATER)}", due=LATER))
    said_earlier(box.reads("k1", 50, old, asks(old, op="action.close", id=todo)))
    box.nothing_asked()


def test_a_day_the_person_set_by_hand_is_still_asked_about(box):
    from engine.add_todo import apply_as_person
    from engine.ops import RecordSetOp

    todo = box.todo()
    apply_as_person(
        box.store,
        box.cfg,
        [RecordSetOp(op="record.set", kind="action", id=todo, field="due", value=LATER)],
        "Set",
    )
    old = f"Send the cover files by {said(SOON)}."
    (op,) = box.reads("k1", 50, old, asks(old, op="action.move", id=todo, due_words=f"by {said(SOON)}", due=SOON))
    assert op["status"] == "held"
    assert box.get(todo)["due"] == LATER


def test_an_older_message_still_fills_a_day_nobody_gave(box):
    todo = box.todo()
    new, old = "The cover files matter to us.", f"Send the cover files by {said(SOON)}."
    box.reads("k2", 10, new, asks(new, op="action.news", id=todo, text="They matter to the printer."))
    (op,) = box.reads("k1", 50, old, asks(old, op="action.move", id=todo, due_words=f"by {said(SOON)}", due=SOON))
    assert op["status"] == "applied"
    assert box.get(todo)["due"] == SOON


def test_a_message_read_late_is_shown_the_newer_ones_of_its_conversation(box):
    box.reads("k2", 10, "It is approved, go ahead with the covers.", subject="Re: Cover approval")
    box.reads("k3", 9, "Another matter.", subject="Cover approval of June")
    box.reads("k1", 50, "The covers wait for the approval.", subject="Cover approval")
    shown = box.packet.split("Newer messages of the same conversation")[1]
    assert "It is approved, go ahead" in shown and "Another matter" not in shown.split("The covers wait")[0]


def test_two_notices_with_one_subject_are_no_conversation(box):
    box.reads("k2", 10, "Parcel two is on its way.", subject="Your order has shipped")
    box.reads("k1", 50, "Parcel one is on its way.", subject="Your order has shipped")
    assert "Newer messages of the same conversation" not in box.packet


def test_what_somebody_else_said_later_does_not_settle_an_ending(box):
    """Related, but not the same matter for certain: the person is asked, it is never dropped without a word."""
    todo = box.todo()
    new, old = "Ana likes the cover files.", "We got the cover files, all done."
    news = asks(new, op="action.news", id=todo, text="Ana likes them.")
    box.reads("k2", 10, new, news, subject="Lunch", sender="ana@studio.example.com")
    (op,) = box.reads("k1", 50, old, asks(old, op="action.close", id=todo))
    assert op["status"] == "held"
    held_lapse.settle(box.store)
    assert any(o["status"] == "held" for c in box.store.read().list("changeset") for o in c.data["ops"])


def test_an_older_message_that_asks_for_something_else_still_makes_its_to_do(box):
    box.todo()
    new, old = "Thanks for the cover files.", "Please send the back cover text too."
    box.reads("k2", 10, new)
    (op,) = box.reads("k1", 50, old, asks(old, op="action.add", text="Send the back cover text", owners=[box.me]))
    assert op["status"] == "applied"


def test_an_older_message_gives_the_day_a_to_do_was_made_without(box):
    new, old = "Please send the cover files.", f"Send the cover files by {said(SOON)}."
    (made,) = box.reads("k2", 10, new, asks(new, op="action.add", text="Send the cover files", owners=[box.me]))
    todo = made["records"][0]["id"]
    (op,) = box.reads("k1", 50, old, asks(old, op="action.move", id=todo, due_words=f"by {said(SOON)}", due=SOON))
    assert box.get(todo)["due"] == SOON, op["reason"]
    assert "taken off hold" not in box.packet


#: The Date line of a message that says nothing usable of when it was sent.
NO_DAY = pytest.mark.parametrize("sent", [None, "2041-05-01T08:00:00+00:00"], ids=["no day", "a day to come"])


def moved(day, words="Send the cover files by"):
    return asks(f"{words} {said(day)}.", op="action.move", due_words=f"by {said(day)}", due=day)


@NO_DAY
def test_a_message_without_a_usable_day_never_makes_a_dated_one_old_news(box, sent):
    """The undated one is read first; the dated one, sent before that reading, still gives the to-do its day."""
    todo = box.todo()
    (first,) = box.reads("k1", 0, f"Send the cover files by {said(SOON)}.", {**moved(SOON), "id": todo}, sent=sent)
    assert first["status"] == "applied"
    (op,) = box.reads("k2", 10, f"Send the cover files by {said(LAST)}.", {**moved(LAST), "id": todo})
    assert (op["status"], box.get(todo)["due"]) == ("applied", LAST), op["reason"]
    assert "set by a message of 2041" not in box.packet


@NO_DAY
def test_an_ending_is_asked_about_when_the_newer_of_two_messages_cannot_be_told(box, sent):
    todo = box.todo()
    (first,) = box.reads("k1", 0, f"Send the cover files by {said(SOON)}.", {**moved(SOON), "id": todo}, sent=sent)
    assert first["status"] == "applied"
    old = "We got the cover files, all done."
    (op,) = box.reads("k2", 10, old, asks(old, op="action.close", id=todo))
    assert (op["status"], box.get(todo)["status"]) == ("held", "open"), op["reason"]


def test_a_fact_from_a_message_without_a_day_is_replaced_by_a_dated_one(box):
    first, then = "The studio number is 555-0144.", "The studio number is 555-0177."
    (made,) = box.reads("k1", 0, first, asks(first, op="fact", text=first), sent=None)
    fact = made["records"][0]["id"]
    (new,) = box.reads("k2", 10, then, asks(then, op="fact", text=then, supersedes=fact))
    assert superseded_by(box.store.read(), fact) == new["records"][0]["id"]


@pytest.mark.parametrize(
    "sender, subject, stays_off",
    [
        ("ana@studio.example.com", "Lunch", False),
        (WHO, "Another matter", True),
        ("desk@printer.example.com", "Re: Cover files", True),
    ],
    ids=["somebody else", "the same sender", "their conversation"],
)
def test_only_newer_news_of_the_one_who_spoke_of_the_wait_keeps_a_to_do_off_hold(box, sender, subject, stays_off):
    todo = box.todo()
    new, old = "Ana likes the cover files.", "The cover files wait for the approval."
    box.reads(
        "k2", 10, new, asks(new, op="action.news", id=todo, text="Ana likes them."), subject=subject, sender=sender
    )
    late = box.reads("k1", 50, old, asks(old, op="action.hold", id=todo, waiting_for="the approval"))
    if stays_off:
        said_earlier(late)
        assert not box.get(todo).get("on_hold")
    else:
        assert late[0]["status"] == "applied" and box.get(todo)["on_hold"]["waiting_for"] == "the approval"


def forget_where_from(box, todo, keep_change):
    """The history of a to-do as an earlier version wrote it: what a change was read from isn't named."""
    change = "" if keep_change else ", changeset = NULL"
    with box.store.transaction() as tx:
        tx.sql(
            f"UPDATE ledger SET request = NULL, evidence = NULL{change} WHERE record_id = ? AND version > 1", (todo,)
        )


@pytest.mark.parametrize("keep_change", [True, False], ids=["its change is known", "nothing is known"])
def test_a_day_given_before_the_source_was_recorded_is_kept(box, keep_change):
    todo = box.todo()
    box.reads("k2", 10, f"Send the cover files by {said(LAST)}.", {**moved(LAST), "id": todo})
    forget_where_from(box, todo, keep_change)
    late = box.reads("k1", 50, f"Send the cover files by {said(SOON)}.", {**moved(SOON), "id": todo})
    said_earlier(late)
    assert box.get(todo)["due"] == LAST
    old = "We got the cover files, all done."
    (op,) = box.reads("k3", 49, old, asks(old, op="action.close", id=todo))
    assert box.get(todo)["status"] == "open" and op["status"] in ("held", "undone")


def test_a_day_the_person_took_back_is_no_newer_word_and_an_older_message_is_still_asked_about(box):
    """S-3265"""
    todo = box.todo()
    new, old = f"Send the cover files by {said(LATER)}.", f"Send the cover files by {said(SOON)}."
    box.reads("k2", 10, new, asks(new, op="action.move", id=todo, due_words=f"by {said(LATER)}", due=LATER))
    change = next(
        c.id for c in box.store.read().list("changeset") if any(o["op"]["op"] == "action.move" for o in c.data["ops"])
    )
    undo(box.store, change)
    assert box.get(todo).get("due") is None
    (op,) = box.reads("k1", 50, old, asks(old, op="action.move", id=todo, due_words=f"by {said(SOON)}", due=SOON))
    assert op["status"] == "held", op["reason"]
    done = "We got the cover files, all done."
    (op,) = box.reads("k3", 40, done, asks(done, op="action.close", id=todo))
    assert op["status"] in ("held", "applied"), op["reason"]


def test_an_undated_message_among_facts_never_brings_the_oldest_number_back(box):
    """S-3265"""
    words = {n: f"The studio number is 555-0{n}." for n in (177, 155, 144)}

    def says(n, replaces=None):
        return asks(words[n], op="fact", text=words[n], **({"supersedes": replaces} if replaces else {}))

    (first,) = box.reads("k1", 10, words[177], says(177))
    newest = first["records"][0]["id"]
    (then,) = box.reads("k2", 0, words[155], says(155, newest), sent=None)
    undated = then["records"][0]["id"]
    (late,) = box.reads("k3", 50, words[144], says(144, undated))
    oldest = late["records"][0]["id"]
    view = box.store.read()
    assert superseded_by(view, undated) is None and superseded_by(view, oldest) == newest
