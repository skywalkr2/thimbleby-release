"""Whose a short name is, message after message (design 6.7; S-2606, S-2607): "Mr Harrow" is somebody else on every
side, so an answer about one holds on its message's side and is asked about once, whoever the person picked and however
they are known; a name that is somebody's saved name is theirs; and in a mailbox that serves two sides each to-do's
names are read on the side it is filed on. Mail arrives as raw bytes through the watched mailbox and the worker reads
it. People are made up here; the sides come from the fixture workspace."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import name_asks, people_forget, person_same, side_holders
from engine.ai.adapters.stub import set_responder
from engine.names import People
from tests import raw_mail
from tests import test_sides as shared
from tests.conftest import without_first_go
from tests.test_sides import _PM, BUSINESS_ID, PERSONAL_ID

base = shared.base

NOW = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)
SHORT = "Mr Harrow"
WORK, HOME = BUSINESS_ID, PERSONAL_ID


class App:
    """The app on a workspace with two sides, its mailbox, and an assistant that answers with the to-dos given."""

    def __init__(self, ws, cfg, application, monkeypatch):
        self.ws, self.cfg, self.monkeypatch = ws, cfg, monkeypatch
        self.store = application.state.store
        self.client = TestClient(application, headers={"Authorization": f"Bearer {shared.TOKEN}"})
        self.run = application.state.worker.run_pending
        self.sent, self.steps = 0, []
        set_responder(lambda task: json.dumps({"summary": "Read.", "ops": self.steps}))

    def person(self, name: str, sides=(), **more) -> str:
        with self.store.transaction() as tx:
            return tx.create("person", {"full_name": name, "sides": list(sides), "name_verified": True, **more}, _PM).id

    def held(self, person: str) -> dict:
        return self.store.read().get("person", person).data

    def _reads(self, asks) -> str:
        """The to-dos the assistant will find in the next message, each `(text, name)` or `(text, name, project)`;
        returns the message's words."""
        self.steps = [
            {"op": "action.add", "text": text, "owners": [who], "evidence": {"quote": text}}
            | ({"project": project[0]} if project else {})
            for text, who, *project in asks
        ]
        return "\n".join(f"{who}: {text}" for text, who, *_ in asks)

    def mail(
        self, *asks, serves=(WORK, HOME), sender="Desk <desk@example.com>", to="me@example.com", cc=None
    ) -> SimpleNamespace:
        """One message in the watched mailbox, which serves these sides, read by the worker."""
        body = self._reads(asks)
        self.sent += 1
        raw_mail.add_sources(self.cfg)
        next(s for s in self.cfg.watch.sources if s.id == raw_mail.INBOX).sides = list(serves)
        letter = raw_mail.raw(
            sender=sender, to=to, cc=cc, subject=f"Papers {self.sent}", at=NOW, body=body, key=f"m{self.sent}"
        )
        (source,) = raw_mail.arrive(self.ws, self.cfg, self.store, self.monkeypatch, letter, now=NOW)
        return self._done(lambda r: r.data.get("source") == source)

    def paste(self, *asks, project=None) -> SimpleNamespace:
        """The same words pasted into Hand in."""
        given = self.client.post("/api/handin", json={"pasted": self._reads(asks), "project": project})
        assert given.status_code == 200, given.text
        return self._done(lambda r: r.id == given.json()["request"])

    def _done(self, mine) -> SimpleNamespace:
        self.run()
        view = self.store.read()
        (request,) = [r for r in view.list("request") if mine(r)]
        (change,) = [c for c in view.list("changeset") if c.data["request"] == request.id]
        return SimpleNamespace(id=change.id)

    def step(self, change, n: int = 0) -> dict:
        return self.store.read().get("changeset", change.id).data["ops"][n]

    def made(self, change, n: int = 0) -> dict:
        ids = [r["id"] for r in self.step(change, n).get("records") or [] if r["kind"] == "action"]
        assert ids, self.step(change, n)
        return self.store.read().get("action", ids[0]).data

    def owner(self, change, n: int = 0) -> str | None:
        """Who does the to-do: None when the person is asked."""
        owners = [o["person"] for o in self.made(change, n)["owners"]]
        asked = [
            q
            for q in self.store.read().list("question")
            if q.data["status"] == "open"
            and (q.data.get("resolves") or {}).get("changeset") == change.id
            and q.data["resolves"].get("op") == n
        ]
        assert bool(owners) != bool(asked), (owners, asked, self.step(change, n))
        return owners[0] if owners else None

    def answer(self, change, person: str, n: int = 0) -> str:
        question = self.step(change, n)["question"]
        said = self.client.post(f"/api/questions/{question}/answer", json={"person": person})
        assert said.status_code == 200, said.text
        return question


