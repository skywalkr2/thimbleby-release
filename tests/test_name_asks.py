"""One answer about a name settles what it is about, no more and no less (S-2270, design 6.7 and 7.7): a first name in
one message says nothing about another, a full name or one conversation is asked once, a business is known everywhere,
and each answer is one step with one Undo. The people and messages are made up; the sides are those of
`tests/test_sides.py`."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from api.app import create_app
from engine import learn, name_asks
from engine.applier import release
from engine.names import People
from engine.release_hours import causes, keep_hours
from engine.storage import StoreError, WriteContext
from engine.today_queue import Line, queue
from engine.workspace import init_workspace
from tests import test_sides as shared
from tests.conftest import DEMO_B, fixture_records
from tests.test_knowledge_records import apply, source
from tests.test_sides import BUSINESS_ID, NOW, PERSONAL_ID

base, env = shared.base, shared.env

LINK = fixture_records(DEMO_B, "project")[0]["links"][0]  # a question needs a page its reader can open
ME = WriteContext(actor="pm", trust="trusted", op="test.people")
WATCH = WriteContext(actor="watcher", trust="untrusted", op="test.mail")


@pytest.fixture
def desk(env):
    return Desk(*env)


class Desk:
    def __init__(self, ws, cfg, store):
        self.ws, self.cfg, self.store = ws, cfg, store
        self.mails = 0

    def person(self, name: str, on: list[str] | None = None) -> str:
        with self.store.transaction() as tx:
            return tx.create("person", {"full_name": name, "sides": on or []}, ME).id

    def mail(
        self, text: str, name: str, side: str | None, after: list[str] | None = None, op="action.add", of=None
    ) -> str:
        """A mail that says `text` of someone called `name`, on a side, answering the mails `after`: its change."""
        self.mails += 1
        key = f"m{self.mails}"
        with self.store.transaction() as tx:
            seen = {"source": "mail", "key": key, "title": text, "seen_at": NOW.isoformat(), "content_hash": "0" * 64}
            message = {"message_id": f"<{key}@x>", "references": after or [], "sender": "a@example.com"}
            tx.create("snapshot", {**seen, "message": message}, WATCH)
        made_from = source(self.store, title=text, watched={"source": "mail", "key": key, "change": "new"})
        step = {
            "action.add": {"op": "action.add", "text": text, "owners": [name], "project": side},
            "question.add": {
                "op": "question.add",
                "title": text,
                "to": name,
                "project": side,
                "links": [LINK],
                "matters_for": "ACT-1",
            },
        }[op]
        quoted = {"evidence": {"quote": text}} if op == "action.add" else {}
        step = {k: v for k, v in step.items() if v} | quoted
        change, _ = apply(
            self.store,
            self.cfg,
            [step],
            origin="input",
            trust="untrusted",
            source_id=made_from,
            raw=text,
            about={"project": of} if of else {},
        )
        return change

    def step(self, change: str) -> dict:
        return self.store.read().get("changeset", change).data["ops"][0]

    def owners(self, change: str) -> list[str]:
        made = next(r["id"] for r in self.step(change)["records"] if r["kind"] == "action")
        return [o["person"] for o in self.store.read().get("action", made).data["owners"]]

    def lines(self, side: str | None = None) -> list:
        return [x for x in queue(self.ws, self.store, self.cfg, NOW, side=side) if x.kind == "who_is"]

    def asked(self) -> list[str]:
        """The changes whose question about a name is open."""
        return [a.changeset for a in name_asks.waiting(self.store.read(), self.cfg)]

    def answer(self, change: str, **said) -> str:
        question = self.step(change)["question"]
        release(self.store, self.cfg, change, 0, now=NOW, ws=self.ws, **said)
        return question

    def people(self) -> People:
        return People(self.store, self.cfg)

    def signals(self) -> list:
        return [s for s in self.store.read().list("signal") if s.data["kind"] == "routed"]

    def learning(self) -> list[str]:
        """The work waiting to learn from a correction."""
        found = [r for r in self.store.read().list("request") if learn.is_learning(r.data["task"])]
        return [r.id for r in found if r.data["state"] != "done"]

    def everything(self) -> dict:
        """What the person has, without what is only history (corrections, and the work queued to learn from them)."""
        view = self.store.read()
        kinds = ("person", "organization", "action", "question", "changeset")
        return {(kind, r.id): r.data for kind in kinds for r in view.list(kind)}


def test_a_first_name_answered_in_one_message_says_nothing_about_another_sides(desk):
    pell, _ = desk.person("Osric Pell"), desk.person("Osric Vantam")
    work = desk.mail("Order the lanterns for the shop", "Osric", BUSINESS_ID)
    family = desk.mail("Collect the children at five", "Osric", PERSONAL_ID)
    assert [(x.changeset, x.count) for x in desk.lines()] == [(work, 1), (family, 1)], "asked for each message"
    desk.answer(work, person=pell)
    assert desk.owners(work) == [pell] and desk.owners(family) == []
    assert desk.asked() == [family] and [x.changeset for x in desk.lines()] == [family]


@pytest.mark.parametrize("second", [BUSINESS_ID, PERSONAL_ID], ids=["one side", "two sides"])
def test_a_first_name_in_one_conversation_is_one_question_only_on_one_side(desk, second):
    pell, _ = desk.person("Osric Pell"), desk.person("Osric Vantam")
    first = desk.mail("Order the lanterns", "Osric", BUSINESS_ID)
    reply = desk.mail("Hang the lanterns", "Osric", second, after=["<m1@x>"])
    together = second == BUSINESS_ID
    assert [x.count for x in desk.lines()] == ([2] if together else [1, 1])
    desk.answer(first, person=pell)
    assert desk.owners(reply) == ([pell] if together else [])


def test_a_full_name_is_asked_once_and_the_line_names_each_message(desk):
    first = desk.mail("Order the lanterns", "Wren Harrow", BUSINESS_ID)
    second = desk.mail("Collect the children", "Wren  harrow", PERSONAL_ID)
    (line,) = desk.lines()
    assert (line.changeset, line.count, [p.changeset for p in line.parts]) == (first, 2, [second])
    who = desk.person("Maud Orrin")
    desk.answer(second, person=who)
    assert desk.owners(first) == desk.owners(second) == [who] and desk.asked() == []


#: Names that may stand for someone else in another side's mail: a title or a family word, a last name alone, two first
#: names, initials, a description, somebody's somebody, an office.
NOT_IN_FULL = [
    "Mr Harrow", "Mrs. Pell", "Aunt May", "Coach Dan", "Dr Vantam", "MR. HARROW", "mr harrow", "Ｍｒ Harrow",
    "Mr Wren Harrow", "Prof. Dr. Harrow", "Mr de Vantam", "Van Harrow", "de la Harrow", "Harrow Jr.", "Harrow MD",
    "Mary Ann", "Little Osric", "J.P. Harrow", "JP Harrow", "jp harrow", "JPR HARROW", "The Teacher",
    "My Aunt", "Head Coach", "School Office",
    "Osric from work", "Osric and Maud", "Osric's mum", "Osric’s friend", "Osric P.", "Harrow, Wren",
    "Mr. and Mrs. Harrow", "Customer Service", "Accounts Payable", "The Harrow Family", "Nanny Maud", "Sra. Harrow",
]  # fmt: skip
IN_FULL = ["Wren Harrow", "WREN HARROW", "Wren-Ann O’Harrow", "Wren van Harrow", "Mary Ann Harrow", "Wren Harrow Jr"]


@pytest.mark.parametrize("name", NOT_IN_FULL)
def test_a_name_that_may_be_someone_elses_on_another_side_is_asked_there_on_its_own(desk, name):
    """The Mr Harrow of a client's mail is not the family's: two questions, and the answer to one gives nobody the
    other's to-do (S-2584)."""
    who = desk.person("Maud Orrin")
    work = desk.mail("Send the invoice", name, BUSINESS_ID)
    family = desk.mail("Fill in the form", name, PERSONAL_ID)
    before = desk.step(family)
    assert [(x.changeset, x.count) for x in desk.lines()] == [(work, 1), (family, 1)]
    question = desk.answer(work, person=who)
    assert desk.owners(work) == [who] and desk.owners(family) == []
    assert desk.asked() == [family] and desk.step(family) == before
    name_asks.take_back(desk.store, question)
    assert desk.asked() == [work, family]


