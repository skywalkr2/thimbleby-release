"""What a screen offers to do to a question is what the server takes: "Done" on a line about items that couldn't be read
puts it away, and a question something waits on is never offered a way out that is refused (S-3195)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine import endings, watch, who_is
from tests.test_cite_places import app, make  # noqa: F401  (the fixture)
from tests.test_older_news import Mailbox, asks
from tests.test_set_aside import NOW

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


# ---- what a message says never puts the line away (S-3219) ----

MAIL = "I have sent the message again, so you can disregard the first one. All done."
QUOTE = "you can disregard the first one"
WAYS = {
    "drops it": {"op": "question.drop", "reason": "It was sent again."},
    "drops it as a project's end": {"op": "question.drop", "reason": endings.PROJECT_ENDED},
    "answers it": {"op": "question.done", "answer": "You can disregard the first one, it was sent again."},
}


@pytest.fixture
def box(tmp_path):
    made = Mailbox(tmp_path)
    yield made
    made.store.close()


@pytest.mark.parametrize("sender", ["zed@somewhere.example.net", "dana@printer.example.com"])
@pytest.mark.parametrize("way", list(WAYS))
def test_no_message_takes_the_line_about_an_unread_item_off_the_list(box, way, sender):
    unread = [SimpleNamespace(key="m1", reason="the read was cut short")]
    watch._tell_unreadable(box.store, box.cfg, box.cfg.watch.sources[0], unread, NOW)
    (q,) = [
        r.id for r in box.store.read().list("question") if (r.data.get("resolves") or {}).get("kind") == UNREAD["kind"]
    ]
    (step,) = box.reads("k1", 5, MAIL, asks(QUOTE, id=q, **WAYS[way]), sender=sender)
    assert step["status"] == "refused", step
    assert box.get(q, "question")["status"] == "open"
    assert who_is.may_change(box.store.read(), box.store.read().get("question", q)) == ["drop"], "the person's Done"


def test_a_question_about_a_name_nobody_waits_for_is_still_dropped_by_what_a_message_says(box):
    q = make(box.store, "question", to=box.me, title="Who is Ana?", text="A to-do names her.", kind="decision",
             status="open", resolves={"kind": "owner", "action": "ACT-9999"})  # fmt: skip
    (step,) = box.reads("k1", 5, MAIL, asks(QUOTE, id=q, **WAYS["drops it"]))
    assert step["status"] != "refused", step