@pytest.fixture
def app(base, tmp_path, monkeypatch):  # noqa: F811
    root = tmp_path / "ws"
    shared.shutil.copytree(base, root)
    ws = shared.Workspace(root)
    without_first_go(ws.config_dir)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    made = App(ws, cfg, create_app(ws, cfg, shared.TOKEN, start_worker=False), monkeypatch)
    yield made
    set_responder(None)


# ---- an answer holds on its message's side, whoever was picked (S-2606) ----------------------------------------------


def test_a_short_name_answered_as_someone_on_no_side_is_asked_about_once_a_side(app):
    client = app.person("Maud Orrin")
    first = app.mail(("Send the invoice", SHORT), serves=[WORK])
    assert app.owner(first) is None
    question = app.answer(first, client)
    assert app.owner(first) == client
    assert app.held(client)["alias_sides"] == [{"name": SHORT, "side": WORK}]
    assert not app.held(client).get("sides"), "they are put on no side by a guess"
    assert app.owner(app.mail(("Send the copy", SHORT), serves=[WORK])) == client, "known there from then on"
    elsewhere = app.mail(("Fill in the form", SHORT), serves=[HOME])
    assert app.owner(elsewhere) is None, "the school's is somebody else's question"
    assert app.owner(app.mail(("Ring the bell", "Maud Orrin"), serves=[HOME])) == client, "by their own name, anywhere"

    taken = app.client.post(f"/api/questions/{question}/answer/undo")
    assert taken.status_code == 200, taken.text
    assert not app.held(client).get("alias_sides") and not app.held(client)["aliases"]
    assert app.owner(app.mail(("Send the list", SHORT), serves=[WORK])) is None


def test_the_same_person_answered_on_each_side_is_known_on_both(app):
    client = app.person("Maud Orrin")
    for side in (WORK, HOME):
        app.answer(app.mail(("Send the invoice", SHORT), serves=[side]), client)
    assert [n["side"] for n in app.held(client)["alias_sides"]] == [WORK, HOME]
    assert app.held(client)["aliases"] == [SHORT]
    for side in (WORK, HOME):
        assert app.owner(app.mail(("Send the copy", SHORT), serves=[side])) == client


@pytest.mark.parametrize("known_by", ["org", "team"])
def test_someone_known_only_by_a_business_or_a_team_is_on_its_side(app, known_by):
    with app.store.transaction() as tx:
        org = tx.create("organization", {"name": "Example Lanterns", "side": WORK}, _PM).id
        group = org if known_by == "org" else tx.create("team", {"name": "Example Wicks"}, _PM).id
    client = app.person("Maud Orrin", aliases=[SHORT], **{known_by: group})
    if known_by == "team":
        app.person("Osric Pell", [WORK], team=group)
    assert app.owner(app.mail(("Send the invoice", SHORT), serves=[WORK])) == client
    assert app.owner(app.mail(("Fill in the form", SHORT), serves=[HOME])) is None