@pytest.mark.parametrize("name", IN_FULL)
def test_a_first_and_a_last_name_nobody_else_has_are_asked_about_once(desk, name):
    who = desk.person("Maud Orrin")
    work, family = desk.mail("Send the invoice", name, BUSINESS_ID), desk.mail("Fill in the form", name, PERSONAL_ID)
    assert [x.count for x in desk.lines()] == [2]
    desk.answer(work, person=who)
    assert desk.owners(family) == [who] and desk.asked() == []


@pytest.mark.parametrize("name", ["Mr Harrow", "Aunt May", "de la Harrow"])
@pytest.mark.parametrize("on", [[BUSINESS_ID], []], ids=["on a side", "on no side"])
def test_an_answer_about_a_short_name_never_gives_a_later_mail_of_another_side_to_them(desk, name, on):
    """The client's Mr Harrow is answered today; the school writes about its own tomorrow (S-2603)."""
    client = desk.person("Maud Orrin", on)
    work = desk.mail("Send the invoice", name, BUSINESS_ID)
    desk.answer(work, person=client)
    family = desk.mail("Fill in the form", name, PERSONAL_ID, of=PERSONAL_ID)
    assert desk.owners(family) == [] and desk.asked() == [family]
    unplaced = desk.mail("Bring the map", name, None)
    assert desk.owners(unplaced) == []


