"""A question to a person carries its sides like an act (design 6.12, 6.18): a question a run makes keeps its request's
provenance, and the Follow-ups message that holds it names any side other than the question's own, withholds the copy
and refuses to mark it sent until the person ticks, in the approval card's words; a same-side question copies as before
and a change to a question voids its tick. Tokens and ids come from `tests/trust_fixture.py`."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import apply_as_person, release, undo
from engine.dispatcher import process
from engine.storage import Store
from tests import trust_fixture as shared
from tests.conftest import DEMO_B, fixture_records
from tests.followup_copy import copy_of
from tests.trust_fixture import TOKENS, make

base, env, four = shared.base, shared.env, shared.four

NOW = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)
TOKEN = "t"
LINK = fixture_records(DEMO_B, "project")[0]["links"][0]


@pytest.fixture(autouse=True)
def _no_responder():
    yield
    set_responder(None)


def ask_a_question(four, *, cross: bool) -> str:
    """A run asks the job's colleague a question, in words that repeat every side token its packet held. With `cross`
    the run was an Ask on the job about a business item, so a business side is shown to it as well."""
    request = make(
        four.store,
        "request",
        task="ask",
        note="Ask my colleague about the week.",
        side=four.ids["job"],
        origin="pm",
        state="queued",
        created_at=NOW.isoformat(),
        **({"about": {"kind": "action", "id": four.held["biza"].action}} if cross else {}),
    )

    def respond(task) -> str:
        seen = task.stable + "\n" + task.request
        words = " ".join(t for t in TOKENS.values() if t in seen)
        op = {
            "op": "question.add",
            "to": four.held["job"].person,
            "title": "How was the week?",
            "text": words,
            "project": four.ids["job"],
            "links": [LINK],
            "would_change": {"what": "setting", "setting": "ui.today.stale_after_days"},
            "matters_for": "The date the file goes out",
        }
        return json.dumps({"summary": "Asked.", "ops": [op]})

    set_responder(respond)
    cs = process(four.ws, four.store, four.cfg, Router(four.cfg, four.store, env={}), request, now=NOW)
    set_responder(None)
    if four.store.read().get("changeset", cs).data["ops"][0]["status"] == "held":
        release(four.store, four.cfg, cs, 0)
    (made,) = [q.id for q in four.store.read().list("question") if q.data["title"] == "How was the week?"]
    return made


class Screen:
    def __init__(self, four) -> None:
        self.four = four
        four.store.close()
        self.client = TestClient(create_app(four.ws, four.cfg, TOKEN, start_worker=False))
        self.client.headers["Authorization"] = f"Bearer {TOKEN}"
        self.api = four.cfg.server.base_path.rstrip("/") + "/api"
        self.person = four.held["job"].person

    def section(self) -> dict:
        found = [s for s in self.client.get(f"{self.api}/followups").json() if s["person"] == self.person]
        return found[0]

    def mark_sent(self):
        """Marked sent as the screen does after copying the message as it stands."""
        return self.client.post(
            f"{self.api}/followups/{self.person}/mark-sent", json={"text": None, "held": copy_of(self.section())}
        )

    def allow(self, allow: bool = True):
        """The tick on the first message, as the screen sends it: with the questions the message shows."""
        shown = [{"id": q["id"], "version": q["version"]} for q in self.section()["questions"] if q["status"] == "open"]
        body = {"allow": allow, "message": "first", "questions": shown}
        return self.client.post(f"{self.api}/followups/{self.person}/allow-sides", json=body)

    def store(self) -> Store:
        return Store(self.four.ws.db_path, cfg=self.four.cfg)


def test_a_question_a_run_makes_keeps_its_runs_provenance_and_its_added_sides(four):
    made = ask_a_question(four, cross=True)
    data = four.store.read().get("question", made).data
    request = four.store.read().list("request")[-1].data
    assert data["provenance"] == request["provenance"]
    assert data["added_sides"] and four.ids["biza"] in data["added_sides"] and data["sides_allowed"] is None


def test_a_question_with_a_business_sides_content_cannot_be_copied_or_marked_sent_without_the_tick(four):
    made = ask_a_question(four, cross=True)
    from engine import sides

    names = sides.side_names(four.store.read(), four.cfg)
    screen = Screen(four)
    section = screen.section()
    assert section["message"] == "" and "This uses information from" in section["withheld"]
    assert names[four.ids["biza"]] in section["withheld"]
    assert [x["id"] for x in section["uses_sides"]] == [four.ids["biza"]]
    refused = screen.mark_sent()
    assert refused.status_code == 409 and "This uses information from" in refused.json()["detail"]
    store = screen.store()
    try:
        assert store.read().get("question", made).data["status"] == "open"
    finally:
        store.close()
    done = screen.allow()
    assert done.status_code == 200 and done.json()["changeset"]
    after = screen.section()
    assert after["withheld"] is None and "How was the week?" in after["message"] and after["uses_sides"] == []
    assert screen.mark_sent().status_code == 200


def test_the_tick_is_undone_with_its_change_and_a_change_to_the_question_voids_it(four):
    made = ask_a_question(four, cross=True)
    screen = Screen(four)
    cs = screen.allow().json()["changeset"]
    assert screen.section()["withheld"] is None
    store = screen.store()
    try:
        assert undo(store, cs).restored
    finally:
        store.close()
    assert screen.section()["withheld"]
    screen.allow()
    assert screen.section()["withheld"] is None
    store = screen.store()
    try:
        op = {"op": "question.update", "id": made, "title": "How did the week go?"}
        apply_as_person(store, four.cfg, [op], "Reworded")
    finally:
        store.close()
    assert screen.section()["withheld"]  # the tick covered the words as they were


def test_a_same_side_question_copies_as_before(four):
    ask_a_question(four, cross=False)
    screen = Screen(four)
    section = screen.section()
    assert section["withheld"] is None and "How was the week?" in section["message"] and section["uses_sides"] == []
    assert screen.allow().status_code == 409  # nothing to allow
    assert screen.mark_sent().status_code == 200


def test_the_assistant_cannot_allow_sides_for_the_person(four):
    made = ask_a_question(four, cross=True)
    from engine.applier import Context, Inputs, check
    from engine.names import People
    from engine.ops import CHANGESET

    op = {"op": "question.allow_sides", "id": made, "sides": [four.ids["biza"]], "unknown": False}
    ctx = Context(
        four.store,
        four.cfg,
        People(four.store, four.cfg),
        tuple(four.store.plugins.ops),
        Inputs("REQ-1", None, "", "", "trusted"),
    )
    changeset = CHANGESET.validate_python({"summary": "x", "ops": [op]}, context={"op_models": four.store.plugins.ops})
    assert {p.check for p in check(changeset, ctx) if p.severity == "refuse"} == {"person-only"}
