"""Several acts carried out one after another in the background (design 6.12, S-2410): the page isn't kept waiting,
follows how many are done, and nothing is lost or sent twice when the page or the app closes halfway. Built on the draft
tests' workspace and fake channel; a slow service is one the test holds until it says go."""

from __future__ import annotations

import imaplib
import threading

import pytest

from api import act_routes
from engine import act_run, route_words
from engine.act_run import ActRun
from engine.channels import ChannelFailed, ChannelSent, ChannelUndone
from engine.channels_mailbox import kept_open
from engine.publisher import Publisher
from tests.test_act_batch import pick, yes
from tests.test_act_draft_api import client  # noqa: F401  (the fixture)
from tests.test_mailbox_channel import ORIGINAL, channel, mailbox_act, servers  # noqa: F401
from tests.test_publisher import api  # noqa: F401  (the API fixture the client builds on)


class Held:
    """The fake channel, slow: each send waits until the test lets it go."""

    def __init__(self, fake):
        self.asked, self.go = threading.Semaphore(0), threading.Semaphore(0)
        plain = fake.send

        def slow(act, key, context=None):
            self.asked.release()
            assert self.go.acquire(timeout=20)
            return plain(act, key, context)

        fake.send = slow


def drafted(client, n=3):  # noqa: F811
    return client.post("/api/acts/batch", json={"action": "archive", "about": pick(client, n)}).json()


def progress(client, made):  # noqa: F811
    found = client.get("/api/acts/batch/progress", params={"act": [a["id"] for a in made["acts"]]})
    assert found.status_code == 200, found.text
    return found.json()


@pytest.fixture
def quick(client, monkeypatch):  # noqa: F811
    """The answer never waits for the acts, so a held service shows what a slow one does."""
    monkeypatch.setattr(ActRun, "wait", lambda self, seconds: None)
    return client


def finish(client):  # noqa: F811
    thread = client.app.state.worker.act_run.thread
    if thread is not None:
        thread.join(20)


def test_the_answer_comes_at_once_and_the_page_follows_how_many_are_done(quick):
    held = Held(quick.fake)
    made = drafted(quick)
    quick.store.plugins.core_channels["fake"] = quick.fake.registration()
    first = quick.post("/api/acts/batch/send", json=yes(quick, made)).json()
    assert (first["done"], first["finished"]) == (0, False) and all(r["waiting"] for r in first["results"])
    assert held.asked.acquire(timeout=20)
    held.go.release()
    assert held.asked.acquire(timeout=20)  # the second is on its way: the first is done
    now = progress(quick, made)
    assert now["done"] == 1 and [r["waiting"] for r in now["results"]] == [False, True, True]
    # a second click on the slow page sends nothing twice and says where each is
    again = quick.post("/api/acts/batch/send", json=yes(quick, made)).json()
    assert [(r["status"], r["reason"]) for r in again["results"]][0] == ("sent", None) and again["done"] == 1
    held.go.release(5)
    finish(quick)
    assert progress(quick, made)["finished"] and len(quick.fake.delivered) == 3


def test_closing_the_app_halfway_loses_nothing_and_sends_nothing_twice(quick):
    held = Held(quick.fake)
    made = drafted(quick)
    quick.store.plugins.core_channels["fake"] = quick.fake.registration()
    quick.post("/api/acts/batch/send", json=yes(quick, made))
    assert held.asked.acquire(timeout=20)
    run = quick.app.state.worker.act_run
    run.stop()
    held.go.release(9)
    finish(quick)
    assert len(quick.fake.delivered) == 1 and progress(quick, made)["done"] == 1
    after = ActRun(quick.store, quick.cfg, now=run.now, told=lambda: None)  # the app's next start
    after.carry_on()
    after.thread.join(20)
    assert progress(quick, made)["finished"]
    assert sorted(a.about[0].id for a, _ in quick.fake.delivered) == sorted(a["about"][0]["id"] for a in made["acts"])


