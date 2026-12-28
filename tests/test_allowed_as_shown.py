"""One yes for another side's information covers only the message it stands under, as the person saw it (design 7.5),
and a reminder names only what went out on its own side. Names and ids come from the fixtures."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine.applier import undo
from engine.followups import mark_sent, sections, sections_by_side
from engine.storage import Store
from tests import trust_fixture
from tests.test_followups_by_side import BUSINESS_ID, NOW, PERSONAL_ID, WHO, mine, two_sides
from tests.test_followups_by_side import base as base
from tests.test_followups_by_side import side_env as side_env
from tests.test_integrity_5b import change, sent_question
from tests.test_nudge_left_out import _stamp, close_question

four, env = trust_fixture.four, trust_fixture.env


class FollowUps:
    """The Follow-ups screen's requests for one person on one side."""

    def __init__(self, f) -> None:
        self.f = f
        self.person = f.held["biza"].person
        f.store.close()
        self.client = TestClient(create_app(f.ws, f.cfg, "t", start_worker=False))
        self.client.headers["Authorization"] = "Bearer t"
        self.url = f.cfg.server.base_path.rstrip("/") + "/api/followups"

    def row(self) -> dict:
        found = self.client.get(self.url).json()
        return next(x for x in found if x["person"] == self.person and x["side"] == self.f.ids["biza"])

    def allow(self, row: dict, message: str, **more):
        listed = set(row["nudge"]["question_ids"]) if row["nudge"] else set()
        shown = [
            q for q in row["questions"] if (q["id"] in listed if message == "follow_up" else q["status"] == "open")
        ]
        body = {
            "allow": True,
            "message": message,
            "questions": [{"id": q["id"], "version": q["version"]} for q in shown],
            "scope": {"side": self.f.ids["biza"]},
        }
        return self.client.post(f"{self.url}/{self.person}/allow-sides", json={**body, **more})


def both_held_back(f) -> FollowUps:
    """A new message that uses one side's information, and a reminder whose allowed question was reworded since."""
    person = f.held["biza"].person
    asked = sent_question(f, person)
    change(f, "question", asked, title="Did the date change?")
    new = sent_question(f, person, added="bizb", status="open", sent_at=None)
    change(f, "question", new, title="New question?")
    screen = FollowUps(f)
    row = screen.row()
    assert row["withheld"] and row["nudge"]["withheld"]
    return screen


def test_allowing_the_new_message_leaves_the_reminder_held_back(four):
    screen = both_held_back(four)
    assert screen.allow(screen.row(), "first").status_code == 200
    after = screen.row()
    assert after["message"] and not after["withheld"]
    assert after["nudge"]["withheld"] and not after["nudge"]["text"] and after["nudge"]["uses_sides"]


def test_allowing_the_reminder_leaves_the_new_message_held_back(four):
    screen = both_held_back(four)
    assert screen.allow(screen.row(), "follow_up").status_code == 200
    after = screen.row()
    assert after["nudge"]["text"] and not after["nudge"]["withheld"]
    assert after["withheld"] and not after["message"] and after["uses_sides"]


@pytest.mark.parametrize(
    "fields",
    [
        lambda f: {"title": "Replacement wording?"},
        lambda f: {"title": "Replacement wording?", "added_sides": [f.ids["job"]]},
        lambda f: {"added_sides": [f.ids["bizb"], f.ids["job"]]},
    ],
    ids=["words", "words and side", "one more side"],
)
def test_a_yes_to_a_message_that_changed_since_allows_nothing(four, fields):
    f = four
    q = sent_question(f, f.held["biza"].person, added="bizb", status="open", sent_at=None)
    change(f, "question", q, title="First wording?")
    screen = FollowUps(f)
    shown = screen.row()
    other = Store(f.ws.db_path, cfg=f.cfg)
    try:
        with other.transaction() as tx:
            tx.update("question", q, fields(f), trust_fixture._T, read_version=tx.get("question", q).version)
        refused = screen.allow(shown, "first")
        assert refused.status_code == 409 and refused.headers["X-Cockpit-Needs"] == "look-again"
        assert screen.row()["withheld"] and not screen.row()["message"]
        # On what is shown now the same yes counts, and taking its change back holds the message back again.
        allowed = screen.allow(screen.row(), "first")
        assert allowed.status_code == 200 and screen.row()["message"]
        assert undo(other, allowed.json()["changeset"]).restored
        assert screen.row()["withheld"]
    finally:
        other.close()


def test_a_yes_to_a_message_that_holds_one_more_question_now_allows_nothing(four):
    f = four
    person = f.held["biza"].person
    first = sent_question(f, person, added="bizb", status="open", sent_at=None)
    change(f, "question", first, title="First wording?")
    screen = FollowUps(f)
    shown = screen.row()
    f.store = Store(f.ws.db_path, cfg=f.cfg)
    try:
        sent_question(f, person, added="job", status="open", sent_at=None, title="A later question?")
    finally:
        f.store.close()
    assert screen.allow(shown, "first").status_code == 409
    assert screen.row()["withheld"]


def test_a_yes_that_names_no_message_or_no_questions_allows_nothing(four):
    screen = both_held_back(four)
    url = f"{screen.url}/{screen.person}/allow-sides"
    assert screen.client.post(url, json={"allow": True, "scope": {"side": four.ids["biza"]}}).status_code == 422
    assert screen.allow(screen.row(), "first", questions=[]).status_code == 409
    after = screen.row()
    assert after["withheld"] and after["nudge"]["withheld"]


