"""What the person asks somebody for by mail, and what somebody promises them, is followed up with whoever it is (design
6.7, 6.33): the message's own addresses say who, nothing is sent and nobody is asked about somebody the person has
written to. Every way an outsider could start or steer one is refused. Run through the dispatcher, with a stand-in
answer. Everything here is made up."""

from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import contact_tally
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import undo
from engine.contact_tally import Contact
from engine.dispatcher import process
from engine.followups import sections
from engine.intake import hand_in
from engine.packet import build
from tests.test_corrections import pm_of
from tests.test_knowledge_records import source
from tests.test_note_beside_outside import _ENGINE, NOW, env, run, statuses, why  # noqa: F401
from tests.test_open_part import asked as who_asks
from tests.test_project_news import made

TOKEN = "a-token-for-tests"
ME = "me@example.com"
WREN = "wren@example.org"
COMPANY = "help@example.org"
ASK = "Could you send a sample of the paper and your delivery schedule?"
WANTED = "Send a sample of the paper and the delivery schedule"
SENT = NOW - timedelta(days=2)
PROMISE = "I'll send you the measurements on Monday."


def contact(address: str, shown: str = "", *, to: int = 2, hints: tuple[str, ...] = ()) -> Contact:
    return Contact(address, shown or address, shown, 1, to, None, None, (), None, hints)


@pytest.fixture
def post(env, monkeypatch):  # noqa: F811
    """A workspace whose person writes from `ME`, with the correspondents a test lists."""
    _, cfg, store = env
    known: list[Contact] = []
    monkeypatch.setattr(contact_tally, "tally", lambda *_: list(known))
    with store.transaction() as tx:
        me = tx.get("person", pm_of(cfg))
        tx.update("person", me.id, {"how_to_reach": {"email": [ME]}}, _ENGINE, read_version=me.version)
    return env, known


def mail(sender: str, to: str, body: str, subject: str = "The paper", at=SENT) -> str:
    day = at.strftime("%a, %d %b %Y %H:%M:%S +0000")
    return f"New in Mail: {subject}\n\nFrom: {sender}\nTo: {to}\nSubject: {subject}\nDate: {day}\n\n{body}"


def kept_text(ws, text: str) -> str:
    digest = hashlib.sha256(text.encode()).hexdigest()
    ws.sources_dir.mkdir(parents=True, exist_ok=True)
    (ws.sources_dir / f"{digest}.txt").write_text(text, encoding="utf-8")
    return digest


def arrives(env, text: str, *, by_you: bool = False, proved: bool | None = None) -> str:  # noqa: F811
    """A message a connected mailbox brought in: one the person sent, or one that came to them."""
    ws, _, store = env
    watched = {"source": "mailbox", "key": hashlib.sha256(text.encode()).hexdigest()[:12], "change": "new"}
    watched |= {"by_you": by_you, "sender_verified": proved, "author": text.split("From: ")[1].splitlines()[0]}
    kept = source(store, kind="watched:mailbox", title="The paper", content_hash=kept_text(ws, text), watched=watched)
    at = {"task": "notes", "origin": "input", "state": "queued", "created_at": NOW.isoformat(), "source": kept}
    with store.transaction() as tx:
        return tx.create("request", at, _ENGINE).id


def ask(owner: str = WREN, quote: str = ASK, **more) -> dict:
    return {"op": "action.add", "text": WANTED, "owners": [owner], "asked": True, "evidence": {"quote": quote}, **more}


def owed(cfg, *owners: str, quote: str = PROMISE, text: str = "Send you the measurements") -> dict:
    said = {"promised_to": [pm_of(cfg)], "basis": "said", "evidence": {"quote": quote}}
    return {"op": "action.add", "text": text, "owners": list(owners), **said}


def follow_ups(env) -> dict[str, list[dict]]:  # noqa: F811
    _, cfg, store = env
    return {s.name: s.actions for s in sections(store, cfg, NOW.date()) if not s.is_pm and s.actions}


