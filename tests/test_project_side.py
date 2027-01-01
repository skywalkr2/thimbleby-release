"""The side a project suggested from mail goes on (S-3206, design 6.18): what it names is looked at beside the mailbox,
and two that differ are one question with the sides as its answers, never a guess."""

from __future__ import annotations

import json

import pytest
import yaml
from fastapi.testclient import TestClient

from api.app import create_app
from engine import areas, held_ask, held_copies, next_steps, project_side, sides, today_queue
from engine.applier import decline_held, unrelease_held
from engine.config import load_config
from engine.names import People
from engine.storage import StoreError
from tests.test_mail_project import BOOK, MAUD, PM, Mail
from tests.test_sides import BUSINESS_ID, PERSONAL_ID

NAME = "The spring fair"
SAYS = "The spring fair needs a table and a banner."
OSRIC = "Osric Pell <osric@example.com>"
QUOTE = {"quote": "The spring fair"}
ADD = {"op": "project.add", "name": NAME, "evidence": QUOTE}


@pytest.fixture
def mail(tmp_path):
    made = Mail(tmp_path)
    yield made
    made.store.close()


def suggested(mail, *more, op=None, **said):
    """The suggested project of one message, held for the person: (the change's id, its outcome)."""
    request = mail.comes(**{"words": SAYS, "title": "The spring fair", "sender": OSRIC, **said})
    made = mail.answers(request, {**ADD, **(op or {})}, *more)
    assert made[0]["status"] == "held", made[0]
    view = mail.store.read()
    (change,) = [c for c in view.list("changeset") if c.data.get("request") == request]
    return change.id, made[0]


def asked(outcome):
    return (outcome.get("asks") or {}).get("sides")


def line_of(mail, change):
    lines = today_queue.queue(mail.ws, mail.store, mail.cfg, now=mail.at)
    return [x for x in lines if x.kind == "held" and x.changeset == change]


# ---- one side ----


def test_a_project_whose_mail_and_names_agree_goes_on_the_mailboxs_side(mail):
    change, waits = suggested(mail)
    assert asked(waits) is None
    project = next_steps.add_project(mail.store, mail.cfg, change, 0, ws=mail.ws, now=mail.at)
    view = mail.store.read()
    assert sides.side_of_project(view, mail.cfg, project) == PERSONAL_ID
    assert view.get("project", project).data["parent"] == PERSONAL_ID


def test_a_job_keeps_its_own_mail_and_asks_nothing(mail):
    """A job gives and gets nothing this way: a book named in its mail doesn't move a project off the job."""
    path = mail.ws.config_dir / "workspace.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["project"].pop("business", None)
    raw["project"]["sides"] = [{"project": BUSINESS_ID, "kind": "job"}]
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    mail.cfg = load_config(mail.ws.config_dir, env={})
    _, waits = suggested(mail, sender=MAUD)
    assert asked(waits) is None and waits["op"]["parent"] == PERSONAL_ID


# ---- two that differ ----

DIFFER = {
    "somebody of the business wrote": dict(sender=MAUD),
    "a project of the business is named": dict(words=f"{SAYS} It is for {BOOK}."),
}


@pytest.mark.parametrize("said", DIFFER.values(), ids=DIFFER.keys())
def test_names_that_say_another_side_than_the_mailbox_are_one_question(mail, said):
    change, waits = suggested(mail, **said)
    assert asked(waits) == [PERSONAL_ID, BUSINESS_ID] and not waits["op"].get("parent")
    (line,) = line_of(mail, change)
    assert line.held["ask"] == held_ask.PROJECT_SIDE
    assert [c["id"] for c in line.held["choices"]] == [PERSONAL_ID, BUSINESS_ID]


def test_somebody_named_in_the_work_under_it_counts_too(mail):
    todo = {"op": "action.add", "text": "Bring the banner", "owners": ["Maud Orrin"], "project": "$new:0"}
    _, waits = suggested(mail, {**todo, "evidence": {"quote": "a banner"}}, words=f"{SAYS} Maud Orrin has it.")
    assert asked(waits) == [PERSONAL_ID, BUSINESS_ID]


def test_the_question_says_the_projects_name_and_nothing_else_of_the_message(mail):
    change, waits = suggested(mail, words=f"{SAYS} It is for {BOOK}.")
    view = mail.store.read()
    said = held_ask.of_outcome(view, People(mail.store, mail.cfg), waits, cfg=mail.cfg)
    assert said["item"] == NAME and not said.get("quote")
    assert BOOK not in json.dumps(said)
    assert held_copies.key_of(waits) is None
    assert change


@pytest.mark.parametrize("side", [PERSONAL_ID, BUSINESS_ID])
def test_the_side_picked_is_where_it_goes_and_undo_asks_again(mail, side):
    change, _ = suggested(mail, sender=MAUD)
    project = next_steps.add_project(mail.store, mail.cfg, change, 0, ws=mail.ws, now=mail.at, side=side)
    view = mail.store.read()
    assert view.get("project", project).data["parent"] == side
    assert not line_of(mail, change)
    unrelease_held(mail.store, change, 0)
    assert mail.store.read().get("project", project) is None
    (line,) = line_of(mail, change)
    assert [c["id"] for c in line.held["choices"]] == [PERSONAL_ID, BUSINESS_ID]