def test_taking_a_yes_back_reaches_only_its_own_message(four):
    screen = both_held_back(four)
    assert screen.allow(screen.row(), "first").status_code == 200
    assert screen.allow(screen.row(), "follow_up").status_code == 200
    assert not screen.row()["withheld"] and not screen.row()["nudge"]["withheld"]
    assert screen.allow(screen.row(), "first", allow=False, questions=[]).status_code == 200
    after = screen.row()
    assert after["withheld"] and not after["nudge"]["withheld"]


# ---- what a reminder says it leaves out ----


def finish(store, action: str, when: datetime) -> None:
    rec = store.read().get("action", action)
    with store.transaction() as tx:
        tx.update("action", action, {"status": "done"}, trust_fixture._T, read_version=rec.version)
    _stamp(store, "action", action, when)


@pytest.mark.parametrize("settled", ["question", "action"])
@pytest.mark.parametrize("side,other", [(BUSINESS_ID, PERSONAL_ID), (PERSONAL_ID, BUSINESS_ID)])
def test_a_reminder_names_what_was_settled_on_its_own_side_only(side_env, settled, side, other):
    cfg, store, ids = two_sides(side_env)
    for each in (side, other):
        section = mine(sections_by_side(store, cfg, NOW.date()), each)
        mark_sent(store, cfg, WHO, sent_text=section.message, now=NOW, by_side=True, side=each)
    keys = {BUSINESS_ID: ("bq", "ba"), PERSONAL_ID: ("pq", "pa")}
    gone = ids[keys[other][settled == "action"]]
    if settled == "question":
        close_question(store, gone, "answered", NOW + timedelta(days=1))
    else:
        finish(store, gone, NOW + timedelta(days=1))
    later = (NOW + timedelta(days=14)).date()
    found = sections_by_side(store, cfg, later)
    assert mine(found, side).nudge.left_out == []
    assert [x.id for x in mine(found, other).nudge.left_out] == [gone]


@pytest.mark.parametrize("kept", [True, False])
def test_a_reminder_never_names_what_was_moved_to_its_side_after_it_went(side_env, kept):
    """Both sides' messages went out the same day. A private question filed under the business later was never in the
    business message, whether or not what went out was kept (A04)."""
    cfg, store, ids = two_sides(side_env)
    for side in (BUSINESS_ID, PERSONAL_ID):
        mark_sent(store, cfg, WHO, now=NOW, by_side=True, side=side)
    with store.transaction() as tx:
        for copy in [] if kept else tx.list("copy"):
            tx.delete("copy", copy.id, trust_fixture._T, read_version=copy.version)
        q = tx.get("question", ids["pq"])
        tx.update("question", q.id, {"projects": [BUSINESS_ID]}, trust_fixture._T, read_version=q.version)
    close_question(store, ids["pq"], "answered", NOW + timedelta(days=1))
    finish(store, ids["ba"], NOW + timedelta(days=1))
    business = mine(sections_by_side(store, cfg, (NOW + timedelta(days=15)).date()), BUSINESS_ID)
    assert [x.id for x in business.nudge.left_out] == [ids["ba"]]


@pytest.mark.parametrize("message", ["first", "follow_up"])
def test_a_question_that_comes_in_as_the_yes_is_written_is_not_allowed_with_it(four, monkeypatch, message):
    """The list is looked at again in the write itself, so nothing that came in between is freed, and nothing is half
    done (A03)."""
    from engine import applier

    screen = both_held_back(four)
    before, real = screen.row(), applier.apply_as_person

    def then_another(store, cfg, *args, **kwargs):
        with store.transaction() as tx:
            sent = {} if message == "first" else {"status": "sent", "sent_at": "2026-10-01T09:00:00+00:00"}
            new = {"to": screen.person, "title": "One more?", "projects": [four.ids["biza"]], **sent}
            tx.create("question", new, trust_fixture._T)
        return real(store, cfg, *args, **kwargs)

    monkeypatch.setattr(applier, "apply_as_person", then_another)
    reply = screen.allow(before, message)
    assert reply.status_code == 409 and "changed" in reply.json()["detail"]
    after = screen.row()
    assert after["withheld"] and after["nudge"]["withheld"]
    # Looked at again, the same yes stands.
    monkeypatch.setattr(applier, "apply_as_person", real)
    assert screen.allow(after, message).status_code == 200


def test_what_is_on_no_side_is_named_in_no_sides_reminder(side_env):
    cfg, store, ids = two_sides(side_env)
    with store.transaction() as tx:
        loose = tx.create("question", {"to": WHO, "title": "A loose question"}, trust_fixture._T).id
    for each in (BUSINESS_ID, None):
        section = mine(sections_by_side(store, cfg, NOW.date()), each)
        mark_sent(store, cfg, WHO, sent_text=section.message, now=NOW, by_side=True, side=each)
    close_question(store, loose, "answered", NOW + timedelta(days=1))
    later = (NOW + timedelta(days=14)).date()
    assert mine(sections_by_side(store, cfg, later), BUSINESS_ID).nudge.left_out == []
    # Across sides, one reminder follows everything that went out that day.
    (whole,) = [s for s in sections(store, cfg, later) if s.person == WHO]
    assert [x.id for x in whole.nudge.left_out] == [loose]