@pytest.mark.parametrize("name", ["Mary Ann", "Little Osric", "Dr Vantam", "Aunt May"])
def test_a_name_that_is_somebodys_saved_name_is_theirs_where_no_side_says_otherwise(app, name):
    who = app.person(name, [WORK])
    assert app.owner(app.mail(("Send the invoice", name), serves=[WORK])) == who
    assert app.owner(app.mail(("Send the copy", name), serves=[])) == who
    assert app.owner(app.paste(("Send the list", name))) == who


def test_a_saved_name_on_another_side_is_asked_about_only_when_a_title_or_family_word_starts_it(app):
    plain, titled = app.person("Mary Ann", [WORK]), app.person("Dr Vantam", [WORK])
    assert app.owner(app.mail(("Send the invoice", "Mary Ann"), serves=[HOME])) == plain
    assert app.owner(app.mail(("Send the copy", "Dr Vantam"), serves=[HOME])) is None
    assert app.owner(app.mail(("Send the list", "Dr Vantam"), serves=[])) == titled, "no side says it is another"


def test_a_known_senders_own_short_name_is_never_asked_about(app):
    who = app.person("Dr Vantam", [WORK], how_to_reach={"email": "vantam@example.com"})
    other = app.person("Maud Orrin", [WORK], aliases=[SHORT], how_to_reach={"email": "maud@example.com"})
    sent = app.mail(("I will bring the form", "Dr Vantam"), serves=[HOME], sender="Dr Vantam <vantam@example.com>")
    assert app.owner(sent) == who
    sent = app.mail(("I will bring the map", SHORT), serves=[HOME], sender=f"{SHORT} <maud@example.com>")
    assert app.owner(sent) == other


# ---- a mailbox for two sides: each to-do is on its own side (S-2607) -------------------------------------------------


def test_in_one_mailbox_each_to_do_names_its_own_sides_person(app):
    client, teacher = app.person("Maud Orrin", [WORK]), app.person("Osric Pell", [HOME])
    first = app.mail(("Send the invoice", SHORT, WORK))
    app.answer(first, client)
    form = app.mail(("Fill in the form", SHORT, HOME))
    assert app.owner(form) is None, "the family's is not the client"
    app.answer(form, teacher)
    both = app.mail(("Send the copy", SHORT, WORK), ("Sign the form", SHORT, HOME))
    assert (app.owner(both, 0), app.owner(both, 1)) == (client, teacher)


def test_in_one_mailbox_a_to_do_on_no_project_asks_and_is_not_filed_by_the_name(app):
    client = app.person("Maud Orrin", [WORK])
    app.answer(app.mail(("Send the invoice", SHORT, WORK)), client)
    unfiled = app.mail(("Bring the map", SHORT))
    assert app.owner(unfiled) is None and not app.made(unfiled).get("project")


def test_a_short_name_answered_as_someone_of_another_side_never_files_the_next_mail_there(app):
    """The client is a friend too: mail in the home mailbox about "Mr Harrow" is home mail, also after the answer."""
    client, friend = app.person("Maud Orrin", [WORK]), app.person("Osric Pell", [HOME])
    app.answer(app.mail(("Collect the letter", SHORT), serves=[HOME]), client)
    later = app.mail(("Bring the ladder", SHORT), serves=[HOME])
    assert app.owner(later) == client and app.made(later)["project"] == HOME
    app.answer(app.mail(("Send the invoice", "Aunt May"), serves=[WORK]), friend)
    later = app.mail(("Send the copy", "Aunt May"), serves=[WORK])
    assert app.owner(later) == friend and app.made(later)["project"] == WORK


def test_the_full_name_the_model_gives_for_a_short_one_files_nothing_on_its_side(app):
    client = app.person("Maud Orrin", [WORK])
    app.answer(app.mail(("Collect the letter", SHORT), serves=[HOME]), client)
    app.monkeypatch.setattr(
        app, "_reads", lambda asks, reads=app._reads: (reads(asks), f"{SHORT}: Bring the ladder")[1]
    )
    for written in ("Maud Orrin", client):
        assert app.made(app.mail(("Bring the ladder", written), serves=[HOME]))["project"] == HOME
    app.person("Osric Pell", [HOME], aliases=[SHORT])  # and with a teacher of the same short name
    assert app.made(app.mail(("Bring the ladder", "Maud Orrin"), serves=[HOME]))["project"] == HOME


