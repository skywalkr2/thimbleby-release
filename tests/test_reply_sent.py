"""A reply sent from here ends the to-do that asked for it (design 6.35): the person's path through the API, from the
line on Today to the yes and what each answer of the mail service leaves behind. Names and ids come from the fixtures;
every address is on example.com."""

from __future__ import annotations

from typing import Any

import pytest

from engine import add_todo, reply_sent
from engine.applier import undo
from engine.publisher import Publisher
from engine.storage import WriteContext
from tests.test_act_draft_api import BODY, client, draft, message, to_person  # noqa: F401
from tests.test_publisher import api  # noqa: F401

_ENGINE = WriteContext(actor="engine", trust="trusted", op="test.reply-sent")
ASKS = "From: The Organizer <api.recipient@example.com>\nTo: pat@example.com\nSubject: The proofs\n\nDid they arrive?"


class Owes:
    """One message that asks for a reply, the to-do for it, and a drafted reply."""

    def __init__(self, client, asks: str = ASKS):  # noqa: F811
        self.api = client
        self.mail = message(client, text=asks)
        self.todo = self.owes(self.mail)

    def owes(self, mail: str, **more: Any) -> str:
        fields = {"text": "Reply about the proofs", "owners": [{"person": self.api.cfg.workspace.user.person}]}
        fields |= {"reply_owed": True, "replies_to": mail, "reply": BODY["body"], "reply_reviewed": True}
        with self.api.store.transaction() as tx:
            return tx.create("action", {**fields, **more}, _ENGINE).id

    def drafted(self, action: str = "reply") -> str:
        made = draft(self.api, to_person(self.api, action=action), parts=BODY, in_reply_to=self.mail)
        assert made.status_code == 200, made.text
        return made.json()["id"]

    def says_yes(self, act: str) -> str:
        shown = self.api.get(f"/api/acts/{act}").json()
        yes = {"fingerprint": shown["fingerprint"], "acknowledged": [r["key"] for r in shown["recipients"]]}
        answer = self.api.post(f"/api/acts/{act}/send", json=yes)
        assert answer.status_code == 200, answer.text
        return answer.json()["status"]

    def service(self, **how: str) -> None:
        for name, value in how.items():
            setattr(self.api.fake, name, value)
        self.api.store.plugins.core_channels["fake"] = self.api.fake.registration()

    def status(self, todo: str | None = None) -> str:
        return self.api.store.read().get("action", todo or self.todo).data["status"]

    def on_today(self) -> bool:
        lines = self.api.get("/api/today/queue").json()
        return self.todo in [a for line in lines if line["kind"] == "reply" for a in line["actions"]]


@pytest.fixture
def owes(client):  # noqa: F811
    return Owes(client)


@pytest.mark.parametrize("action", ["reply", "reply_all"])
def test_the_line_goes_the_moment_its_reply_is_sent_and_undo_brings_it_back(owes, action):
    act = owes.drafted(action)
    assert owes.on_today() and owes.status() == "open"  # drafting it sends nothing
    assert owes.says_yes(act) == "sent"
    assert owes.status() == "done" and not owes.on_today()
    ended = owes.api.store.read().ledger(kind="action", record_id=owes.todo, fields=["status"])[-1]
    assert ended["actor"] == "pm"
    undo(owes.api.store, ended["changeset"])
    assert owes.status() == "open" and owes.api.get(f"/api/acts/{act}").json()["status"] == "sent"


def test_a_reply_that_did_not_go_out_leaves_the_line(owes):
    owes.service(mode="fail")
    assert owes.says_yes(owes.drafted()) == "failed"
    assert owes.status() == "open" and owes.on_today()


def test_a_reply_nobody_can_say_went_out_is_not_offered_again_until_the_person_says(owes):
    owes.service(mode="timeout_after_send", answer="unknown")
    act = owes.drafted()
    assert owes.says_yes(act) == "sending"
    assert owes.status() == "open" and not owes.on_today()
    Publisher(owes.api.store, owes.api.cfg).resume()
    assert owes.api.get(f"/api/acts/{act}").json()["status"] == "uncertain" and not owes.on_today()
    settled = owes.api.post(f"/api/acts/{act}/settle", json={"answer": "sent"}).json()
    assert settled["status"] == "sent" and owes.status() == "done"
    undo(owes.api.store, settled["changeset"])
    assert owes.status() == "open" and owes.api.get(f"/api/acts/{act}").json()["status"] == "uncertain"


def test_a_reply_found_to_have_gone_out_after_a_lost_answer_ends_it_too(owes):
    owes.service(mode="timeout_after_send")
    owes.says_yes(owes.drafted())
    Publisher(owes.api.store, owes.api.cfg).resume()
    assert owes.status() == "done"