def test_one_refused_when_its_turn_comes_says_why_once_and_the_rest_go_on(client, monkeypatch):  # noqa: F811
    made = drafted(client)
    refused = made["acts"][1]["id"]
    send = Publisher._send_claimed

    def turn(self, act_id):
        if act_id == refused:
            raise act_run.StoreError("Acting on this account is off.")
        return send(self, act_id)

    monkeypatch.setattr(Publisher, "_send_claimed", turn)
    done = client.post("/api/acts/batch/send", json=yes(client, made)).json()
    assert done["finished"] and [r["status"] for r in done["results"]] == ["sent", "approved", "sent"]
    assert done["results"][1]["reason"] == "Acting on this account is off."
    monkeypatch.undo()
    client.app.state.worker.act_run.carry_on()
    finish(client)
    assert len(client.fake.delivered) == 2  # never tried again by itself


@pytest.mark.parametrize("breaks", ["before", "no answer", "unreadable answer"])
def test_an_unexpected_error_on_one_says_why_on_it_and_never_holds_up_the_rest(client, monkeypatch, breaks):  # noqa: F811
    made = drafted(client)
    ids = [a["id"] for a in made["acts"]]
    odd = made["acts"][1]["about"][0]["id"]
    sends, tried = client.fake.send, []

    def send(act, key, context=None):
        tried.append(act.about[0].id)
        if act.about[0].id != odd:
            return sends(act, key, context)
        if breaks == "unreadable answer":
            return ChannelFailed("something new", "Oops.")
        raise RuntimeError("a fault in the channel")

    client.fake.send = send
    client.store.plugins.core_channels["fake"] = client.fake.registration()
    turn = Publisher._send_claimed

    def before(self, act_id):
        if act_id == ids[1]:
            raise RuntimeError("a fault before anything was asked")
        return turn(self, act_id)

    if breaks == "before":
        monkeypatch.setattr(Publisher, "_send_claimed", before)
    client.post("/api/acts/batch/send", json=yes(client, made))
    finish(client)
    done = progress(client, made)
    assert [r["status"] for r in done["results"]] == ["sent", "approved", "sent"] and done["finished"]
    why = done["results"][1]["reason"]
    assert why == route_words.said("routes.act_turn_failed" if breaks == "before" else "routes.act_turn_no_answer")
    assert "RuntimeError" not in why and "fault" not in why

    client.app.state.worker.act_run.carry_on()
    finish(client)
    assert len(client.fake.delivered) == 2 and tried.count(odd) == (0 if breaks == "before" else 1)


def test_one_whose_answer_was_unclear_is_asked_about_and_not_sent_again(client):  # noqa: F811
    made = drafted(client)
    last = made["acts"][2]["about"][0]["id"]
    sends = client.fake.send

    def send(act, key, context=None):
        if act.about[0].id == last:
            raise RuntimeError("a fault in the channel")
        return sends(act, key, context)

    client.fake.send = send
    client.store.plugins.core_channels["fake"] = client.fake.registration()
    client.post("/api/acts/batch/send", json=yes(client, made))
    finish(client)
    now = progress(client, made)
    # its turn is over: the page is told at once that nobody knows, and the two that went can be taken back
    assert now["finished"] and now["done"] == 3
    assert [(r["status"], r["waiting"], r["unclear"], r["undoable"]) for r in now["results"]] == [
        ("sent", False, False, True),
        ("sent", False, False, True),
        ("sending", False, True, False),
    ]
    assert now["results"][2]["reason"] is None  # nothing says it didn't go
    client.fake.send = sends
    client.store.plugins.core_channels["fake"] = client.fake.registration()
    Publisher(client.store, client.cfg).resume()  # the service says it never went
    client.app.state.worker.act_run.carry_on()
    finish(client)
    done = progress(client, made)
    assert done["finished"] and done["results"][2]["status"] == "approved" and done["results"][2]["reason"]
    assert not done["results"][2]["unclear"]  # now it is known that it never went
    assert len(client.fake.delivered) == 2