@pytest.mark.parametrize("name", [SHORT, "Dr Vantam"])
def test_in_one_mailbox_a_client_saved_under_a_short_name_does_not_pull_a_to_do_to_the_business(app, name):
    app.person(name, [WORK])
    unfiled = app.mail(("Sign the school form", name))
    assert not app.made(unfiled).get("project")


@pytest.mark.parametrize("name", ["Dr. Anna Vantam", "Mrs Jane Orrin", "Coach Dan Pell"])
def test_someone_saved_with_a_title_and_a_full_name_still_files_what_names_them(app, name):
    """Adding a person from a message keeps the name as the message wrote it, title and all."""
    known = app.person(name, [WORK])
    for written in (name, known):
        app.monkeypatch.setattr(app, "_reads", _writes(app, f"{name} needs the report"))
        made = app.made(app.mail(("Send the report", written)))
        assert (made["project"], made["owners"][0]["person"]) == (WORK, known)


def _writes(app, words):
    """A message that says `words` and the to-do, whoever the assistant names as the one to do it."""
    reads = type(app)._reads
    return lambda asks: (reads(app, asks), f"{words}.\n{asks[0][0]}.")[1]


@pytest.mark.parametrize(
    "words", ["Mr Orrin wants the form", "Maud wants the form", "Orrin wants the form", "The form is wanted"]
)
def test_a_message_that_never_names_someone_in_full_is_not_filed_on_their_side(app, words):
    """Nobody has that short name on file yet, and the assistant, which sees who is on file, writes who it thinks."""
    client = app.person("Maud Orrin", [WORK])
    app.monkeypatch.setattr(app, "_reads", _writes(app, words))
    for written in ("Maud Orrin", client):
        assert not app.made(app.mail(("Sign the form", written))).get("project")
        assert app.made(app.mail(("Sign the form", written), serves=[HOME]))["project"] == HOME


@pytest.mark.parametrize(
    "words", ["Maud Orrin", "Orrin, Maud", "Maud T. Orrin", "Mrs Maud Orrin", "Maud\nOrrin", "MAUD ORRIN"]
)
def test_a_full_name_in_a_message_files_it_however_it_is_written(app, words):
    client = app.person("Maud Orrin", [WORK])
    app.monkeypatch.setattr(app, "_reads", _writes(app, f"{words} wants the form"))
    for written in ("Maud Orrin", client):
        assert app.made(app.mail(("Sign the form", written)))["project"] == WORK


@pytest.mark.parametrize(("name", "aliases", "word"), [("Maud Orrin", ["Orrin"], "Orrin"), ("Sam", [], "Sam")])
def test_one_word_in_somebody_elses_message_never_files_it_on_that_persons_side(app, name, aliases, word):
    app.person(name, [WORK], aliases=aliases)
    assert not app.made(app.mail(("Bring the crate", word))).get("project")
    assert app.made(app.mail(("Bring the crate", word), serves=[HOME]))["project"] == HOME


def test_pasted_words_on_no_project_are_read_on_the_side_each_to_do_is_filed_on(app):
    client = app.person("Maud Orrin", [WORK])
    app.answer(app.paste(("Send the invoice", SHORT, WORK)), client)
    assert app.held(client)["aliases"] == [SHORT], "the to-do's own side is the message's"
    later = app.paste(("Send the copy", SHORT, WORK), ("Sign the form", SHORT, HOME))
    assert (app.owner(later, 0), app.owner(later, 1)) == (client, None)
    assert app.owner(app.paste(("Bring the map", SHORT))) is None


