"""A sentence of the assistant's names a record by its title, never by its number (design 7.0): on the list, in the
change and in Handled, with what the screen needs to link it. A number of the message's own words is never touched, and
one that names nothing the person has any more is said in plain words. Everything here is made up."""

from __future__ import annotations

import pytest

from engine.id_words import prefixes
from engine.said_records import said
from engine.storage import WriteContext
from tests.test_handled_work import app, make_result, make_source  # noqa: F401

_CTX = WriteContext(actor="engine", trust="trusted", op="test.said_records")
PLUMBER = "Call the plumber about the leak"


def make_todo(store, text: str = PLUMBER, **fields) -> str:
    with store.transaction() as tx:
        return tx.create("action", {"text": text, "status": "open", "owners": [{"person": "PER-1"}], **fields}, _CTX).id


def read(store, text: str, *own: str) -> str:
    return said(text, store.read(), prefixes(store.plugins.records), own=lambda: own).text


def test_a_number_is_the_records_title_and_what_stands_beside_it_already_is_not_said_twice(app):  # noqa: F811
    _, _, store, _, _ = app
    todo = make_todo(store)
    assert read(store, f"Nothing was closed: the answers owed to you in {todo} are still out.") == (
        f"Nothing was closed: the answers owed to you in “{PLUMBER}” are still out."
    )
    for written in (
        f"Moved “{PLUMBER}” ({todo}) to Tuesday.",
        f"Moved “{PLUMBER}” {todo} to Tuesday.",
        f"Moved {todo}: “{PLUMBER}” to Tuesday.",
        f"Moved “{PLUMBER}”, {todo}, to Tuesday.",
    ):
        assert read(store, written) == f"Moved “{PLUMBER}” to Tuesday."
    other = make_todo(store, "Order the tiles")
    assert read(store, f"Two are late ({todo}, {other}).") == f"Two are late (“{PLUMBER}”, “Order the tiles”)."


def test_a_number_that_names_nothing_any_more_is_left_out_in_plain_words(app):  # noqa: F811
    _, _, store, _, _ = app
    assert read(store, "Nothing changed in ACT-904.") == "Nothing changed in a to-do that is gone."
    assert read(store, "The to-do ACT-904 was not reopened.") == "The to-do that is gone was not reopened."
    assert read(store, "ACT-904 was not reopened.") == "A to-do that is gone was not reopened."


@pytest.mark.parametrize("number", ["REQ-88", "INV-3", "CS-142", "ACT-904"])
def test_a_number_of_the_messages_own_words_is_never_touched(app, number):  # noqa: F811
    _, _, store, _, _ = app
    message = f"Your ticket {number} is ready to collect."
    assert (
        read(store, f"Recorded that ticket {number} is ready.", message) == f"Recorded that ticket {number} is ready."
    )


def test_a_ticket_with_the_same_number_as_a_to_do_stays_the_tickets(app):  # noqa: F811
    ws, _, store, client, base = app
    todo = make_todo(store)
    source = make_source(ws, store, key="t", text=f"Your ticket {todo} is ready to collect.")
    make_result(store, source, summary=f"Recorded that ticket {todo} is ready.")
    [row] = [r for d in client.get(f"{base}/handled/work").json()["days"] for r in d["items"]]
    assert row["sentence"] == f"Recorded that ticket {todo} is ready." and row["named"] == []


def test_the_list_the_change_and_handled_say_the_title_and_what_it_links_to(app):  # noqa: F811
    ws, cfg, store, client, base = app
    from engine import sides

    personal = sides.personal_project(store.read(), cfg)
    todo = make_todo(store, project=personal)
    request, _ = make_result(store, make_source(ws, store, key="a"), summary=f"Nothing was closed in {todo}.")
    expected = f"Nothing was closed in “{PLUMBER}”."
    [row] = [r for d in client.get(f"{base}/handled/work").json()["days"] for r in d["items"]]
    listed = next(c for c in client.get(f"{base}/changes").json() if c["id"] == request)["changeset"]
    opened = client.get(f"{base}/changes/{request}").json()["changeset"]
    assert {row["sentence"], listed["summary"], opened["summary"]} == {expected}
    for shown in (row, listed, opened):
        [one] = shown["named"]
        assert (one["words"], one["kind"], one["id"], one["side"]) == (f"“{PLUMBER}”", "action", todo, personal)
        assert one["instead"] == "a to-do on another side"
    found = client.get(f"{base}/handled/work", params={"q": "plumber"}).json()["days"]
    assert found, "the list is searched by the words it shows"
