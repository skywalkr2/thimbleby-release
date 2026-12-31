"""What a screen offers to do to a question is what the server takes: "Done" on a line about items that couldn't be read
puts it away, and a question something waits on is never offered a way out that is refused (S-3195)."""

from __future__ import annotations

import pytest

from tests.test_cite_places import app, make  # noqa: F401  (the fixture)

UNREAD = {"kind": "watch_unreadable", "source": "inbox", "items": [{"key": "m1", "reason": "the read was cut short"}]}
KINDS = {
    "plain": None,
    "unread": UNREAD,
    "term": {"kind": "term", "term": "TBR"},
    "whose": {"kind": "document_author", "name": "notes.pdf", "items": []},
    "watch": {"kind": "watch", "source": "inbox"},
    "copy": {"kind": "version", "source": "folder", "family": "plan", "files": ["a", "b"], "why": "both changed"},
}


def ask(app, kind: str) -> str:  # noqa: F811
    _, store, _, me = app
    given = {"to": me, "title": "Look at this one", "text": "One item couldn't be read.", "kind": "decision"}
    if KINDS[kind]:
        given["resolves"] = KINDS[kind]
    return make(store, "question", **given)


def test_done_puts_a_line_about_unread_items_away_and_undo_brings_it_back(app):  # noqa: F811
    client, store, _, _ = app
    q = ask(app, "unread")
    done = client.post(f"/api/questions/{q}/drop", json={"reason": "I have looked at it"})
    assert done.status_code == 200, done.text
    assert store.read().get("question", q).data["status"] == "dropped"
    lines = client.get("/api/today/queue")
    assert lines.status_code == 200 and q not in lines.text
    assert client.post(f"/api/changesets/{done.json()['changeset']}/undo", json={}).status_code == 200
    assert store.read().get("question", q).data["status"] == "open"


@pytest.mark.parametrize("kind", list(KINDS))
def test_every_way_out_a_page_offers_is_taken_and_every_other_is_refused_in_plain_words(app, kind):  # noqa: F811
    client, store, _, me = app
    other = make(store, "person", full_name="Maud Orrin")
    tries = {
        "reword": {"read_version": 1, "title": "Look at that one", "text": "It couldn't be read."},
        "reroute": {"to": other},
        "drop": {"reason": "Not needed"},
    }
    for way, body in tries.items():
        q = ask(app, kind)
        offered = client.get(f"/api/record-pages/{q}?kind=question").json()["may_change"]
        answer = client.post(f"/api/questions/{q}/{way}", json=body)
        assert (answer.status_code == 200) is (way in offered), (kind, way, offered, answer.text)
        if answer.status_code != 200:
            assert q not in answer.text, "no record number is said to the person"