def test_a_short_name_answered_on_each_side_is_known_there_from_then_on(desk):
    client, teacher = desk.person("Maud Orrin", [BUSINESS_ID]), desk.person("Osric Pell", [PERSONAL_ID])
    for side, who in ((BUSINESS_ID, client), (PERSONAL_ID, teacher)):
        desk.answer(desk.mail("Send the papers", "Mr Harrow", side, of=side), person=who)
    assert desk.owners(desk.mail("Send the invoice", "Mr Harrow", BUSINESS_ID, of=BUSINESS_ID)) == [client]
    assert desk.owners(desk.mail("Fill in the form", "mr harrow", PERSONAL_ID, of=PERSONAL_ID)) == [teacher]
    assert desk.asked() == []


def test_a_titled_name_in_one_conversation_on_one_side_is_one_question(desk):
    who = desk.person("Maud Orrin")
    desk.mail("Send the invoice", "Mr Harrow", BUSINESS_ID)
    again = desk.mail("Send it to the new address", "Mr. Harrow", BUSINESS_ID, after=["<m1@x>"])
    reply = desk.mail("Send the copy too", "Mr Harrow", BUSINESS_ID, after=["<m1@x>"])
    first, other = desk.lines()
    assert (first.count, other.changeset) == (2, again), "one written another way is asked on its own"
    desk.answer(reply, person=who)
    assert desk.asked() == [again]


def test_its_a_business_said_of_a_titled_name_settles_its_own_message_only(desk):
    work = desk.mail("Send the invoice", "Mr Harrow", BUSINESS_ID)
    family = desk.mail("Fill in the form", "Mr Harrow", PERSONAL_ID)
    desk.answer(work, business=True)
    assert desk.asked() == [family] and desk.owners(family) == []


def test_the_words_that_make_a_name_less_than_whole_are_the_workspaces_to_set(desk):
    desk.cfg.language.name_title_words = ["Skipper"]
    names = name_asks.NameWords(desk.cfg)
    assert not names.in_full("Skipper Harrow") and names.in_full("Mrs Harrow")


def test_a_full_name_two_people_on_file_have_is_asked_for_each_message(desk):
    one, _ = desk.person("Osric Pell"), desk.person("Osric Pell")
    work = desk.mail("Order the lanterns", "Osric Pell", BUSINESS_ID)
    family = desk.mail("Collect the children", "Osric Pell", PERSONAL_ID)
    assert len(desk.lines()) == 2
    desk.answer(work, person=one)
    assert desk.owners(family) == [] and desk.asked() == [family]


def test_its_a_business_settles_every_message_that_names_it(desk):
    changes = [desk.mail(f"Pay Harrowgate for part {n}", "Harrowgate", BUSINESS_ID) for n in range(3)]
    question = desk.step(changes[0])["question"]
    view = desk.store.read()
    told = name_asks.settled_with(view, desk.cfg, desk.people(), question, business=True)
    assert [a.changeset for a in told] == changes[1:]
    assert name_asks.titles(view, told) == ["Pay Harrowgate for part 1", "Pay Harrowgate for part 2"]
    desk.answer(changes[0], business=True)
    assert desk.asked() == [] and desk.lines() == []
    assert [o.data["name"] for o in desk.store.read().list("organization")].count("Harrowgate") == 1