def the_person(store, address: str):
    return next((p for p in store.read().list("person") if address in str(p.data.get("how_to_reach"))), None)


# ---- what the person asks for ----


def test_what_the_person_asks_in_a_message_they_sent_is_a_follow_up_on_its_reader_asked_that_day(post):
    env, known = post  # noqa: F811
    _, _, store = env
    known.append(contact(WREN, "Wren Aldous"))
    request = arrives(env, mail(ME, f"Wren Aldous <{WREN}>", ASK), by_you=True)
    outcomes = run(env, request, [ask()])
    assert statuses(outcomes) == ["applied"], why(outcomes)
    ((name, rows),) = [(n, r) for n, r in follow_ups(env).items() if any(x["text"] == WANTED for x in r)]
    row = next(x for x in rows if x["text"] == WANTED)
    assert name == "Wren Aldous" and row["told"] == SENT.date().isoformat() and row["out"] and not row["to_send"]
    assert row["sent_source"] == store.read().get("request", request).data["source"]
    assert who_asks(store) == [] and not store.read().list("act")
    undo(store, made(store, request))
    assert not any(x["text"] == WANTED for rows in follow_ups(env).values() for x in rows)
    assert the_person(store, WREN) is None


def test_what_was_asked_of_a_reader_is_never_sent_back_for_a_date(post):
    env, known = post  # noqa: F811
    known.append(contact(WREN, "Wren Aldous"))
    request = arrives(env, mail(ME, f"Wren Aldous <{WREN}>", f"{ASK} I am away on Saturday."), by_you=True)
    ws, cfg, store = env
    tries = []

    def answer(task):
        tries.append(task.request)
        return json.dumps({"summary": "Done.", "ops": [ask()]})

    set_responder(answer)
    try:
        process(ws, store, cfg, Router(cfg, store, env={}), request, now=NOW)
    finally:
        set_responder(None)
    assert len(tries) == 1, tries[-1][-600:]
    assert [a.data["text"] for a in store.read().list("action")].count(WANTED) == 1


def test_a_reader_with_no_name_and_a_business_are_kept_for_the_follow_up_and_left_out_of_people(post):
    env, known = post  # noqa: F811
    _, _, store = env
    known += [contact("orders@example.org", "Harbor Print Co", hints=("role", "company")), contact("k7@example.net")]
    for address in ("orders@example.org", "k7@example.net"):
        assert statuses(run(env, arrives(env, mail(ME, address, ASK), by_you=True), [ask(address)])) == ["applied"]
        assert the_person(store, address).data["unlisted"] is True
    assert the_person(store, "k7@example.net").data["full_name"] == "k7@example.net"
    assert {"Harbor Print Co", "k7@example.net"} <= set(follow_ups(env))


