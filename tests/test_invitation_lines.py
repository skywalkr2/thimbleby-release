"""An invitation waiting for an answer is a line on Today that opens the entry's page (design 6.32, 7.7). The line is
worked out by rules from the calendar entry's own answer, and goes once the person has answered or an answer is drafted.
Names, ids and times come from the fixtures or are made up here."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from engine import invitation_lines
from engine.channels import FakeChannel
from engine.config.schema import WatchSource
from engine.today_queue import queue
from tests import test_meetings_people as base
from tests.test_act_draft_api import ACCOUNT, MAILBOX
from tests.test_act_draft_api import entry as saved_entry
from tests.test_act_draft_api import message as saved_message
from tests.test_meetings_people import _TEST, NOW, at, entry, person, update
from tests.test_publisher import api  # noqa: F401  (the API fixture)

env = base.env  # the meetings tests' workspace fixture
DAY_BEFORE = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)


def invitation(store, who: str, **more) -> str:
    organizer = {"name": who, "address": f"{who.split()[0].lower()}@example.com"}
    return entry(store, "Planning session", invitation=True, organizer=organizer, response="needs-action", **more)


def lines(env):
    ws, cfg, store = env
    return [x for x in queue(ws, store, cfg, NOW) if x.kind == "invitation"]


def test_an_unanswered_invitation_is_a_line_in_decide_that_names_the_entry_and_who_invited(env):
    _, cfg, store = env
    who = "Mira Fictional"
    found = invitation(store, who, start=at(days=2))
    (line,) = lines(env)
    assert (line.group, line.event, line.text, line.subject) == ("decide", found, "Planning session", who)
    assert line.at is not None and line.key == f"invitation:{found}"


def test_an_answered_called_off_past_or_far_off_invitation_has_no_line(env):
    _, cfg, store = env
    who = "Mira Fictional"
    for answer in ("accepted", "tentative", "declined"):
        update(store, "event", invitation(store, who, start=at(days=1)), {"response": answer})
    update(store, "event", invitation(store, who, start=at(days=1)), {"cancelled": True})
    invitation(store, who, start=at(days=-1))  # already begun
    invitation(store, who, start=at(days=cfg.steward.meetings.invitation_days_ahead + 1))
    entry(store, "Not an invitation", start=at(days=1), response="needs-action")
    assert lines(env) == []


def test_the_days_ahead_are_a_setting_and_zero_turns_the_line_off(env):
    _, cfg, store = env
    invitation(store, "Mira Fictional", start=at(days=5))
    cfg.steward.meetings.invitation_days_ahead = 4
    assert lines(env) == []
    cfg.steward.meetings.invitation_days_ahead = 6
    assert len(lines(env)) == 1
    cfg.steward.meetings.invitation_days_ahead = 0
    assert invitation_lines.waiting(env[2], cfg, NOW) == []


def test_a_drafted_answer_ends_the_line_until_it_is_taken_back(env):
    ws, cfg, store = env
    found = invitation(store, "Mira Fictional", start=at(days=1))
    assert len(lines(env)) == 1
    with store.transaction() as tx:
        act = tx.create(
            "act",
            {
                "channel": "copy",
                "status": "draft",
                "target": {"kind": "calendar", "action": "answer", "about": [found], "answer": "accepted"},
            },
            _TEST,
        ).id
    assert lines(env) == []
    update(store, "act", act, {"status": "withdrawn"})
    assert len(lines(env)) == 1


def test_the_soonest_invitation_comes_first(env):
    _, cfg, store = env
    later = invitation(store, "Mira Fictional", start=at(days=3))
    sooner = invitation(store, "Mira Fictional", start=at(days=1, hours=1))
    assert [x.event for x in invitation_lines.waiting(env[2], cfg, NOW)] == [sooner, later]
    assert NOW + timedelta(days=1) < invitation_lines.waiting(env[2], cfg, NOW)[0].start


def test_a_person_is_not_needed_to_name_the_organizer(env):
    _, cfg, store = env
    person(store, "Mira Fictional")
    entry(
        store,
        "Sync",
        start=at(days=1),
        invitation=True,
        response="needs-action",
        organizer={"address": "x@example.com"},
    )
    (line,) = lines(env)
    assert line.subject == "x@example.com"


# ---- a meeting that asks again (the answer is for the meeting as it was) --------------------------------------------


@pytest.fixture
def client(api):  # noqa: F811
    """The act tests' workspace, with a mailbox whose stand-in channel carries an answer."""
    api.cfg.watch.sources.append(WatchSource(id=MAILBOX, connector="mailbox", label="Work mail"))
    api.cfg.watch.acting.append(ACCOUNT)
    api.fake = FakeChannel(accounts=("mailbox",))
    api.store.plugins.core_channels["fake"] = api.fake.registration()
    api.store.plugins.core_channels.pop("mailbox")
    return api