def test_a_business_answer_leaves_a_name_someone_on_file_may_have(desk):
    desk.person("Osric Pell"), desk.person("Osric Vantam")
    work = desk.mail("Pay Osric for the lanterns", "Osric", BUSINESS_ID)
    family = desk.mail("Collect the children", "Osric", PERSONAL_ID)
    desk.answer(work, business=True)
    assert desk.asked() == [family]


def test_a_message_that_cant_take_the_answer_keeps_its_question_whole(desk):
    bill = desk.mail("Pay Harrowgate", "Harrowgate", BUSINESS_ID)
    ask = desk.mail("Ask when the lamps come", "Harrowgate", BUSINESS_ID, op="question.add")
    before = desk.step(ask)
    desk.answer(bill, business=True)
    assert desk.asked() == [ask] and desk.step(ask) == before


def test_leaving_a_name_as_it_is_keeps_the_words_adds_nobody_and_never_asks_it_again(desk):
    note = desk.mail("Bring Wren Harrow the lamps", "Wren Harrow", BUSINESS_ID)
    ask = desk.mail("When do the lamps come?", "Wren Harrow", BUSINESS_ID, op="question.add")
    before = {kind: len(desk.store.read().list(kind)) for kind in ("person", "organization")}
    desk.answer(note, left=True)
    made = next(r["id"] for r in desk.step(note)["records"] if r["kind"] == "action")
    todo = desk.store.read().get("action", made).data
    assert todo["text"] == "Bring Wren Harrow the lamps" and todo["owners"] == []
    assert desk.step(ask)["status"] == "undone", "a question has nobody to go to, so it is set aside"
    assert {kind: len(desk.store.read().list(kind)) for kind in before} == before
    assert desk.asked() == [] and desk.lines() == []
    assert desk.learning() == [], "leaving a name says nothing about who it is"
    # Another message that names them is another item: it is asked about.
    later = desk.mail("Bring Wren Harrow the chairs", "Wren Harrow", BUSINESS_ID)
    assert desk.asked() == [later]


@pytest.mark.parametrize("said", ["person", "business", "left"])
def test_one_undo_takes_back_everything_an_answer_did(desk, said):
    who = desk.person("Maud Orrin")
    changes = [desk.mail(f"Bring the lamps {n}", "Wren Harrow", s) for n, s in enumerate((BUSINESS_ID, PERSONAL_ID))]
    if said != "business":  # a step that waits until the name is known, beside to-dos made with it open
        changes.append(desk.mail("When do the lamps come?", "Wren Harrow", BUSINESS_ID, op="question.add"))
    before = desk.everything()
    question = desk.answer(changes[0], **({"person": who} if said == "person" else {said: True}))
    assert desk.asked() == [] and desk.everything() != before
    (signal,) = desk.signals()
    assert signal.data["changeset"] == changes[0] and question in signal.data["refs"]
    name_asks.take_back(desk.store, question)
    assert desk.everything() == before and desk.asked() == changes
    assert desk.learning() == [], "an answer taken back teaches nothing"
    with pytest.raises(StoreError):
        name_asks.take_back(desk.store, question)
    # It can be answered again, the other way.
    desk.answer(changes[1], person=who)
    assert desk.owners(changes[0]) == [who] and desk.asked() == []


def test_an_undo_that_would_overwrite_a_later_change_takes_nothing_back(desk):
    who, other = desk.person("Maud Orrin"), desk.person("Ansel Birch")
    first, second = (desk.mail(f"Bring the lamps {n}", "Wren Harrow", BUSINESS_ID) for n in range(2))
    question = desk.answer(first, person=who)
    made = next(r["id"] for r in desk.step(second)["records"] if r["kind"] == "action")
    with desk.store.transaction() as tx:
        tx.update("action", made, {"owners": [{"person": other}]}, ME, read_version=tx.get("action", made).version)
    with pytest.raises(StoreError):
        name_asks.take_back(desk.store, question)
    assert desk.owners(first) == [who] and desk.owners(second) == [other] and desk.asked() == []


# ---- a question two sides share (S-2585) -----------------------------------------------------------------------------


@pytest.fixture
def screen(tmp_path):
    """The app as a person with a business has it, and a desk on its records: what the screens read and send."""
    ws = init_workspace(tmp_path / "ws", git=False, you="Pat Example")
    flags = {"server.base_path": "/", "storage.backups.automatic": False, "steward.hold_outside_hours": False}
    cfg = ws.config(env={}, flags=flags)
    app = create_app(ws, cfg, shared.TOKEN, ui_dist=tmp_path / "no-ui")
    with shared.TestClient(app, headers={"Authorization": f"Bearer {shared.TOKEN}"}) as client:
        made = client.post("/api/setup/business", json={"name": "Example Lanterns", "kind": "business"}).json()
        desk = Desk(ws, cfg, app.state.store)
        desk.client, desk.work, desk.home = client, made["project"], cfg.workspace.project.personal
        yield desk


