"""A reply sent from here ends the to-do that asked for it (design 6.35): the person's path through the API, from the
line on Today to the yes and what each answer of the mail service leaves behind. Names and ids come from the fixtures;
every address is on example.com."""

from __future__ import annotations

from typing import Any

import pytest

from engine.applier import undo
from engine.publisher import Publisher
from engine.storage import WriteContext
from tests.test_act_draft_api import BODY, client, draft, message, to_person  # noqa: F401
from tests.test_publisher import api  # noqa: F401

_ENGINE = WriteContext(actor="engine", trust="trusted", op="test.reply-sent")
ASKS = "From: The Organizer <organizer@example.com>\nTo: pat@example.com\nSubject: The proofs\n\nDid they arrive?"


class Owes:
    """One message that asks for a reply, the to-do for it, and a drafted reply."""

    def __init__(self, client):  # noqa: F811
        self.api = client
        self.mail = message(client, text=ASKS)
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