def test_an_answer_that_cant_be_read_holds_up_neither_the_rest_nor_the_asking(client):  # noqa: F811
    made = drafted(client)
    odd = made["acts"][1]["about"][0]["id"]
    sends = client.fake.send
    client.fake.send = lambda act, key, context=None: (
        ChannelSent(None) if act.about[0].id == odd else sends(act, key, context)
    )
    client.fake.status = lambda key, context=None: ChannelSent(None)
    client.store.plugins.core_channels["fake"] = client.fake.registration()
    client.post("/api/acts/batch/send", json=yes(client, made))
    finish(client)
    done = progress(client, made)
    assert [r["status"] for r in done["results"]] == ["sent", "uncertain", "sent"] and done["finished"]
    assert [r["unclear"] for r in done["results"]] == [False, True, False]
    # a second click on the slow page is told the same, never that it couldn't be approved
    again = client.post("/api/acts/batch/send", json=yes(client, made)).json()
    assert (again["results"][1]["unclear"], again["results"][1]["reason"]) == (True, None)


def test_taking_back_one_that_breaks_says_why_and_the_rest_come_back(client, monkeypatch):  # noqa: F811
    made = drafted(client)
    client.post("/api/acts/batch/send", json=yes(client, made))
    ids = [a["id"] for a in made["acts"]]
    undo = Publisher.undo

    def breaks(self, act_id):
        if act_id == ids[1]:
            raise RuntimeError("a fault")
        return undo(self, act_id)

    monkeypatch.setattr(Publisher, "undo", breaks)
    client.post("/api/acts/batch/undo", json={"acts": ids})
    finish(client)
    back = progress(client, made)
    assert [r["status"] for r in back["results"]] == ["undone", "sent", "undone"] and back["finished"]
    assert back["results"][1]["reason"] == route_words.said("routes.act_turn_back_failed")
    assert [r["unclear"] for r in back["results"]] == [False, True, False]


def test_taking_several_back_says_which_came_back_and_why_the_rest_did_not(client):  # noqa: F811
    made = drafted(client)
    client.post("/api/acts/batch/send", json=yes(client, made))
    finish(client)
    stuck = made["acts"][1]["about"][0]["id"]

    def undo(act, service_id, context=None):
        return ChannelFailed("refused", "It was moved.") if act.about[0].id == stuck else ChannelUndone()

    client.fake.undo = undo
    client.store.plugins.core_channels["fake"] = client.fake.registration()
    ids = [a["id"] for a in made["acts"]]
    client.post("/api/acts/batch/undo", json={"acts": ids})
    finish(client)
    back = progress(client, made)
    assert back["finished"]
    assert [(r["status"], r["reason"]) for r in back["results"]] == [
        ("undone", None),
        ("sent", "It was moved."),
        ("undone", None),
    ]
    assert not any(r["unclear"] for r in back["results"])  # the service said no: that is clear
    # asking again takes back only what is still there
    client.fake.undo = lambda act, service_id, context=None: ChannelUndone()
    client.store.plugins.core_channels["fake"] = client.fake.registration()
    client.post("/api/acts/batch/undo", json={"acts": ids})
    finish(client)
    again = progress(client, made)
    assert {r["status"] for r in again["results"]} == {"undone"}