def shown(screen, side: str | None = None) -> list[dict]:
    answer = screen.client.get("/api/today/queue", params={"side": side} if side else {})
    assert answer.status_code == 200, answer.text
    return [x for x in answer.json() if x["kind"] == "who_is"]


def test_two_sides_mr_harrow_is_two_questions_on_the_screen_and_one_answer_is_one_to_do(screen):
    who = screen.person("Maud Orrin")
    work = screen.mail("Send Mr Harrow the invoice", "Mr Harrow", screen.work)
    family = screen.mail("Mr Harrow wants the form", "Mr Harrow", screen.home)
    lines = {x["changeset"]: x for x in shown(screen)}
    assert {c: (x["side"], x["sides"], x["count"], x["parts"]) for c, x in lines.items()} == {
        work: (screen.work, [], 1, []),
        family: (screen.home, [], 1, []),
    }
    answered = screen.client.post(f"/api/questions/{lines[work]['question']}/answer", json={"person": who})
    assert answered.status_code == 200, answered.text
    assert screen.owners(work) == [who] and screen.owners(family) == []
    assert [x["changeset"] for x in shown(screen)] == [family]


@pytest.mark.parametrize("first", ["work", "home"])
def test_a_question_for_two_sides_is_on_both_whichever_asked_first(screen, first):
    order = [screen.work, screen.home] if first == "work" else [screen.home, screen.work]
    changes = [screen.mail(f"Bring the lamps {n}", "Wren Harrow", side) for n, side in enumerate(order)]
    for picked in (None, screen.work, screen.home):
        (line,) = shown(screen, picked)
        assert (line["changeset"], line["count"]) == (changes[0], 2)
        assert line["side"] is None and set(line["sides"]) == {screen.work, screen.home}
        assert line["project"] is line["project_name"] is line["side_name"] is None, "it is named by neither alone"
        assert [p["side"] for p in line["parts"]] == [order[1]]


def test_a_question_for_two_messages_of_one_side_stays_that_sides(screen):
    for n in range(2):
        screen.mail(f"Bring the lamps {n}", "Wren Harrow", screen.work)
    (line,) = shown(screen)
    assert (line["side"], line["sides"], line["count"]) == (screen.work, [], 2) and line["side_name"]


@pytest.mark.parametrize("first", ["work", "none"])
def test_a_question_that_also_holds_a_message_on_no_side_shows_everywhere(screen, first):
    for n, side in enumerate([screen.work, None] if first == "work" else [None, screen.work]):
        screen.mail(f"Bring the lamps {n}", "Wren Harrow", side)
    (line,) = shown(screen)
    assert (line["side"], line["sides"], line["count"]) == (None, [], 2)


@pytest.mark.parametrize("work_first", [True, False])
def test_a_shared_question_waits_only_while_every_message_in_it_would(desk, work_first):
    """A message of the person's own life on a Saturday morning is asked about that morning, though the same name came
    in a mail of the business the evening before; a second one of the business waits for Monday with it."""
    friday, saturday = "2026-10-16T22:00:00+00:00", "2026-10-17T15:00:00+00:00"
    now = datetime(2026, 10, 17, 16, 0, tzinfo=UTC)
    view, sources = desk.store.read(), {}

    def asked(*messages) -> tuple[list, list, list]:
        lines = [
            Line(key=f"q{n}", group="decide", kind="who_is", side=s, since=at) for n, (s, at) in enumerate(messages)
        ]
        head, *head.parts = lines
        held, on = [], []
        caused = causes([head], view, {}, {}, sources, mine=set)
        out = keep_hours([head], caused, desk.cfg, now, Line, held, view, on)
        return [x.key for x in out if x.kind == "who_is"], held, on

    both = [(BUSINESS_ID, friday), (PERSONAL_ID, saturday)]
    showing, held, _ = asked(*(both if work_first else both[::-1]))
    assert showing == ["q0"] and held == []
    showing, held, on = asked((BUSINESS_ID, friday), (BUSINESS_ID, saturday))
    assert showing == [] and len(held) == 1 and on == [BUSINESS_ID]