@pytest.mark.parametrize("side", [None, "PRJ-9999", "own"], ids=["none", "not there", "not one of them"])
def test_a_yes_without_one_of_the_sides_adds_nothing(mail, side):
    change, _ = suggested(mail, sender=MAUD)
    before = len(mail.store.read().list("project"))
    with pytest.raises(StoreError, match=project_side.SAY_WHICH):
        next_steps.add_project(
            mail.store, mail.cfg, change, 0, ws=mail.ws, now=mail.at, side=mail.garden if side == "own" else side
        )
    assert len(mail.store.read().list("project")) == before
    assert len(line_of(mail, change)) == 1


def test_the_screens_get_the_sides_without_the_messages_words_and_send_the_one_picked(mail):
    change, _ = suggested(mail, words=f"{SAYS} It is for {BOOK}.")
    app = create_app(mail.ws, mail.cfg, "test-token-value", start_worker=False)
    with TestClient(app, headers={"Authorization": "Bearer test-token-value"}) as client:
        request = mail.store.read().get("changeset", change).data["request"]
        shown = client.get(f"/api/changes/{request}").json()["changeset"]["ops"][0]
        assert shown["held"]["ask"] == "project_side" and shown["evidence"] is None
        assert [c["id"] for c in shown["held"]["choices"]] == [PERSONAL_ID, BUSINESS_ID]
        url = f"/api/changesets/{change}/ops/0/release"
        refused = client.post(url, json={})
        assert refused.status_code == 409 and project_side.SAY_WHICH in refused.text
        assert client.post(url, json={"side": BUSINESS_ID}).status_code == 200
        named = next(p for p in client.get("/api/projects").json() if p["name"] == NAME)
        assert named["parent"] == BUSINESS_ID


def test_a_second_press_adds_no_second_project(mail):
    change, _ = suggested(mail, sender=MAUD)
    next_steps.add_project(mail.store, mail.cfg, change, 0, ws=mail.ws, now=mail.at, side=BUSINESS_ID)
    with pytest.raises(StoreError):
        next_steps.add_project(mail.store, mail.cfg, change, 0, ws=mail.ws, now=mail.at, side=PERSONAL_ID)
    assert [p.data["parent"] for p in mail.store.read().list("project") if p.data["name"] == NAME] == [BUSINESS_ID]


def test_not_a_project_is_still_an_answer(mail):
    change, _ = suggested(mail, sender=MAUD)
    decline_held(mail.store, change, 0)
    assert not line_of(mail, change)
    assert NAME not in {p.data["name"] for p in mail.store.read().list("project")}


# ---- what doesn't count ----


def test_a_name_on_a_strangers_address_and_quoted_words_point_nowhere(mail):
    _, waits = suggested(mail, sender="Maud Orrin <osric@example.com>")
    assert asked(waits) is None and waits["op"]["parent"] == PERSONAL_ID
    _, waits = suggested(mail, key="n2", words=f"{SAYS}\n\n> How is {BOOK} going?")
    assert asked(waits) is None and waits["op"]["parent"] == PERSONAL_ID


def test_one_the_assistant_put_inside_a_project_there_is_stays_there(mail):
    _, waits = suggested(mail, sender=MAUD, op={"parent": mail.garden})
    assert asked(waits) is None and waits["op"]["parent"] == mail.garden


# ---- work gathered under a name from what is filed under Personal ----


def offered(mail, *owners):
    """An area offered from two to-dos under Personal, whose owners are these."""
    with mail.store.transaction() as tx:
        ids = [
            tx.create(
                "action",
                {"text": f"Fair errand {n}", "owners": [{"person": who}], "project": PERSONAL_ID, "status": "open"},
                PM,
            ).id
            for n, who in enumerate(owners)
        ]
        items = [{"kind": "action", "id": i} for i in ids]
        offer = tx.create(
            "area_offer", {"name": NAME, "why": "Both are for the fair.", "items": items, "offered_at": mail.at}, PM
        ).id
    return offer, ids


def area_line(mail):
    (line,) = [x for x in today_queue.queue(mail.ws, mail.store, mail.cfg, now=mail.at) if x.kind == "area"]
    return line


def test_an_area_whose_items_are_all_my_own_starts_under_personal(mail):
    me = mail.cfg.workspace.user.person
    offer, _ = offered(mail, me, me)
    assert area_line(mail).choices == []
    kept = areas.keep(mail.store, mail.cfg, offer)
    assert mail.store.read().get("project", kept.project).data["parent"] == PERSONAL_ID


def test_an_area_with_somebody_of_the_business_in_it_asks_which_side_and_starts_there(mail):
    offer, ids = offered(mail, mail.cfg.workspace.user.person, mail.maud)
    assert area_line(mail).choices == [PERSONAL_ID, BUSINESS_ID]
    with pytest.raises(StoreError, match=project_side.SAY_WHICH):
        areas.keep(mail.store, mail.cfg, offer)
    assert area_line(mail).choices == [PERSONAL_ID, BUSINESS_ID]
    kept = areas.keep(mail.store, mail.cfg, offer, side=BUSINESS_ID)
    view = mail.store.read()
    started = view.get("project", kept.project).data
    assert started["parent"] == BUSINESS_ID and not started.get("area")
    assert {view.get("action", i).data["project"] for i in ids} == {kept.project}