def test_taking_one_back_without_a_clear_answer_is_said_as_not_certain(client):  # noqa: F811
    made = drafted(client)
    client.post("/api/acts/batch/send", json=yes(client, made))
    finish(client)
    lost = made["acts"][1]["about"][0]["id"]

    def undo(act, service_id, context=None):
        if act.about[0].id == lost:
            raise TimeoutError("no answer")
        return ChannelUndone()

    client.fake.undo = undo
    client.store.plugins.core_channels["fake"] = client.fake.registration()
    ids = [a["id"] for a in made["acts"]]
    client.post("/api/acts/batch/undo", json={"acts": ids})
    finish(client)
    back = progress(client, made)
    assert back["finished"]
    assert [(r["status"], r["unclear"]) for r in back["results"]] == [
        ("undone", False),
        ("sent", True),
        ("undone", False),
    ]
    # taken back on its own, it answers the same, and the list of what was sent carries it
    one = client.post(f"/api/acts/{ids[1]}/undo").json()
    assert one["status"] == "sent" and one["unclear"] and one["reason"]
    assert client.get(f"/api/acts/{ids[1]}").json()["undo_failure"]["unclear"]


def test_two_answers_to_the_same_yes_at_once_never_say_it_is_finished(quick, monkeypatch):  # noqa: F811
    """A double click: the other answer puts each act in line between this one's look and its own yes."""
    held = Held(quick.fake)
    made = drafted(quick)
    quick.store.plugins.core_channels["fake"] = quick.fake.registration()
    apply = act_routes.apply_as_person

    def both(*args):
        apply(*args)
        return apply(*args)

    monkeypatch.setattr(act_routes, "apply_as_person", both)
    now = quick.post("/api/acts/batch/send", json=yes(quick, made)).json()
    assert not now["finished"] and now["done"] == 0
    assert all(r["waiting"] and r["reason"] is None for r in now["results"])
    monkeypatch.undo()
    held.go.release(9)
    finish(quick)
    assert progress(quick, made)["finished"] and len(quick.fake.delivered) == 3  # nothing went twice

    monkeypatch.setattr(ActRun, "carry_on", lambda self: None)  # taking them back hasn't begun
    monkeypatch.setattr(act_routes, "apply_as_person", both)
    back = quick.post("/api/acts/batch/undo", json={"acts": [a["id"] for a in made["acts"]]}).json()
    assert not back["finished"] and all(r["waiting"] and r["reason"] is None for r in back["results"])


def test_a_second_yes_on_one_already_sent_answers_sent(client):  # noqa: F811
    act = drafted(client, 1)["acts"][0]
    body = {"fingerprint": act["fingerprint"], "acknowledged": []}
    assert client.post(f"/api/acts/{act['id']}/send", json=body).json()["status"] == "sent"
    again = client.post(f"/api/acts/{act['id']}/send", json=body)
    assert again.status_code == 200 and again.json()["status"] == "sent" and again.json()["reason"] is None
    assert len(client.fake.delivered) == 1
    other = client.post(f"/api/acts/{act['id']}/send", json={**body, "fingerprint": "another"})
    assert other.status_code == 409


def test_several_acts_on_one_account_share_one_context(client, monkeypatch):  # noqa: F811
    made = drafted(client)
    client.post("/api/acts/batch/send", json=yes(client, made))
    assert len({id(c) for c in client.fake.contexts}) == 1


def test_several_acts_on_one_mailbox_sign_in_once(servers):  # noqa: F811
    _, mail = servers
    mail.put("INBOX", ORIGINAL)
    found = channel()
    with kept_open():
        for _ in range(3):
            found.send(mailbox_act("mark_read"), "key")
    assert mail.logins == 1 and mail.commands.count(("logout",)) == 1
    found.send(mailbox_act("mark_read"), "key")
    assert mail.logins == 2


def test_a_kept_connection_the_server_dropped_is_opened_again(servers, monkeypatch):  # noqa: F811
    _, mail = servers
    mail.put("INBOX", ORIGINAL)
    found = channel()

    def dropped(self):
        raise imaplib.IMAP4.abort("socket error: EOF")

    with kept_open():
        found.send(mailbox_act("mark_read"), "key")
        monkeypatch.setattr(imaplib.IMAP4_SSL, "noop", dropped)
        assert found.send(mailbox_act("mark_read"), "key").service_id == ORIGINAL
    assert mail.logins == 2
