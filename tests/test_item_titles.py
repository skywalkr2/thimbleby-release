"""A title's topic is never a bare word or a cut-off sentence (design 7.14): a topic from the assistant with fewer words
than `language.title_min_words` gives way to the first meaningful line of what came in only when that line is whole;
with no whole line the assistant's short topic stays (two words or more), and with none of these the topic is empty, so
the screen says it is missing. Deterministic, so a note that is only "Noted." is never what a person scans a list by,
and no title ends in a piece of a sentence."""

from __future__ import annotations

import pytest

from engine.language_words import shipped
from engine.names import Resolved
from engine.titles import persons_note, title_for
from tests.conftest import DEMO_B, fixture_records

SKIP = shipped("title_skip")
MIN = 3
ORG = fixture_records(DEMO_B, "organization")[2]["name"]


class _People:
    def resolve(self, name: str) -> Resolved:
        return Resolved("unknown")


def topic(request, source, answer, head="", *, min_words=MIN):
    return title_for(
        request,
        source,
        {"topic": answer} if answer is not None else None,
        people=_People(),
        skip=SKIP,
        head=head,
        min_words=min_words,
    ).topic


def test_a_topic_under_the_minimum_gives_way_to_a_whole_first_line_of_the_input():
    head = f"Hi,\n\nCan {ORG} host the reading?\n\nThanks"
    assert topic({"origin": "input"}, {"trust": "untrusted"}, "Noted.", head) == f"Can {ORG} host the reading?"


def test_a_short_topic_beats_a_first_line_that_would_be_cut_off():
    head = "Jacket update: the approval of the back-cover copy is waiting on the designer's second pass"
    assert topic({"origin": "input"}, {"trust": "untrusted"}, "Jacket update", head) == "Jacket update"


def test_with_no_topic_and_a_first_line_too_long_to_show_whole_the_topic_is_empty():
    head = "We can host the reading at six in the evening if the stage is free by then."
    assert topic({"origin": "input"}, {"trust": "untrusted"}, None, head) == ""
    assert topic({"origin": "input"}, {"trust": "untrusted"}, "Noted.", head) == ""


def test_a_topic_of_enough_words_is_kept():
    assert (
        topic({"origin": "input"}, {"trust": "untrusted"}, "The reading time", "Hello\nSomething else")
        == "The reading time"
    )


def test_a_typed_note_falls_back_to_its_own_words():
    assert (
        topic({"origin": "pm", "note": "Move the launch reading to Dec 1"}, None, "Noted.")
        == "Move the launch reading to Dec 1"
    )


def test_a_watched_items_subject_is_the_sources_own_title_and_stays():
    source = {
        "trust": "untrusted",
        "watched": {"author": "A Sender", "source": "s", "key": "k"},
        "title": "Re: Paperback",
    }
    assert topic({"origin": "input"}, source, "Noted.", "x y z") == "Paperback"


def test_with_nothing_to_fall_back_to_a_topic_of_two_words_stays_and_a_bare_word_does_not():
    assert topic({"origin": "input"}, {"trust": "untrusted"}, "Noted today.", "") == "Noted today."
    assert topic({"origin": "input"}, {"trust": "untrusted"}, "Noted.", "") == ""


def test_the_minimum_is_a_setting():
    head = "Reading on Dec 1"
    assert topic({"origin": "input"}, {"trust": "untrusted"}, "Two words", head, min_words=2) == "Two words"
    assert topic({"origin": "input"}, {"trust": "untrusted"}, "Two words", head, min_words=3) == "Reading on Dec 1"


def test_work_the_app_started_is_titled_by_its_kind_and_what_it_is_about():
    request = {"origin": "schedule", "task": "follow-on"}
    title = title_for(request, None, None, people=_People(), skip=SKIP, subject="Print sync")
    assert (title.kind, title.task, title.subject, title.topic) == ("task", "follow-on", "Print sync", "")
    bare = title_for({"origin": "schedule"}, None, None, people=_People(), skip=SKIP)
    assert (bare.kind, bare.task, bare.subject) == ("task", None, "")


def test_what_work_the_app_started_is_about_comes_from_the_record_it_names_or_its_stage_entry():
    from types import SimpleNamespace

    from engine.titles import subject_of

    records = {
        ("action", "A-1"): SimpleNamespace(data={"text": "  Confirm   the seating plan "}),
        ("project", "P-1"): SimpleNamespace(data={"name": "Launch reading"}),
        ("person", "H-1"): SimpleNamespace(data={}),
    }

    class View:
        def get(self, kind, record_id):
            return records.get((kind, record_id))

    view = View()
    assert subject_of(view, {"about": {"kind": "action", "id": "A-1"}}) == "Confirm the seating plan"
    assert subject_of(view, {"stage_start": {"kind": "project", "record": "P-1", "stage": "x"}}) == "Launch reading"
    assert subject_of(view, {"about": {"kind": "person", "id": "H-1"}}) == ""
    assert subject_of(view, {"about": {"kind": "action", "id": "gone"}}) == ""
    assert subject_of(view, {}) == ""


class _Known:
    """Knows one person by name, saved with no address, whose record can no longer be shown."""

    def resolve(self, name: str) -> Resolved:
        return Resolved("ok", person="P-1") if name.split(" <")[0] == "Corner Shop" else Resolved("unknown")


