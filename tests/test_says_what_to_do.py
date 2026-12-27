"""What tells the assistant to do something stands with how things are handled, never under the facts it knows (design
7.18): `plain_wording.says_what_to_do` reads the wording, and a lesson about which mail is work says so by itself."""

from __future__ import annotations

import pytest

from engine.plain_wording import says_what_to_do
from tests.test_knowledge_records import _TEST
from tests.test_learning_on_its_own import app  # noqa: F401

DOES = [
    "When a message like this comes in, make a to-do for it, not only a record of the facts.",
    "When a supplier writes about a late delivery, ask for the new date in the same reply.",
    "Alerts like this about the website are work.",
    "Orders from this shop are receipts, not work.",
    "Offers from this sender aren't work.",
    "Never put the price in the title.",
    "Proofs must be signed before they go out.",
    "Print the proofs before the meeting.",
    "Wenn ein Lieferant schreibt, frage nach dem Datum.",
]
IS_SO = [
    "Release dates come from the schedule.",
    "Mail from the print shop is about proofs.",
    "Print files go to the printer on Mondays.",
    "Call sheets are ready the day before.",
    "The shop is always closed on Mondays.",
    "The old scanner does not work on Fridays.",
    "Wren is at work until six.",
    "Die Druckerei hat montags zu.",
]


@pytest.mark.parametrize("text", DOES)
def test_a_line_that_says_what_to_do_is_told_from_a_fact(text):
    assert says_what_to_do(text)


@pytest.mark.parametrize("text", IS_SO)
def test_a_line_that_only_says_what_is_so_is_a_fact(text):
    assert not says_what_to_do(text)


def test_a_lesson_says_whether_it_is_about_handling(app):  # noqa: F811
    client, store, _ = app
    at = "2026-10-01T09:00:00Z"
    base = {"origin": "input", "trust": "untrusted", "learned_at": at, "kept_at": at, "status": "active"}
    base["activated"] = "input"
    with store.transaction() as tx:
        for text, more in ((DOES[0], {}), (IS_SO[0], {}), (IS_SO[1], {"mail": {"sender": "pat@example.com"}})):
            tx.create("lesson", {**base, "text": text, **more}, _TEST)
    listed = {e["text"]: e["handling"] for e in client.get("/api/knowledge", params={"kind": "lesson"}).json()}
    assert listed == {DOES[0]: True, IS_SO[0]: False, IS_SO[1]: True}
