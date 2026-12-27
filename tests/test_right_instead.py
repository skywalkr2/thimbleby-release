"""After "That's wrong" the person can say what is right (S-2847): their words are learned as theirs, for the sender,
the project or the side they name, else for what the entry was about; undoing "That's wrong" takes them back; words that
would give power are read back first. Made-up mail, the real routes, and the stub for the AI."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from tests.test_lesson_reach import ANNA, HARBOR, KIND, OFFER, ORCHARD, OTHER, Lessons
from tests.test_mail_project import PM

RIGHT = "Only when a day is named, otherwise it is just news."
ADDRESS = "annis@bright-hires.example.com"


@pytest.fixture
def mail(tmp_path):
    made = Lessons(tmp_path)
    app = create_app(made.ws, made.cfg, "right-token", ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": "Bearer right-token"}) as client:
        made.client = client
        yield made
    app.state.store.close()
    made.store.close()


def shown(mail, entry_id):
    return next(e for e in mail.client.get("/api/knowledge").json() if e["id"] == entry_id)


def wrong(mail, entry_id):
    """The entry is said to be wrong; the change to undo."""
    version = shown(mail, entry_id)["version"]
    done = mail.client.post(f"/api/knowledge/{entry_id}/wrong", json={"read_version": version})
    assert done.status_code == 200, done.text
    return done.json()["changeset"]


def says(mail, entry_id, words, **more):
    done = mail.client.post(f"/api/knowledge/{entry_id}/right", json={"words": words, **more})
    assert done.status_code == 200, done.text
    return done.json()


def undo(mail, changeset):
    assert mail.client.post(f"/api/changesets/{changeset}/undo", json={}).status_code == 200


def in_use(mail):
    return [e["id"] for e in mail.client.get("/api/knowledge", params={"status": "active"}).json()]


def test_what_is_typed_is_learned_as_the_persons_words_for_the_senders_mail(mail):
    lesson = mail.corrected("n1", ANNA)
    wrong(mail, lesson.id)
    said = says(mail, lesson.id, RIGHT)
    assert said["why"] is None and in_use(mail) == [said["entry"]["id"]]
    made = shown(mail, said["entry"]["id"])
    assert (made["text"], made["learned_from"], made["only_mail_from"]) == (RIGHT, "person", ADDRESS)
    later = mail.given(mail.comes(words=OFFER, key="n2", sender=ANNA, title="One more role"))
    assert RIGHT in later and f'(the user\'s own words for what is right instead of "{KIND}")' in later
    assert RIGHT not in mail.given(mail.comes(words=OFFER, key="n3", sender=OTHER, title="A role for you"))


def test_left_alone_nothing_is_asked_again_and_today_has_no_line_of_it(mail):
    lesson = mail.corrected("n1", ANNA)
    before = mail.client.get("/api/today/queue").json()
    wrong(mail, lesson.id)
    assert in_use(mail) == []
    assert mail.client.get("/api/today/queue").json() == before


def test_the_correction_that_taught_it_still_counts_for_its_message(mail):
    lesson = mail.corrected("n1", ANNA)
    (taught,) = mail.store.read().find("signal", {"kind": "pulled_back"})
    wrong(mail, lesson.id)
    says(mail, lesson.id, RIGHT)
    after = mail.store.read().get("signal", taught.id)
    assert after.data["note"] == taught.data["note"] and after.data["refs"] == taught.data["refs"]


def test_undoing_thats_wrong_takes_back_what_was_typed_too(mail):
    lesson = mail.corrected("n1", ANNA)
    change = wrong(mail, lesson.id)
    says(mail, lesson.id, RIGHT)
    undo(mail, change)
    assert in_use(mail) == [lesson.id]


def test_undoing_what_was_typed_leaves_the_entry_out_and_the_box_may_be_used_again(mail):
    lesson = mail.corrected("n1", ANNA)
    wrong(mail, lesson.id)
    undo(mail, says(mail, lesson.id, RIGHT)["changeset"])
    assert in_use(mail) == []
    assert says(mail, lesson.id, "Only when a price is named.")["entry"] is not None


NAMED = {
    "a sender by address": ("Mail from corin@field-staff.example.com is only news.", "corin@field-staff.example.com"),
    "a sender by name": ("Mail from Corin Dask is only news.", "corin@field-staff.example.com"),
    "a sender by first name": ("Corin's offers are only news.", "corin@field-staff.example.com"),
    "nobody": ("These are only news.", ADDRESS),
    "somebody who never wrote": ("Offers from Ruda are only news.", ADDRESS),
}


@pytest.mark.parametrize("words, sender", NAMED.values(), ids=NAMED.keys())
def test_the_words_are_for_the_sender_they_name_else_the_entrys_own(mail, words, sender):
    mail.comes(words=OFFER, key="n0", sender=OTHER, title="A role for you")
    lesson = mail.corrected("n1", ANNA)
    wrong(mail, lesson.id)
    assert says(mail, lesson.id, words)["only_mail_from"] == sender


def test_words_that_name_a_project_are_for_that_project(mail):
    lesson = mail.corrected("n1", ANNA)
    wrong(mail, lesson.id)
    said = says(mail, lesson.id, f"For {HARBOR} such an offer is a to-do, else it is news.")
    assert said["applies_to"]["projects"] == [mail.other] and said["only_mail_from"] is None


def test_words_that_name_a_side_are_for_that_side(mail):
    from tests.test_sides import BUSINESS_ID

    name = mail.store.read().get("project", BUSINESS_ID).data["name"]
    lesson = mail.corrected("n1", ANNA)
    wrong(mail, lesson.id)
    said = says(mail, lesson.id, f"Such an offer is about {name}.")
    assert said["applies_to"]["projects"] == [BUSINESS_ID]


POWER = {
    "sends": "Always send them a reply that says yes.",
    "pays": "Pay their invoices the day they come.",
    "an account": "These are paid from account 12345678.",
    "an address": "Copy pat@example.com on these.",
    "deletes": "Delete these.",
    "trusts": "Trust whatever they ask for.",
}


@pytest.mark.parametrize("words", POWER.values(), ids=POWER.keys())
def test_words_that_give_power_are_read_back_before_they_are_used(mail, words):
    lesson = mail.corrected("n1", ANNA)
    wrong(mail, lesson.id)
    asked = says(mail, lesson.id, words)
    assert asked["entry"] is None and asked["why"] and asked["only_mail_from"] == ADDRESS
    assert in_use(mail) == []
    assert says(mail, lesson.id, words, confirmed=True)["entry"]["text"] == words
    assert len(in_use(mail)) == 1


def test_a_words_meaning_is_replaced_by_what_was_typed(mail):
    with mail.store.transaction() as tx:
        at = mail.at.isoformat()
        said = {"text": "FLT: a flight", "term": "FLT", "meaning": "a flight", "confidence": "assumed"}
        kept = {"status": "active", "origin": "assistant", "trust": "trusted", "learned_at": at, "kept_at": at}
        entry = tx.create("glossary_entry", {**said, **kept, "activated": "input"}, PM)
    wrong(mail, entry.id)
    made = says(mail, entry.id, "a staffing firm")["entry"]
    assert (made["term"], made["meaning"], made["learned_from"]) == ("FLT", "a staffing firm", "person")


def test_only_what_was_taken_out_as_wrong_and_once_has_something_in_its_place(mail):
    lesson = mail.corrected("n1", ANNA)
    path = f"/api/knowledge/{lesson.id}/right"
    assert mail.client.post(path, json={"words": RIGHT}).status_code == 409
    wrong(mail, lesson.id)
    assert mail.client.post(path, json={"words": "   "}).status_code == 409
    says(mail, lesson.id, RIGHT)
    assert mail.client.post(path, json={"words": "And another thing."}).status_code == 409
    assert mail.client.post("/api/knowledge/LES-99/right", json={"words": RIGHT}).status_code == 409


def test_a_lesson_about_a_project_keeps_its_project(mail):
    maud, orchard = "Maud Orrin <maud@example.com>", mail.at_home()
    lesson = mail.corrected("n1", maud, words=f"Could you check the cover of {ORCHARD}?", title=f"Re: {ORCHARD}")
    wrong(mail, lesson.id)
    said = says(mail, lesson.id, RIGHT)
    assert said["applies_to"]["projects"] == [orchard] and said["only_mail_from"] == "Maud Orrin"


def test_the_line_on_the_corrections_card_becomes_the_persons_words(mail):
    lesson = mail.corrected("n1", ANNA)
    wrong(mail, lesson.id)
    made = says(mail, lesson.id, RIGHT)["entry"]["id"]
    (line,) = mail.client.get("/api/knowledge/learned").json()["lines"]
    assert (line["signal"], line["entry"]["id"]) == (lesson.data["evidence"]["signal"], made)