def test_mail_from_a_known_name_keeps_the_sender_so_the_title_never_says_someone():
    """The person's path: some mail read "Email from someone" when the sender's name matched a person, because the
    title kept only the person's id."""
    head = "From: Corner Shop <orders@example.com>\nSubject: Your receipt\n\nThanks for your order."
    title = title_for({"origin": "input"}, {"trust": "untrusted"}, None, people=_Known(), skip=SKIP, head=head)
    assert title.person == "P-1" and title.sender == "Corner Shop"


def test_a_change_the_person_made_on_a_screen_is_titled_by_what_it_did_and_not_as_a_note():
    request = {"origin": "pm", "note": "Added the business"}
    title = title_for(request, None, {"summary": "Added the business"}, people=_People(), skip=SKIP)
    assert (title.kind, title.topic) == ("screen", "Added the business")
    typed = title_for(
        {"origin": "pm", "note": "Call them"}, None, {"summary": "Filed it."}, people=_People(), skip=SKIP
    )
    assert typed.kind == "note"


TOKEN = "unsubscribev1.CRmPiixPUgeERRMivQ2eWgYqdhj01q"


def test_a_machine_made_subject_is_never_a_title_for_mail_in_any_form():
    answer = "Unsubscribe request to a sender"
    watched = {"watched": {"author": "a@example.com"}, "title": TOKEN}
    assert topic({"origin": "input"}, watched, answer, "") == answer
    assert title_for({"origin": "input"}, watched, {"topic": answer}, people=_People(), skip=SKIP).topic == answer
    pasted = {"trust": "untrusted"}
    head = f"From: a@example.com\nSubject: Re: {TOKEN}\n\n"
    assert topic({"origin": "input"}, pasted, answer, head) == answer
    # With no topic from the assistant, the token is still not the title.
    assert topic({"origin": "input"}, pasted, None, head) == ""
    assert topic({"origin": "input"}, watched, None, TOKEN) == ""


def test_words_with_digits_are_still_a_subject():
    assert (
        topic({"origin": "input"}, {"trust": "untrusted"}, None, "Subject: Q3 plan v2 review\n\nx")
        == "Q3 plan v2 review"
    )


def test_a_title_gives_the_address_of_a_sender_nobody_known_has_and_never_takes_their_name_for_the_person(tmp_path):
    """Whoever writes chooses the name on it, so a colleague's name at another address isn't the colleague."""
    from engine.names import People
    from engine.storage import Store
    from engine.workspace import init_workspace

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    known = next(p for p in fixture_records(DEMO_B, "person") if (p.get("how_to_reach") or {}).get("email"))
    held = known["how_to_reach"]["email"]
    people = People(store, cfg)

    def titled(sender: str):
        source = {"trust": "untrusted", "title": "Paperback", "watched": {"author": sender, "source": "s", "key": "k"}}
        found = title_for({"origin": "input"}, source, None, people=people, skip=SKIP, watched_kind="email")
        return found.person, found.sender, found.address

    stranger = "someone.else@example.net"
    assert titled(f"{known['full_name']} <{stranger}>") == (None, known["full_name"], stranger)
    assert titled(f"A Stranger <{stranger}>") == (None, "A Stranger", stranger)
    assert titled(f"{known['full_name']} <{held}>") == (known["id"], known["full_name"], None)
    assert titled(f"Any Name At All <{held}>") == (known["id"], "Any Name At All", None)
    store.close()


def test_what_the_person_asked_the_assistant_is_their_question_not_a_note_or_a_change_of_a_screen():
    asked = {"origin": "pm", "task": "ask", "note": "What is due on Friday?"}
    title = title_for(asked, None, {"summary": "What is due on Friday?"}, people=_People(), skip=SKIP, min_words=MIN)
    assert (title.kind, title.topic) == ("question", "What is due on Friday?")
    note = title_for({"origin": "pm", "note": "Friday is for proofs."}, None, None, people=_People(), skip=SKIP)
    assert note.kind == "note"


SAID = {"summary": "Set aside a password it had learned", "ops": []}


@pytest.mark.parametrize("origin", ["schedule", "input"])
def test_a_change_the_app_made_by_itself_is_titled_by_what_it_did_and_has_no_note_of_the_persons(origin):
    request = {"origin": origin, "task": "notes", "note": SAID["summary"]}
    made = title_for(request, None, SAID, people=_People(), skip=SKIP)
    assert (made.kind, made.topic) == ("own", SAID["summary"]) and persons_note(request, SAID) is None
    named = title_for(request, None, SAID | {"topic": "Cleared passwords"}, people=_People(), skip=SKIP)
    assert named.topic == "Cleared passwords"
    # A stage a rule moved has no note at all, and is named the same way.
    assert title_for({"origin": origin, "task": "notes"}, None, SAID, people=_People(), skip=SKIP).kind == "own"


def test_what_the_person_wrote_stays_their_note_and_the_assistants_work_stays_its_work():
    mine = {"origin": "pm", "task": "notes", "note": "Ring the printer"}
    assert persons_note(mine, SAID) == "Ring the printer" and title_for(
        mine, None, SAID, people=_People(), skip=SKIP
    ).kind in ("note", "screen")
    beside = {"origin": "input", "task": "read-image", "note": "The proof of the cover"}
    assert persons_note(beside, SAID) == "The proof of the cover"
    run = title_for({"origin": "schedule", "task": "notes"}, None, SAID | {"run": "RUN-1"}, people=_People(), skip=SKIP)
    assert run.kind == "task"
    assert persons_note({"origin": "schedule", "task": "delivery-arrival", "note": "A page's words"}, None) is None