def test_the_model_answering_with_the_full_name_does_not_get_round_the_question(app):
    """The message says only "Mr Harrow"; a model that knows the client writes who it thinks that is."""
    client = app.person("Maud Orrin", [WORK], aliases=[SHORT])
    words = "Mr Harrow: Sign the form"
    app.monkeypatch.setattr(app, "_reads", lambda asks, reads=app._reads: (reads(asks), words)[1])
    for written in ("Maud Orrin", client):
        assert app.owner(app.mail(("Sign the form", written, HOME))) is None
    assert app.owner(app.mail(("Sign the form", "Maud Orrin", WORK))) == client


# ---- the side a name was said on goes where the name goes ------------------------------------------------------------


def known(app, *said) -> str:
    return app.person("Maud Orrin", aliases=[SHORT], alias_sides=[{"name": SHORT, "side": s} for s in said])


def test_joining_two_people_keeps_the_sides_of_both(app):
    kept, gone = known(app, WORK), known(app, HOME)
    changes, _ = person_same.merged(app.store.read(), app.cfg, app.held(kept), app.held(gone))
    assert [n["side"] for n in changes["alias_sides"]] == [WORK, HOME]


def test_taking_the_name_off_someone_takes_its_side_off_too(app):
    who = known(app, WORK)
    with app.store.transaction() as tx:
        tx.update("person", who, {"aliases": []}, _PM, read_version=tx.get("person", who).version)
    assert app.held(who)["alias_sides"] == []


def test_a_side_that_goes_leaves_no_name_said_on_it(app):
    one, two = known(app, WORK), known(app, WORK, HOME)
    ops = side_holders.let_go_ops(app.store.read(), WORK)
    changed = {op["record"]["id"]: op["fields"] for op in ops if op.get("op") == "record.edit"}
    assert changed[one]["alias_sides"] == [] and changed[one]["aliases"] == []
    assert [n["side"] for n in changed[two]["alias_sides"]] == [HOME] and "aliases" not in changed[two]


def test_forgetting_someone_empties_the_sides_of_their_names():
    assert people_forget.BLANKED["alias_sides"] == []


def test_a_step_reads_names_on_its_side_and_the_whole_change_on_the_inputs(app):
    client = app.person("Maud Orrin", [WORK], aliases=[SHORT])
    people = People(app.store, app.cfg)
    assert people.resolve(SHORT).person == client, "work across several messages reads as before"
    change = app.mail(("Send the invoice", SHORT, WORK))
    people = People.for_input(app.store, app.cfg, app.store.read().get("changeset", change.id).data["request"])
    assert people.input_sides == {WORK, HOME} and people.resolve(SHORT).person == client
    for side, status in ((WORK, "ok"), (HOME, "ambiguous"), (None, "ambiguous")):
        with people.on_step(lambda side=side: side):
            assert people.resolve(SHORT).status == status
    assert people.step_side is None and name_asks.waiting(app.store.read(), app.cfg) == []


# ---- the address lines of a watched message (S-2663) ----------------------------------------------------------------