def test_naming_the_entry_kept_for_a_follow_up_puts_them_among_the_people(post):
    env, known = post  # noqa: F811
    ws, cfg, store = env
    known.append(contact("k7@example.net"))
    run(env, arrives(env, mail(ME, "k7@example.net", ASK), by_you=True), [ask("k7@example.net")])
    app = create_app(ws, cfg, TOKEN, start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:

        def entry() -> dict:
            return next(p for p in client.get("/api/people").json() if "k7@example.net" in str(p["how_to_reach"]))

        assert entry()["unlisted"] is True
        client.post(f"/api/people/{entry()['id']}", json={"full_name": "Kit Sorrel"}).raise_for_status()
        assert (entry()["name"], entry()["unlisted"]) == ("Kit Sorrel", None)


@pytest.mark.parametrize(
    ("body", "quote"),
    [
        (f"Fine by me.\n\nOn Tue, Dec 1, 2026 at 9:00 AM Wren <{WREN}> wrote:\n> {ASK}\n", ASK),
        (f"See below.\n\n---------- Forwarded message ---------\nFrom: Wren <{WREN}>\nSubject: Paper\n\n{ASK}\n", ASK),
        ("Thanks!", "The paper"),
    ],
    ids=["quoted", "forwarded", "only in the subject"],
)
def test_words_the_message_only_quotes_start_nothing(post, body, quote):
    env, known = post  # noqa: F811
    known.append(contact(WREN, "Wren Aldous"))
    outcomes = run(env, arrives(env, mail(ME, WREN, body), by_you=True), [ask(quote=quote)])
    assert statuses(outcomes) == ["refused"] and "didn't ask this" in outcomes[0]["reason"]


def test_only_the_persons_own_sent_mail_starts_one(post):
    env, known = post  # noqa: F811
    ws, cfg, store = env
    known.append(contact(WREN, "Wren Aldous"))
    text = mail(ME, WREN, ASK)
    pasted = hand_in(ws, store, pasted=text, now=NOW, cfg=cfg).request
    for request in (arrives(env, text), arrives(env, mail(WREN, ME, ASK), proved=True), pasted):
        outcomes = run(env, request, [ask()])
        assert statuses(outcomes) == ["refused"] and "own sent mail" in outcomes[0]["reason"], why(outcomes)


def test_the_one_asked_is_on_the_to_line_and_never_the_person_or_an_address_nobody_answers(post):
    env, known = post  # noqa: F811
    news = "news@example.net"
    known += [contact(WREN, "Wren Aldous"), contact(news, "Paper News", hints=("bulk",))]

    def outcome(to: str, owner: str) -> dict:
        return run(env, arrives(env, mail(ME, to, f"{ASK} {to} {owner}"), by_you=True), [ask(owner)])[0]

    two = f"{WREN}, oak@example.org"
    assert "the one reader" in outcome(two, "somebody@example.net")["reason"]
    assert outcome(two, "oak@example.org")["status"] == "applied"
    assert "nobody but the user" in outcome(ME, ME)["reason"]
    assert "automatic or mailing" in outcome(news, news)["reason"]


def test_one_message_starts_one_follow_up_on_a_reader(post):
    env, known = post  # noqa: F811
    known.append(contact(WREN, "Wren Aldous"))
    second = ask() | {"text": "Send the delivery schedule"}
    assert statuses(run(env, arrives(env, mail(ME, WREN, ASK), by_you=True), [ask(), second])) == ["applied", "refused"]


def later_mail(env, body: str) -> None:  # noqa: F811
    """A message from the reader on the same conversation, a day after."""
    ws, _, store = env
    text = mail(WREN, ME, body, "Re: The paper", SENT + timedelta(days=1))
    digest = kept_text(ws, text)
    head = {"sender": WREN, "received": (SENT + timedelta(days=1)).isoformat(), "participants": [ME]}
    kept = {"source": "mailbox", "key": "later", "title": "Re: The paper", "content_hash": digest}
    with store.transaction() as tx:
        tx.create("snapshot", {**kept, "seen_at": NOW.isoformat(), "message": head}, _ENGINE)


def test_what_the_reader_wrote_since_is_shown_and_one_that_cannot_be_read_starts_nothing(post, monkeypatch):
    env, known = post  # noqa: F811
    ws, cfg, store = env

    known.append(contact(WREN, "Wren Aldous"))
    later_mail(env, "Here is the sample, and the schedule is attached.")
    request = arrives(env, mail(ME, WREN, ASK), by_you=True)
    shown = build(ws, store, cfg, request, NOW.date()).task.request
    assert "Here is the sample, and the schedule is attached." in shown.split("since, on the same conversation")[1]
    with store.transaction() as tx:
        snap = next(s for s in tx.list("snapshot") if s.data["key"] == "later")
        tx.update("snapshot", snap.id, {"content_hash": "0" * 64}, _ENGINE, read_version=snap.version)
    outcomes = run(env, request, [ask()])
    assert statuses(outcomes) == ["refused"] and "written on this conversation since" in outcomes[0]["reason"]


def test_the_readers_answer_ends_it_part_of_one_leaves_the_rest_and_thanks_end_nothing(post):
    env, known = post  # noqa: F811
    _, _, store = env
    known.append(contact(WREN, "Wren Aldous"))
    run(env, arrives(env, mail(ME, WREN, ASK), by_you=True), [ask()])
    item = next(a.id for a in store.read().list("action") if a.data["text"] == WANTED)

    def answers(body: str, op: dict) -> dict:
        text = mail(f"Wren Aldous <{WREN}>", ME, body, "Re: The paper", NOW)
        outcomes = run(env, arrives(env, text, proved=True), [{**op, "id": item, "evidence": {"quote": body}}])
        assert statuses(outcomes) == ["applied"], why(outcomes)
        return store.read().get("action", item).data

    thanks = answers("Thanks, I'll have a look.", {"op": "action.news", "text": "Will have a look", "reply": True})
    assert thanks["status"] == "open"
    part = "The sample of the paper is sent, and the delivery schedule comes later."
    left = {"delivered": "The sample of the paper", "left": "Send the delivery schedule"}
    after = answers(part, {"op": "action.part", **left})
    assert after["status"] == "open" and after["text"] == "Send the delivery schedule"
    assert answers("I have sent the delivery schedule.", {"op": "action.close"})["status"] == "done"


def test_nobody_else_and_no_other_conversation_ends_what_was_asked(post):
    env, known = post  # noqa: F811
    _, _, store = env
    oak = "oak@example.org"
    known += [contact(WREN, "Wren Aldous"), contact(oak, "Oak Tamsin")]
    run(env, arrives(env, mail(ME, WREN, ASK), by_you=True), [ask()])
    run(
        env,
        arrives(env, mail(ME, oak, "Could you book the van?", "Van"), by_you=True),
        [ask(oak, "Could you book the van?")],
    )
    item = next(a.id for a in store.read().list("action") if a.data["text"] == WANTED)
    body = "I have sent the sample of the paper and the delivery schedule."
    close = {"op": "action.close", "id": item, "evidence": {"quote": body}}
    for sender, subject, proved in (
        (oak, "Re: The paper", True),
        (WREN, "Lunch", True),
        (WREN, "Re: The paper", False),
    ):
        assert statuses(run(env, arrives(env, mail(sender, ME, body, subject, NOW), proved=proved), [close])) == [
            "held"
        ]
        assert store.read().get("action", item).data["status"] == "open"


RIGHTS = "Do you offer a full copyright transfer for a finished cover, and what does it cost?"
RIGHTS_WANTED = "Say whether they offer a full copyright transfer for a finished cover, and what it costs"
NO = "We don't offer a full copyright transfer."


def asked_about_rights(env, known) -> str:  # noqa: F811
    """What the person asked a cover shop by mail, as the to-do it became, with the header kept of the mail."""
    _, _, store = env
    known.append(contact(WREN, "Wren Aldous"))
    request = arrives(env, mail(ME, WREN, RIGHTS, "Rights to my cover"), by_you=True)
    asked = {**ask(quote=RIGHTS), "text": RIGHTS_WANTED}
    assert statuses(run(env, request, [asked])) == ["applied"]
    header(env, request, {"message_id": "<asked@example.com>"})
    return next(a.id for a in store.read().list("action") if a.data["text"] == RIGHTS_WANTED)


def header(env, request: str, message: dict) -> None:  # noqa: F811
    _, _, store = env
    source = store.read().get("source", store.read().get("request", request).data["source"])
    at = {"source": "mailbox", "key": source.data["watched"]["key"], "title": "-", "content_hash": "0" * 64}
    with store.transaction() as tx:
        tx.create("snapshot", {**at, "seen_at": NOW.isoformat(), "message": message}, _ENGINE)


@pytest.mark.parametrize(
    ("said", "sender", "follows", "ends"),
    [
        (NO, WREN, True, "applied"),  # a plain no, under a help desk's own subject, answering the very message
        (NO, WREN, False, "held"),  # the same words with nothing to say which message they answer
        (NO, "oak@example.org", True, "held"),  # somebody else of the company
        ("We can't say yet whether we offer a full copyright transfer.", WREN, True, "held"),
        ("We don't sell mugs.", WREN, True, "held"),
        # S-3221: the answer is put off in the sentence after the one that is quoted
        (f"{NO}|I'm looking into what one would cost and will get back to you on Friday.", WREN, True, "held"),
    ],
)
def test_a_no_from_the_one_asked_answers_what_was_asked(post, said, sender, follows, ends):
    env, known = post  # noqa: F811
    _, _, store = env
    item = asked_about_rights(env, known)
    said, *more = said.split("|")
    text = "\n\n".join([said, *more])
    request = arrives(env, mail(f"Help desk <{sender}>", ME, text, "[Covers] Request #48213", NOW), proved=True)
    header(env, request, {"references": ["<asked@example.com>"] if follows else []})
    outcomes = run(env, request, [{"op": "action.close", "id": item, "evidence": {"quote": said}}])
    assert statuses(outcomes) == [ends], why(outcomes)
    assert store.read().get("action", item).data["status"] == ("done" if ends == "applied" else "open")


@pytest.mark.parametrize(
    ("body", "sender", "subject", "shown"),
    [
        (NO, WREN, "[Covers] Request #48213", True),
        (NO, "help@example.org", "[Covers] Request #48213", True),
        (NO, "help@example.org", "Re: Rights to my cover", True),
        ("Our new mugs are here.", WREN, "[Covers] Request #48213", False),
        (NO, "help@example.net", "[Covers] Request #48213", False),
    ],
)
def test_an_answer_that_came_in_another_message_is_shown_with_the_question(post, body, sender, subject, shown):
    env, _ = post  # noqa: F811
    ws, cfg, store = env
    text = mail(sender, ME, body, subject, SENT + timedelta(days=1))
    head = {"sender": sender, "received": (SENT + timedelta(days=1)).isoformat(), "participants": [ME]}
    kept = {"source": "mailbox", "key": "ticket", "title": subject, "seen_at": NOW.isoformat()}
    with store.transaction() as tx:
        tx.create("snapshot", {**kept, "content_hash": kept_text(ws, text), "message": head}, _ENGINE)
    request = arrives(env, mail(ME, WREN, RIGHTS, "Rights to my cover"), by_you=True)
    told = build(ws, store, cfg, request, NOW.date()).task.request
    assert ("in another message" in told and body in told) is shown


# ---- what somebody promises the person ----


@pytest.mark.parametrize(
    "named", ["Dmitri Volkov", "Dm", "dm@example.org", None], ids=["signed", "shown", "address", "none"]
)
def test_a_promise_in_a_message_is_its_writers_whatever_name_the_mail_program_shows(post, named):
    env, known = post  # noqa: F811
    _, cfg, store = env
    known.append(contact("dm@example.org", "Dm"))
    text = mail("Dm <dm@example.org>", ME, f"{PROMISE}\n\nBest,\nDmitri Volkov")
    outcomes = run(env, arrives(env, text), [owed(cfg, *([named] if named else []))])
    assert statuses(outcomes) == ["applied"], why(outcomes)
    assert who_asks(store) == []
    person = the_person(store, "dm@example.org")
    assert person.data["full_name"] == ("Dmitri Volkov" if named == "Dmitri Volkov" else "Dm")
    (action,) = [a for a in store.read().list("action") if a.data["text"] == "Send you the measurements"]
    assert action.data["status"] == "open" and [o["person"] for o in action.data["owners"]] == [person.id]
    assert person.data["full_name"] in follow_ups(env)


def test_the_writers_step_that_adds_them_uses_their_address_too(post):
    env, known = post  # noqa: F811
    _, cfg, store = env
    known.append(contact("dm@example.org", "Dm"))
    text = mail("Dm <dm@example.org>", ME, f"{PROMISE}\n\nBest,\nDmitri Volkov")
    add = {"op": "person.add", "full_name": "Dmitri Volkov"}
    outcomes = run(env, arrives(env, text), [add, owed(cfg, "Dmitri Volkov")])
    assert statuses(outcomes) == ["applied", "applied"], why(outcomes)
    people = [p for p in store.read().list("person") if p.data["full_name"] == "Dmitri Volkov"]
    assert len(people) == 1 and people[0].data["how_to_reach"] == {"email": ["dm@example.org"]}


def test_a_promise_from_somebody_the_person_never_wrote_to_or_a_forged_sender_waits_and_is_never_a_to_do(post):
    env, known = post  # noqa: F811
    _, cfg, store = env
    known += [contact("new@example.org", "Ona Fell", to=0), contact(WREN, "Wren Aldous")]
    for sender, proved in (("Ona Fell <new@example.org>", True), (f"Wren Aldous <{WREN}>", False)):
        request = arrives(env, mail(sender, ME, PROMISE), proved=proved)
        outcomes = run(env, request, [owed(cfg)])
        assert statuses(outcomes) == ["held"], why(outcomes)
    assert len(who_asks(store)) == 2
    assert not [a for a in store.read().list("action") if a.data["text"] == "Send you the measurements"]
    assert the_person(store, "new@example.org") is None and the_person(store, WREN) is None


def test_a_name_in_the_signature_that_is_somebody_else_on_file_is_never_joined_to_the_address(post):
    env, known = post  # noqa: F811
    _, cfg, store = env
    known.append(contact("dm@example.org", "Dm"))
    other = next(p for p in store.read().list("person") if p.id != pm_of(cfg))
    text = mail("Dm <dm@example.org>", ME, f"{PROMISE}\n\nBest,\nDm")
    run(env, arrives(env, text), [owed(cfg, "Dm")])
    assert "dm@example.org" not in str(store.read().get("person", other.id).data.get("how_to_reach"))
    assert the_person(store, "dm@example.org").id != other.id


def test_what_was_asked_is_due_a_nudge_after_the_usual_wait(post):
    env, known = post  # noqa: F811
    _, cfg, store = env
    known.append(contact(WREN, "Wren Aldous"))
    run(env, arrives(env, mail(ME, WREN, ASK), by_you=True), [ask()])
    late: date = NOW.date() + timedelta(days=60)
    rows = [a for s in sections(store, cfg, late) if s.name == "Wren Aldous" for a in s.actions]
    assert [a["chase_due"] for a in rows] == [True]


@pytest.mark.parametrize(
    ("later", "asked"),
    [
        (f"Inkwell <{COMPANY}>", False),  # the same address wrote both
        ("Inkwell <hello@example.net>", True),  # another one's name is only the same word
        # S-3221: so is one that was also sent to the real one's address
        (f"Inkwell <hello@example.net>|{ME}, {COMPANY}", True),
    ],
)
def test_a_company_put_on_file_from_mail_isnt_asked_about_any_more(post, later, asked):
    env, known = post  # noqa: F811
    _, cfg, store = env
    known += [contact(COMPANY, "Inkwell", to=0), contact("hello@example.net", "Inkwell", to=0)]
    sender, _, to = later.partition("|")
    outcomes = run(env, arrives(env, mail(sender, to or ME, PROMISE), proved=True), [owed(cfg)])
    assert statuses(outcomes) == ["held"], why(outcomes)
    assert len(who_asks(store)) == 1
    known[0] = contact(COMPANY, "Inkwell", to=1)
    run(env, arrives(env, mail(ME, f"Inkwell <{COMPANY}>", ASK), by_you=True), [ask(COMPANY)])
    assert the_person(store, COMPANY) is not None
    assert bool(who_asks(store)) is asked
