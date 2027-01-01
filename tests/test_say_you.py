"""What the assistant wrote about the person is said to them as "you" wherever they read it (design 7.12): by their full
name, by their first name, with an initial, or as "the user", and a day written year-month-day is written as their days
are. Words between quotation marks, a longer name that only holds theirs, and a sentence about a name itself stay."""

from __future__ import annotations

import pytest

from engine import to_you
from engine.facts import told_words
from tests.test_same_order import base, env  # noqa: F401


@pytest.fixture
def say(env):  # noqa: F811
    _, cfg, store = env
    me = cfg.workspace.user.person
    full = store.read().get("person", me).data["full_name"]
    first, *_, last = full.split()
    names = {"full": full, "first": first, "last": last}
    speak = to_you.speaker(store.read(), cfg, me)
    return lambda text: speak(text.format(**names)), names


@pytest.mark.parametrize(
    ("written", "read"),
    [
        ("{first} has joined a monthly subscription.", "You have joined a monthly subscription."),
        ("{first} {last} is a member of the book club.", "You are a member of the book club."),
        ("{first} Q. {last} joined the book club.", "You joined the book club."),
        ("{first} collects first printings.", "You collect first printings."),
        ("{first} always carries a spare key.", "You always carry a spare key."),
        ("The shop wrote to {full} about the atlas.", "The shop wrote to you about the atlas."),
        ("A key in the user's own account expired.", "A key in your own account expired."),
        ("The user wants the blue one.", "You want the blue one."),
        ("The club sent the user a form.", "The club sent you a form."),
        ("It ships because {first} was charged.", "It ships because you were charged."),
        ("{full}: the atlas is ready.", "You: the atlas is ready."),
        # The rest of the sentence calls them the same.
        (
            "From January 1, 2027, {first} will publish his books through his own company, which he fully owns.",
            "From January 1, 2027, you will publish your books through your own company, which you fully own.",
        ),
        ("{first} said she keeps her keys herself.", "You said you keep your keys yourself."),
        ("{first} asked them to send her the form.", "You asked them to send you the form."),
        # Somebody else is in the sentence, so who "he" is can't be told.
        ("{first} met a friend and his dog.", "You met a friend and his dog."),
        (
            "{first} agreed with the tenant that he leaves on May 1.",
            "You agreed with the tenant that he leaves on May 1.",
        ),
        (
            "{first} booked the photographer, and he comes at noon.",
            "You booked the photographer, and he comes at noon.",
        ),
        ("{first} wrote to Gideon about his order.", "You wrote to Gideon about his order."),
        ("After Gideon called, {first} sent his order.", "After Gideon called, you sent his order."),
        ("{first} says he's away on Friday.", "You say he's away on Friday."),
    ],
)
def test_words_about_the_person_say_you(say, written, read):
    speak, _ = say
    assert speak(written) == read


@pytest.mark.parametrize(
    "written",
    [
        "{first} Quillfeather runs the shop.",  # somebody else's longer name
        "Alex {first} runs the shop.",
        'The card says "{full} is the best".',  # words somebody wrote
        "The table is booked in the name of {full}.",  # the name itself is what it says
        "Write to {first}.{last}@example.com.",
        "The user guide has the steps.",
        "The shop lent {first} books.",  # can't tell who does what: the name is better than a wrong sentence
    ],
)
def test_what_is_not_plainly_about_the_person_keeps_its_words(say, written):
    speak, names = say
    assert speak(written) == written.format(**names)


def test_a_day_inside_a_sentence_is_written_as_the_persons_days_are(say):
    speak, _ = say
    said = speak("The key expired on 2026-12-24.")
    assert "2026-12-24" not in said and "Dec" in said and "24" in said


def test_a_name_that_is_an_everyday_word_is_not_taken_for_the_person(env):  # noqa: F811
    from engine.storage import WriteContext

    _, cfg, store = env
    me = cfg.workspace.user.person
    with store.transaction() as tx:
        now = tx.get("person", me)
        by = WriteContext(actor="pm", trust="trusted", op="record.edit")
        tx.update("person", me, {"full_name": "Will Marlowe", "first_name": "Will"}, by, read_version=now.version)
    speak = to_you.speaker(store.read(), cfg, me)
    assert speak("Will the shop open?") == "Will the shop open?"
    assert speak("Will Marlowe has the tickets.") == "You have the tickets."
    assert speak("Will's coat is at the shop.") == "Your coat is at the shop."


def test_a_first_name_two_people_have_is_left(env):  # noqa: F811
    from engine.storage import WriteContext

    _, cfg, store = env
    me = cfg.workspace.user.person
    first = store.read().get("person", me).data["full_name"].split()[0]
    with store.transaction() as tx:
        by = WriteContext(actor="pm", trust="trusted", op="person.add")
        tx.create("person", {"full_name": f"{first} Quillfeather"}, by)
    speak = to_you.speaker(store.read(), cfg, me)
    assert speak(f"{first} has the tickets.") == f"{first} has the tickets."


def test_a_fact_from_somebodys_mail_is_said_to_the_person_too(env):  # noqa: F811
    """Only a fact the person told was said back with "your"; one from a mail kept their name."""
    _, cfg, store = env
    me = cfg.workspace.user.person
    full = store.read().get("person", me).data["full_name"]
    fact = {"text": f"{full} is on the waiting list.", "trust": "untrusted"}
    assert told_words(store.read(), cfg, fact, me) == "You are on the waiting list."


def test_every_screen_that_shows_a_fact_or_a_reason_says_you(env):  # noqa: F811
    """The fact's page, the Schedule's Timeline, and an area's reason read alike, and the record keeps its words."""
    from datetime import UTC, datetime, timedelta

    from fastapi.testclient import TestClient

    from api.app import create_app
    from engine.storage import WriteContext

    ws, cfg, store = env
    me = cfg.workspace.user.person
    full = store.read().get("person", me).data["full_name"]
    soon = (datetime.now(UTC) + timedelta(days=2)).date()
    written = f"{full} has a club card that ends on {soon.isoformat()}."
    by = WriteContext(actor="assistant", trust="untrusted", op="fact")
    with store.transaction() as tx:
        fact = tx.create(
            "fact",
            {"text": written, "trust": "untrusted", "on": soon.isoformat(), "on_kind": "expiry"},
            by,
        ).id
    store.close()
    app = create_app(ws, cfg, "t", ui_dist=ws.root / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": "Bearer t"}) as client:
        page = client.get(f"/api/record-pages/{fact}?kind=fact")
        assert page.status_code == 200, page.text
        assert page.json()["name"].startswith("You have a club card") and soon.isoformat() not in page.json()["name"]
        shown = client.get("/api/schedule/timeline").text
        assert "You have a club card" in shown and full not in shown.split("You have a club card")[1][:60]
        assert client.get(f"/api/record?kind=fact&id={fact}").json()["fields"]["text"] == written