def test_only_the_reply_to_that_message_ends_it(owes):
    other = owes.owes(message(owes.api, key="another"), text="Reply about the index")
    plain = owes.owes(owes.mail, text="Look for the proofs", reply_owed=False, reply=None, reply_reviewed=False)
    owes.says_yes(owes.drafted("forward"))
    assert owes.status() == "open"  # passing it on to somebody answers nobody
    owes.says_yes(owes.drafted())
    assert owes.status() == "done" and owes.status(other) == "open" and owes.status(plain) == "open"


# ---- what the message after sending says (S-3224) --------------------------------------------------------------------


def sent(owes, act: str) -> dict[str, Any]:
    shown = owes.api.get(f"/api/acts/{act}").json()
    yes = {"fingerprint": shown["fingerprint"], "acknowledged": [r["key"] for r in shown["recipients"]]}
    return owes.api.post(f"/api/acts/{act}/send", json=yes).json()


def test_the_answer_to_a_send_names_the_to_do_it_ended_with_the_change_undo_takes(owes):
    act = owes.drafted()
    answer = sent(owes, act)
    assert answer["replies"]["count"] == 1
    assert sent(owes, act)["replies"] == answer["replies"]  # a second press ends nothing more and says the same
    undo(owes.api.store, answer["replies"]["changeset"])
    assert owes.status() == "open" and owes.api.get(f"/api/acts/{act}").json()["status"] == "sent"


def test_two_to_dos_for_one_message_are_both_ended_and_counted(owes):
    second = owes.owes(owes.mail, text="Say which proofs came")
    answer = sent(owes, owes.drafted())
    assert answer["replies"]["count"] == 2 and owes.status() == owes.status(second) == "done"
    undo(owes.api.store, answer["replies"]["changeset"])
    assert owes.status() == owes.status(second) == "open"


def test_nothing_is_said_of_a_to_do_when_none_asked_for_the_reply(owes):
    with owes.api.store.transaction() as tx:
        cur = tx.get("action", owes.todo)
        tx.update("action", cur.id, {"status": "done"}, _ENGINE, read_version=cur.version)
    assert sent(owes, owes.drafted())["replies"] is None  # done before, by the person: sending ended nothing


def test_a_reply_still_on_its_way_says_the_to_do_is_done_once_it_has_gone(owes):
    owes.service(mode="timeout_after_send", answer="unknown")
    act = owes.drafted()
    answer = sent(owes, act)
    assert answer["status"] == "sending" and answer["replies"] == {"count": 1, "changeset": None}
    Publisher(owes.api.store, owes.api.cfg).resume()
    settled = owes.api.post(f"/api/acts/{act}/settle", json={"answer": "sent"}).json()
    assert settled["replies"] == {"count": 1, "changeset": settled["changeset"]}


def test_a_reply_that_did_not_go_out_says_nothing_of_the_to_do(owes):
    owes.service(mode="fail")
    assert sent(owes, owes.drafted())["replies"] is None


# ---- what a sent reply never ends, and a stop in between (S-3225) ----------------------------------------------------


def test_a_reply_sent_to_somebody_else_leaves_the_to_do_of_the_one_who_asked(client):  # noqa: F811
    owes = Owes(client, ASKS.replace("api.recipient@example.com", "osric.pell@example.com"))
    assert owes.says_yes(owes.drafted()) == "sent"
    assert owes.status() == "open" and owes.on_today()


def test_a_reply_joined_with_a_to_do_the_person_typed_leaves_that_to_do(owes):
    """The to-do they typed has more to it than the reply: it stays, and no longer offers the reply."""
    me = owes.api.cfg.workspace.user.person
    view = owes.api.store.read
    typed, _ = add_todo.add(owes.api.store, owes.api.cfg, text="Check the proofs against the index", owners=[me])
    versions = {
        "read_version": view().get("action", typed).version,
        "other_version": view().get("action", owes.todo).version,
    }
    merged = owes.api.post(f"/api/actions/{typed}/merge", json={"other": owes.todo, **versions})
    assert merged.status_code == 200, merged.text
    assert view().get("action", typed).data["reply_owed"]
    assert owes.says_yes(owes.drafted()) == "sent"
    kept = view().get("action", typed).data
    assert kept["status"] == "open" and not kept["reply_owed"] and kept["reply"] is None
    assert not [x for x in owes.api.get("/api/today/queue").json() if x["kind"] == "reply"]


def test_a_stop_between_sending_and_ending_is_caught_up_at_the_next_start(owes, monkeypatch):
    def stops(*_args: Any) -> None:
        raise RuntimeError("the app stopped")

    with monkeypatch.context() as patch:
        patch.setattr(reply_sent, "apply_as_person", stops)
        assert owes.says_yes(owes.drafted()) == "sent"  # what fails after it went out is not the sending's
    assert owes.status() == "open"
    assert reply_sent.catch_up(owes.api.store, owes.api.cfg) == 1 and owes.status() == "done"
    ended = owes.api.store.read().ledger(kind="action", record_id=owes.todo, fields=["status"])[-1]
    undo(owes.api.store, ended["changeset"])
    assert reply_sent.catch_up(owes.api.store, owes.api.cfg) == 0 and owes.status() == "open"  # theirs since
