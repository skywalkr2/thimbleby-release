"""An answer kept through a stop is judged by what the assistant had read when it gave it (S-2878, design 6.14): an
edit the person made meanwhile, before or after the app closed, is never written over."""

from __future__ import annotations

import json

import pytest

from engine import dispatcher
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import apply_as_person
from engine.intake import hand_in
from engine.storage import Store
from engine.worker import requeue_interrupted
from tests.test_apply_and_mark import Killed
from tests.test_run_keeps_own_edits import BY_PERSON, NOW, an_open_action, held_op, quote
from tests.test_run_keeps_own_edits import env as env

WORDS = "push it to the end of next month"
MINE, THEIRS = "2026-10-27", "2026-11-30"


class Case:
    """The person's note about one of their to-dos, and an assistant that moves its day."""

    def __init__(self, env) -> None:
        self.ws, self.cfg, self.store = env
        self.action = an_open_action(self.store)
        self.calls: list = []
        self.asked = 0  # the calls made before the first stop; no more may follow
        self.opened: list[Store] = []
        set_responder(self.answer)
        self.request = hand_in(self.ws, self.store, note=f"{self.action.data['text']}: {WORDS}", now=NOW).request

    def answer(self, task) -> str:
        self.calls.append(task)
        move = quote({"op": "action.move", "id": self.action.id, "due": THEIRS}, WORDS)
        return json.dumps({"summary": "From the note.", "ops": [move]})

    def run(self):
        router = Router(self.cfg, self.store, env={})
        return dispatcher.process(self.ws, self.store, self.cfg, router, self.request, now=NOW)

    def stop_before_applying(self, monkeypatch) -> None:
        def stop(*_a, **_k):
            raise Killed

        with monkeypatch.context() as patch, pytest.raises(Killed):
            patch.setattr(dispatcher, "apply_changeset", stop)
            self.run()
        self.asked = self.asked or len(self.calls)

    def restart(self) -> None:
        self.store.close()
        self.store = Store(self.ws.db_path, cfg=self.cfg)
        self.opened.append(self.store)
        assert requeue_interrupted(self.store) == ([self.request], [])

    def edit(self, **fields) -> None:
        ops = [
            {"op": "record.set", "kind": "action", "id": self.action.id, "field": f, "value": v}
            for f, v in fields.items()
        ]
        apply_as_person(self.store, self.cfg, ops, "Personal edit", note=BY_PERSON)

    def forget_versions(self) -> None:
        """As an earlier version kept the answer."""
        with self.store.transaction() as tx:
            cur = tx.get("request", self.request)
            held = {k: v for k, v in cur.data["held_answer"].items() if k != "reads"}
            tx.update("request", self.request, {"held_answer": held}, dispatcher._ENGINE, read_version=cur.version)

    def now(self):
        return self.store.read().get("action", self.action.id)

    def one_change(self, cs) -> None:
        found = [c for c in self.store.read().list("changeset") if c.data.get("request") == self.request]
        assert [c.id for c in found] == [cs] and len(self.calls) == self.asked
        data = self.store.read().get("request", self.request).data
        assert data["state"] == "review" and data["held_answer"] is None
        assert len([r for r in self.store.read().list("run") if r.data.get("request") == self.request]) == self.asked

    def held(self, cs) -> None:
        held_op((self.ws, self.cfg, self.store), cs, "action.move")


@pytest.fixture
def case(env):
    made = Case(env)
    yield made
    for store in made.opened:
        store.close()


@pytest.mark.parametrize("stops", [1, 2])
@pytest.mark.parametrize("when", ["before the restart", "after the restart"])
def test_my_edit_stands_and_the_suggestion_waits(case, monkeypatch, when, stops):
    case.stop_before_applying(monkeypatch)
    if when == "before the restart":
        case.edit(due=MINE)
    for _ in range(stops - 1):
        case.restart()
        case.stop_before_applying(monkeypatch)
    case.restart()
    if when == "after the restart":
        case.edit(due=MINE)
    cs = case.run()
    assert case.now().data["due"] == MINE
    case.one_change(cs)
    case.held(cs)


@pytest.mark.parametrize("stops", [1, 2])
def test_with_no_edit_of_mine_it_applies_by_itself_once(case, monkeypatch, stops):
    for _ in range(stops):
        case.stop_before_applying(monkeypatch)
        case.restart()
    cs = case.run()
    assert case.now().data["due"] == THEIRS
    case.one_change(cs)


def test_an_edit_of_another_field_stays_and_the_suggestion_still_applies(case, monkeypatch):
    case.stop_before_applying(monkeypatch)
    case.edit(text="A title of my own")
    case.restart()
    cs = case.run()
    assert (case.now().data["text"], case.now().data["due"]) == ("A title of my own", THEIRS)
    case.one_change(cs)


def test_an_item_i_removed_meanwhile_stays_removed(case, monkeypatch):
    case.stop_before_applying(monkeypatch)
    target = {"kind": "action", "id": case.action.id}
    gone = [{"op": "record.delete", "record": target, "read_version": case.now().version}]
    apply_as_person(case.store, case.cfg, gone, "Removed by the person")
    case.restart()
    cs = case.run()
    assert case.now() is None
    assert [o["status"] for o in case.store.read().get("changeset", cs).data["ops"]] != ["applied"]


@pytest.mark.parametrize("edited", [False, True])
def test_an_answer_an_earlier_version_kept_waits_when_it_would_write_over_something(case, monkeypatch, edited):
    before = case.now().data["due"]
    assert before
    case.stop_before_applying(monkeypatch)
    case.forget_versions()
    if edited:
        case.edit(due=MINE)
    case.restart()
    cs = case.run()
    assert case.now().data["due"] == (MINE if edited else before)
    case.one_change(cs)
    case.held(cs)


def test_the_versions_kept_leave_no_copy_in_the_history(case, monkeypatch):
    case.stop_before_applying(monkeypatch)
    held = case.store.read().get("request", case.request).data["held_answer"]
    assert ["action", case.action.id, case.action.version] in held["reads"]
    case.restart()
    case.run()
    rows = case.store.read().ledger(kind="request", record_id=case.request)
    kept = [r for r in rows if r.get("field") == "held_answer"]
    assert kept and all(r["before"] in (None, "null") and r["after"] in (None, "null") for r in kept)