CLIENT, SMITH, DOCTOR = "Maud Orrin", "Tobias Smith", "Dr. Anna Vantam"
AT = {CLIENT: "maud@client.example", SMITH: "t@smith.example", DOCTOR: "anna@clinic.example"}
NOBODY = "The crate is by the door"
#: Mail in one mailbox for two sides: the lines that differ from a plain message, its words, who the assistant says does
#: it, and whether it files on that person's side.
REACHED = [
    ({"cc": AT[CLIENT]}, NOBODY, CLIENT, True),
    ({"cc": f"Maud Orrin <{AT[CLIENT]}>"}, NOBODY, CLIENT, True),
    ({"cc": f"Mrs Orrin <{AT[CLIENT]}>"}, NOBODY, CLIENT, True),
    ({"cc": f"Orrin <{AT[CLIENT].upper()}>"}, NOBODY, CLIENT, True),
    ({"cc": f"someone@example.com, {AT[CLIENT]}"}, NOBODY, CLIENT, True),
    ({"cc": f"someone@example.com,\r\n {AT[CLIENT]}"}, NOBODY, CLIENT, True),
    ({"to": f"me@example.com, {AT[CLIENT]}"}, NOBODY, CLIENT, True),
    ({"to": f'"Orrin, M." <{AT[CLIENT]}>, me@example.com'}, NOBODY, CLIENT, True),
    ({"sender": AT[CLIENT]}, NOBODY, CLIENT, True),
    ({"sender": f"Maud Orrin <{AT[CLIENT]}>"}, NOBODY, CLIENT, True),
    ({"cc": AT[SMITH]}, NOBODY, SMITH, True),
    ({"cc": f"Mr Smith <{AT[SMITH]}>"}, NOBODY, SMITH, True),
    ({"to": f"me@example.com, Tobias <{AT[SMITH]}>"}, NOBODY, SMITH, True),
    ({"cc": AT[DOCTOR]}, NOBODY, DOCTOR, True),
    ({"cc": f"Dr Vantam <{AT[DOCTOR]}>"}, NOBODY, DOCTOR, True),
    ({}, "Maud Orrin wants the crate", CLIENT, True),
    ({}, "Orrin, Maud wants the crate", CLIENT, True),
    ({}, "Maud T. Orrin wants the crate", CLIENT, True),
    ({}, "MAUD ORRIN wants the crate", CLIENT, True),
    ({}, f"Write to {SMITH} about the crate", SMITH, True),
    ({}, f"{DOCTOR} wants the crate", DOCTOR, True),
    ({}, "Anna Vantam wants the crate", DOCTOR, True),
    ({"cc": "Maud Orrin"}, NOBODY, CLIENT, True),
    ({"cc": f"Mr Smith <{AT[SMITH]}>"}, "Tobias Smith wants the crate", SMITH, True),
    ({"cc": "Mr Smith <other@example.com>"}, NOBODY, SMITH, False),
    ({"cc": "Mr Smith"}, NOBODY, SMITH, False),
    ({"cc": "Tobias"}, NOBODY, SMITH, False),
    ({"cc": "Orrin"}, NOBODY, CLIENT, False),
    ({"cc": "maud@example.com"}, NOBODY, CLIENT, False),
    ({}, "Mr Smith wants the crate", SMITH, False),
    ({}, "Tobias checks the pump", SMITH, False),
    ({}, "Maud wants the crate", CLIENT, False),
    ({}, "Orrin wants the crate", CLIENT, False),
    ({}, NOBODY, CLIENT, False),
    ({}, f"New in Work mail: a crate\n\nCc: {AT[CLIENT]}", CLIENT, False),
    ({}, f"See below.\n\nFrom: Desk\nCc: {AT[CLIENT]}", CLIENT, False),
]


def test_mail_that_reaches_someone_by_their_address_in_to_or_cc_is_filed_on_their_side(app):
    """Who a message is to and copied to is read below the line the app puts in front of it. Whatever filed by the
    names in it still does, and a short name or a stranger's address there files nothing."""
    known = {
        CLIENT: app.person(CLIENT, [WORK], how_to_reach={"email": AT[CLIENT]}),
        SMITH: app.person(SMITH, [WORK], how_to_reach={"email": AT[SMITH]}, aliases=["Mr Smith"]),
        DOCTOR: app.person(DOCTOR, [WORK], how_to_reach={"email": AT[DOCTOR]}),
    }
    wrong = []
    for lines, words, who, files in REACHED:
        app.monkeypatch.setattr(app, "_reads", _writes(app, words))
        made = app.made(app.mail(("Fetch the crate", known[who]), **lines))
        if made.get("project") != (WORK if files else None):
            wrong.append((lines, words, who, made.get("project")))
    assert not wrong, f"{len(wrong)} of {len(REACHED)}: {wrong}"
