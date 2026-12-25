"""A question stays until it is answered, or something newer settles it, and what the person had stays until then
(design 6.7, "Act, or ask one thing"). Names and ids come from the fixtures."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from engine import held_lapse
from engine.applier import apply_as_person, decline_held, release, undecline_held, undo
from engine.local_day import zone_of
from engine.storage import Store, WriteContext
from engine.today_queue import queue
from engine.workspace import init_workspace
from tests.conftest import DEMO_A, DEMO_B
from tests.test_knowledge_records import apply, source
from tests.test_made_record_holds import RAW, made_by_the_person
from tests.test_note_beside_outside import mail_made, rule, typed

_TEST = WriteContext("pm", "trusted", "test")


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()


def notes_change(action, value="Call them first.", quote="reworded"):
    return {"op": "record.set", "kind": "action", "id": action, "field": "notes", "value": value,
            "evidence": {"quote": quote}}  # fmt: skip


def from_mail(env, *ops):
    _, cfg, store = env
    cs_id, _ = apply(store, cfg, list(ops), origin="input", trust="untrusted", source_id=source(store), raw=RAW)
    asked_by(store, cs_id)
    return cs_id


def asked_by(store, cs_id):
    """The request the change came from knows its change, as the worker keeps it, so Today shows what it asks."""
    with store.transaction() as tx:
        request = tx.get("request", tx.get("changeset", cs_id).data["request"])
        tx.update("request", request.id, {"changeset": cs_id}, _TEST, read_version=request.version)


def steps(store, cs_id):
    return store.read().get("changeset", cs_id).data["ops"]


def asked_at(store, cs_id):
    return datetime.fromisoformat(store.read().get("changeset", cs_id).data["created_at"])


def lines(env, cs_id, now):
    ws, cfg, store = env
    return [x for x in queue(ws, store, cfg, now) if x.kind == "held" and x.changeset == cs_id]


def close_from_mail(action):
    return {"op": "action.close", "id": action, "evidence": {"quote": "reworded"}}


def due_on(action, day):
    return {"op": "record.set", "kind": "action", "id": action, "field": "due", "value": day,
            "evidence": {"quote": "reworded"}}  # fmt: skip


def test_a_question_nobody_answers_is_still_there_once_after_a_month_and_nothing_it_was_about_has_changed(env):
    from engine.worker import Events, Worker

    ws, cfg, store = env
    mine = made_by_the_person(store, cfg)
    soon = (datetime.now(UTC).astimezone(zone_of(cfg)).date() + timedelta(days=3)).isoformat()
    cs_id = from_mail(env, notes_change(mine))
    dated = from_mail(env, due_on(mine, soon))  # and one whose own day passes while it waits
    asked, before = asked_at(store, cs_id), dict(store.read().get("action", mine).data)
    waiting = [steps(store, cs_id), steps(store, dated)]
    worker = Worker(ws, store, cfg, Events())
    for day in range(31):
        worker.now = lambda day=day: asked + timedelta(days=day)
        assert worker.settle_questions_if_due() == 0
    late = asked + timedelta(days=30)
    assert [steps(store, cs_id), steps(store, dated)] == waiting
    (line,) = lines(env, cs_id, late)
    (other,) = lines(env, dated, late)
    assert line.held["day_passed"] is None
    assert other.held["day_passed"] == soon, "it says its day has passed"
    assert dict(store.read().get("action", mine).data) == before
    release(store, cfg, cs_id, 0)
    assert store.read().get("action", mine).data["notes"] == "Call them first.", "and it can still be answered"


def test_the_same_doubt_never_adds_a_second_question_while_the_first_is_open(env):
    """The same words read again with another value are not asked again; the same change from another message is one
    row, answered once (`tests/test_held_copies.py`); other words ask their own question."""
    _, cfg, store = env
    mine = made_by_the_person(store, cfg)
    first = from_mail(env, notes_change(mine))
    again = from_mail(env, notes_change(mine, "Ring them first."))
    (step,) = steps(store, again)
    assert (step["status"], step["reason"]) == ("undone", held_lapse.ASKED)
    assert held_lapse.how_closed(step) == "asked"
    assert steps(store, first)[0]["status"] == "held"
    assert not lines(env, again, asked_at(store, again))
    other = from_mail(env, notes_change(mine, quote="paused for the proof"))
    assert steps(store, other)[0]["status"] == "held", "other words ask their own question"
    undecline_held(store, again, 0)
    assert steps(store, again)[0]["status"] == "held", "and it can be asked all the same"


def test_another_attempt_at_the_same_message_asks_its_own_question(env):
    """The later attempt takes the earlier one's place, so its question is never left out for the earlier one's."""
    _, cfg, store = env
    mine = made_by_the_person(store, cfg)
    first = from_mail(env, notes_change(mine))
    earlier = store.read().get("changeset", first).data["request"]
    outcome = {**steps(store, first)[0], "op": notes_change(mine, "Ring them first.")}
    with store.transaction() as tx:
        kept = {k: v for k, v in tx.get("request", earlier).data.items() if k not in ("id", "changeset")}
        later = tx.create("request", {**kept, "previous": earlier}, _TEST).id
        unrelated = tx.create("request", kept, _TEST).id
    assert held_lapse.settled_before(store.read(), outcome, later) is None
    assert held_lapse.settled_before(store.read(), outcome, unrelated) == held_lapse.ASKED


@pytest.mark.parametrize("newer", ["done by the person", "changed by the person", "changed by a mail"])
def test_something_newer_settles_a_question_a_yes_could_do_nothing_for(env, newer):
    _, cfg, store = env
    mine = made_by_the_person(store, cfg) if "mail" not in newer else mail_made(store, cfg)
    if newer == "done by the person":
        cs_id = from_mail(env, close_from_mail(mine))
        change = [{"op": "action.close", "id": mine}]
    else:
        # Asked because the words are in doubt, or because the to-do is the person's own.
        apply_as_person(store, cfg, [{"op": "action.move", "id": mine, "due": "2026-11-02"}], "Move it", note="")
        cs_id = from_mail(env, due_on(mine, "2026-10-20"))
        change = [{"op": "action.move", "id": mine, "due": "2026-10-30"}]
    assert steps(store, cs_id)[0]["status"] == "held"
    assert held_lapse.settle(store) == [], "nothing newer yet"
    if "mail" in newer:
        with store.transaction() as tx:
            cur = tx.get("action", mine)
            tx.update("action", mine, {"due": "2026-10-30"}, WriteContext("assistant", "untrusted", "action.move"),
                      read_version=cur.version)  # fmt: skip
    else:
        apply_as_person(store, cfg, change, "Mine", note="")
    before = dict(store.read().get("action", mine).data)
    assert held_lapse.settle(store) == [(cs_id, 0)]
    assert held_lapse.settle(store) == [], "a second look changes nothing"
    (step,) = steps(store, cs_id)
    assert (step["status"], step["reason"]) == ("undone", held_lapse.SETTLED)
    assert held_lapse.how_closed(step) == "settled"
    assert not lines(env, cs_id, asked_at(store, cs_id))
    assert dict(store.read().get("action", mine).data) == before
    assert not [s for s in store.read().list("signal") if s.data.get("changeset") == cs_id]


def test_a_change_of_something_else_or_one_taken_back_settles_nothing(env):
    _, cfg, store = env
    mine = made_by_the_person(store, cfg)
    cs_id = from_mail(env, due_on(mine, "2026-10-20"))
    note = {"op": "record.set", "kind": "action", "id": mine, "field": "notes", "value": "Mine"}
    apply_as_person(store, cfg, [note], "Mine", note="")
    moved = apply_as_person(store, cfg, [{"op": "action.move", "id": mine, "due": "2026-10-30"}], "Mine", note="")
    undo(store, moved)
    assert held_lapse.settle(store) == []
    assert steps(store, cs_id)[0]["status"] == "held"


def test_what_would_have_come_in_with_a_settled_step_goes_with_it(env):
    _, cfg, store = env
    mine = made_by_the_person(store, cfg)
    cs_id = from_mail(env, close_from_mail(mine), notes_change(made_by_the_person(store, cfg), quote="paused"))
    with store.transaction() as tx:
        change = tx.get("changeset", cs_id)
        ops = [change.data["ops"][0], {**change.data["ops"][1], "waits_for": 0}]
        tx.update("changeset", cs_id, {"ops": ops}, _TEST, read_version=change.version)
    apply_as_person(store, cfg, [{"op": "action.close", "id": mine}], "Done", note="")
    assert held_lapse.settle(store) == [(cs_id, 0), (cs_id, 1)]


def test_a_question_an_earlier_version_closed_unanswered_says_so_and_can_be_asked_again(env):
    _, cfg, store = env
    cs_id = from_mail(env, notes_change(made_by_the_person(store, cfg)))
    reason = steps(store, cs_id)[0]["reason"]
    with store.transaction() as tx:
        change = tx.get("changeset", cs_id)
        (step,) = change.data["ops"]
        step["lapsed"] = {"at": "2026-10-01T09:00:00+00:00", "reason": step["reason"], "with": None}
        step.update(status="undone", reason=held_lapse.NO_ANSWER)
        tx.update("changeset", cs_id, {"ops": [step], "status": "applied"}, _TEST, read_version=change.version)
    assert held_lapse.how_closed(steps(store, cs_id)[0]) == "no_answer"
    undecline_held(store, cs_id, 0)
    (step,) = steps(store, cs_id)
    assert (step["status"], step["reason"]) == ("held", reason) and "lapsed" not in step
    assert held_lapse.settle(store) == []
    assert len(lines(env, cs_id, datetime.now(UTC))) == 1


def test_a_no_is_not_asked_again_in_the_same_words_and_undo_of_the_no_asks_again(env):
    _, cfg, store = env
    mine = made_by_the_person(store, cfg)
    first = from_mail(env, notes_change(mine))
    decline_held(store, first, 0)
    again = from_mail(env, notes_change(mine, "Ring them first."))
    (step,) = steps(store, again)
    assert (step["status"], step["reason"]) == ("undone", held_lapse.SAID_NO)
    assert not lines(env, again, asked_at(store, again))
    undecline_held(store, first, 0)
    assert steps(store, first)[0]["status"] == "held"
    assert steps(store, from_mail(env, notes_change(mine)))[0]["status"] == "held", "the no was taken back"
    undecline_held(store, again, 0)
    assert steps(store, again)[0]["status"] == "held", "and what it closed can be asked again too"


def test_what_the_person_types_again_after_a_no_is_asked_again(env):
    """Their own new message asks for it anew, so the no they gave before never closes it. The same message read again,
    or the same words from someone else, is still settled by it, though a rule waits for as long as it takes."""
    _, cfg, store = env
    note = "Leases go by courier. Thanks."
    item = ("action", mail_made(store, cfg))
    (first,) = typed(env, item, note, [rule("Leases go by courier.", "Leases go by courier")])
    assert first["status"] == "held"
    cs = next(c for c in store.read().list("changeset") if c.data["ops"] == [first])
    decline_held(store, cs.id, 0)
    assert held_lapse.settled_before(store.read(), first) == held_lapse.SAID_NO
    assert held_lapse.settled_before(store.read(), first, cs.data["request"], typed=True) == held_lapse.SAID_NO
    (second,) = typed(env, item, note, [rule("Leases go by courier.", "Leases go by courier")])
    assert second["status"] == "held"


def test_a_no_is_a_signal_and_is_not_closed_with_no_answer(env):
    _, cfg, store = env
    mine = made_by_the_person(store, cfg)
    cs_id = from_mail(env, notes_change(mine))
    decline_held(store, cs_id, 0)
    assert "lapsed" not in {k for k, v in steps(store, cs_id)[0].items() if v}
    assert len(store.read().list("signal")) == 1


@pytest.mark.parametrize("template", [DEMO_A, DEMO_B], ids=lambda t: t.name)
def test_a_made_up_workspace_opens_on_its_questions_however_old_its_history_is(tmp_path, template):
    """The sandbox's history was made long ago; its questions are asked from the day the workspace is made, and none of
    them is settled by what the history did later."""
    ws = init_workspace(tmp_path / "ws", template=template, git=False, history=True)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    now = datetime.now(UTC)
    asked = [x for x in queue(ws, store, cfg, now) if x.kind == "held"]
    assert asked and not any(x.held["day_passed"] for x in asked)
    held_lapse.settle(store, now)
    assert [x.key for x in queue(ws, store, cfg, now) if x.kind == "held"] == [x.key for x in asked]
    store.close()


def test_a_workspace_that_still_sets_the_days_a_question_waited_starts_as_before(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    path = ws.config_dir / "steward.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "\nquestions_lapse_days: 5\n", encoding="utf-8")
    cfg = ws.config(env={})
    assert "steward.questions_lapse_days" in cfg.retired
    assert not hasattr(cfg.steward, "questions_lapse_days")


def test_not_now_on_a_waiting_change_takes_it_off_today_for_a_while_and_changes_nothing(env):
    """S-2044: it comes back by itself, once, and what the change was about is as it was all along."""
    from fastapi.testclient import TestClient

    from api.app import create_app

    ws, cfg, store = env
    mine = made_by_the_person(store, cfg)
    cs_id, other = from_mail(env, notes_change(mine)), from_mail(env, close_from_mail(mine))
    now = datetime.now(UTC)
    (line,), before, waiting = lines(env, cs_id, now), store.read().get("action", mine).data, steps(store, cs_id)
    client = TestClient(create_app(ws, cfg, "t", start_worker=False), headers={"Authorization": "Bearer t"})
    put = client.post("/api/suggestions/not-now", json={"key": line.key}).json()
    back = datetime.fromisoformat(put["until"])
    days = cfg.steward.attention.question_again_days
    assert back.date() == now.astimezone(zone_of(cfg)).date() + timedelta(days=days)
    assert lines(env, cs_id, now) == [] and lines(env, cs_id, back - timedelta(minutes=1)) == []
    assert len(lines(env, other, now)) == 1, "the other question stays"
    again = from_mail(env, notes_change(mine))
    assert lines(env, cs_id, now) == lines(env, again, now) == [], "the same step from another message asks nothing"
    assert [x.key for x in lines(env, cs_id, back)] == [line.key]
    assert (store.read().get("action", mine).data, steps(store, cs_id)) == (before, waiting)
    # It can be answered after it came back, and Undo brings it back at once.
    assert client.post(f"/api/suggestions/not-now/{put['signal']}/undo").status_code == 200
    assert len(lines(env, cs_id, now)) == 1
    release(store, cfg, cs_id, 0)
    assert store.read().get("action", mine).data["notes"] == "Call them first."