def invited(client, **more) -> str:
    return saved_entry(client, saved_message(client, "invite"), response="needs-action", **{"sequence": 1, **more})


def answered(client, invite: str, answer: str = "accepted") -> str:
    made = client.post("/api/acts", json={"kind": "calendar", "action": "answer", "about": [invite], "answer": answer})
    assert made.status_code == 200, made.text
    return made.json()["id"]


def send(client, act: str):
    shown = client.get(f"/api/acts/{act}").json()
    keys = [r["key"] for r in shown["recipients"] if r["reasons"]]
    sent = client.post(f"/api/acts/{act}/send", json={"fingerprint": shown["fingerprint"], "acknowledged": keys})
    assert sent.status_code == 200, sent.text
    return sent


def asks(client) -> list[str]:
    return [x.event for x in invitation_lines.waiting(client.store, client.cfg, DAY_BEFORE)]


MOVED = {"start": "2026-11-02T14:00:00+00:00", "end": "2026-11-02T15:00:00+00:00", "sequence": 2}


@pytest.mark.parametrize("sent", [False, True], ids=["drafted", "sent"])
@pytest.mark.parametrize(
    "change",
    [MOVED, {k: v for k, v in MOVED.items() if k != "sequence"}, {"sequence": 2}],
    ids=["moved", "moved with no new number", "sent again"],
)
def test_a_meeting_that_moves_or_is_sent_again_after_an_answer_asks_again(client, change, sent):
    invite = invited(client)
    assert asks(client) == [invite]
    act = answered(client, invite)
    if sent:
        assert send(client, act).json()["status"] == "sent"
    assert asks(client) == []
    update(client.store, "event", invite, change)
    assert asks(client) == [invite]
    answered(client, invite, "declined")  # and an answer to the meeting as it is now ends the line again
    assert asks(client) == []


def test_a_change_that_is_neither_the_time_nor_the_revision_does_not_ask_again(client):
    """The last change is the same moment written with another offset."""
    invite = invited(client)
    answered(client, invite)
    update(client.store, "event", invite, {"title": "Planning session, room 4"})
    assert asks(client) == []
    update(client.store, "event", invite, {"start": "2026-11-02T10:00:00+01:00"})
    assert asks(client) == []


def test_an_invitation_whose_calendar_gives_no_revision_is_answered_once(client):
    invite = invited(client, sequence=None)
    answered(client, invite)
    assert asks(client) == []
    update(client.store, "event", invite, {"sequence": 0})  # a first revision is what an invitation without one is
    assert asks(client) == []


def test_an_answer_that_failed_does_not_end_the_line(client):
    invite = invited(client)
    act = answered(client, invite)
    client.fake.mode = "fail"
    assert send(client, act).json()["status"] == "failed"
    assert asks(client) == [invite]
    client.fake.mode = "succeed"
    assert send(client, act).json()["status"] == "sent"
    assert asks(client) == []


def test_a_yes_to_an_answer_for_the_meeting_as_it_is_now_ends_the_line(client):
    """The answer was drafted, then the meeting moved: the person sees the new time and says yes to it."""
    invite = invited(client)
    act = answered(client, invite)
    update(client.store, "event", invite, MOVED)
    assert asks(client) == [invite]
    assert send(client, act).json()["status"] == "sent"
    assert asks(client) == []


def test_a_meeting_called_off_after_an_answer_does_not_ask_again(client):
    invite = invited(client)
    answered(client, invite)
    update(client.store, "event", invite, {**MOVED, "cancelled": True})
    assert asks(client) == []
