"""Learning from corrections (design 6.22, phase L3a): a correction queues one learning request, at once when the
person wrote something and with the next batch when it was silent; the packet shows what was corrected; at most one
proposal comes out, and it waits for Keep. Names and ids come from the fixtures; the AI is the stub.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta

import pytest
import yaml

from engine import learn
from engine import packet as packets
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import Context, Inputs, apply_changeset, pick_owner
from engine.dispatcher import process, send_back, signal, undo_changeset
from engine.followups import mark_sent, sections, unmark_sent
from engine.intake import hand_in
from engine.knowledge import GIVES_POWER, WAITS
from engine.names import People
from engine.ops import CHANGESET
from engine.storage import Store, WriteContext
from engine.tasks import settings as task_settings
from engine.tasks import task_kind
from engine.worker import Events, Worker
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records, without_first_go
from tests.platforms import AGENT_STARTS

NOW = datetime(2026, 10, 9, 14, 0, tzinfo=UTC)
_TEST = WriteContext(actor="pm", trust="trusted", op="test.learn")
NOTHING = {"summary": "Nothing to generalize.", "topic": "", "ops": []}


def person(role: str) -> dict:
    return next(p for p in fixture_records(DEMO_B, "person") if p.get("role") == role)


def _no_near_duplicate_return(ws) -> None:
    """These cases add a to-do whose words match an open one in the fixtures; the near-duplicate return (S-1040) is
    tested in tests/test_replays_intake_1209.py, so here it only warns and each case counts its own runs."""
    checks = ws.root / "config" / "checks.yaml"
    checks.write_text(
        checks.read_text(encoding="utf-8").replace("near-duplicate-action: return", "near-duplicate-action: warn"),
        encoding="utf-8",
    )


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    _no_near_duplicate_return(ws)
    cfg = ws.config(env={})
    store = Store(ws.db_path)
    yield ws, cfg, store
    store.close()
    set_responder(None)


def scripted(*bodies: dict) -> list:
    """Make the stub answer with these answers in turn (the last repeats), and record what it was asked."""
    asked: list = []
    queue = [json.dumps(b) for b in bodies]

    def responder(task):
        asked.append(task)
        return queue.pop(0) if len(queue) > 1 else queue[0]

    set_responder(responder)
    return asked


def read(env, pasted: str, answer: dict, *, at: datetime = NOW) -> tuple:
    """Hand something in and let the assistant read it with this answer. Returns the hand-in and its changeset."""
    ws, cfg, store = env
    scripted(answer)
    handed = hand_in(ws, store, pasted=pasted, now=at)
    cs_id = process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=at)
    set_responder(None)
    return handed, cs_id


def interior(env) -> tuple[str, str, str]:
    """An original run that made one action for a teammate. Returns its changeset, the action and the input."""
    setter = person("Editor")
    words = f"{setter['full_name']} will send the final interior file to the printer by the 16th."
    _, cs_id = read(
        env,
        f"Interior: {words}",
        {
            "summary": "One action.",
            "ops": [
                {
                    "op": "action.add",
                    "text": "Send the final interior file to the printer",
                    "owners": [setter["full_name"]],
                    "due": "2026-10-16",
                    "project": "PRJ-1",
                    "evidence": {"quote": "will send the final interior file to the printer by the 16th"},
                }
            ],
        },
    )
    action = env[2].read().get("changeset", cs_id).data["ops"][0]["records"][0]["id"]
    return cs_id, action, words


def learning(store) -> list:
    return [r for r in store.read().list("request") if r.data["task"] == learn.TASK]


def run_learning(env, request_id: str, *, at: datetime = NOW):
    ws, cfg, store = env
    return process(ws, store, cfg, Router(cfg, store, env={}), request_id, now=at)


def lesson_answer(quote: str, **more) -> dict:
    return {
        "summary": "A lesson.",
        "topic": "interior files",
        "ops": [
            {
                "op": "lesson.add",
                "text": "Interior files go to the editor before the printer.",
                "guard": "Name the editor first for interior files.",
                "evidence": {"quote": quote},
                **more,
            }
        ],
    }


def ops_of(store, request_id: str) -> list[dict]:
    return store.read().get("changeset", store.read().get("request", request_id).data["changeset"]).data["ops"]


def test_a_lesson_whose_answer_fills_the_signal_itself_is_tied_to_the_real_correction_with_no_fix_round(env):
    """The correction a lesson comes from is the app's to say: whatever the answer writes there is replaced before the
    answer is checked, so a model that fills it in is neither sent back nor refused."""
    _, _, store = env
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, "Interior files go to the editor first.", now=NOW)
    (made,) = store.read().list("signal")
    (queued,) = learning(store)
    asked = scripted(lesson_answer("go to the editor first", signal="Interior files go to the editor first."))
    run_learning(env, queued.id)
    assert len(asked) == 1, "no fix round"
    (lesson,) = store.read().list("lesson")
    assert lesson.data["signal"] == made.id


# ---- when it runs ----------------------------------------------------------------------------------------------------


def test_a_send_back_with_a_note_queues_one_learning_request_at_once_and_what_it_learns_is_in_use(env):
    ws, cfg, store = env
    cs_id, _, _ = interior(env)
    note = "Interior files go to the editor first."
    send_back(store, cs_id, note, now=NOW)
    (made,) = store.read().list("signal")
    (queued,) = learning(store)
    assert queued.data["about"] == {"kind": "signal", "id": made.id}
    assert queued.data["state"] == "queued" and queued.data["origin"] == "schedule"
    assert not queued.data.get("cause"), "a correction the person wrote is not batched"
    scripted(lesson_answer("go to the editor first"))
    run_learning(env, queued.id)
    (lesson,) = store.read().list("lesson")
    assert lesson.data["status"] == "active" and lesson.data["origin"] == "assistant"
    assert lesson.data["activated"] == "correction"
    assert lesson.data["kept_by"] is None and lesson.data["signal"] == made.id
    assert lesson.data["evidence"]["quote"] == "go to the editor first"
    assert lesson.data["evidence"]["signal"] == made.id and lesson.data["evidence"]["changeset"] == cs_id
    assert store.read().get("request", queued.id).data["state"] == "done", "the run itself needs no review"
    (learned_run,) = [r for r in store.read().list("run") if r.data["task"] == learn.TASK]
    assert learned_run.data["tier"] == task_settings(cfg, task_kind(learn.TASK)).tier == "deep"


def test_one_correction_is_one_piece_of_learning_however_often_the_signal_is_noticed(env):
    """The row the person sees ("Learning from a correction") is one for each correction: noticing the same signal
    again queues nothing more."""
    ws, cfg, store = env
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, "Interior files go to the editor first.", now=NOW)
    (made,) = store.read().list("signal")
    assert len(learning(store)) == 1
    with store.transaction() as tx:
        assert learn.on_signal(tx, cfg, made.id, NOW) is None
    assert len(learning(store)) == 1


def test_picking_an_owner_queues_learning_at_once_and_what_it_teaches_can_quote_the_input(env):
    ws, cfg, store = env
    words = "Launch: someone should book a photographer."
    _, cs_id = read(
        env,
        words,
        {"ops": [{"op": "action.add", "text": "Book a photographer", "evidence": {"quote": "book a photographer"}}]},
    )
    (outcome,) = store.read().get("changeset", cs_id).data["ops"]
    chosen = person("Publicist")["id"]
    pick_owner(store, outcome["question"], chosen)
    (queued,) = learning(store)
    assert store.read().get("signal", queued.data["about"]["id"]).data["kind"] == "routed"
    assert queued.data["state"] == "queued" and not queued.data.get("cause")
    scripted(
        {
            "summary": "Who books photographers.",
            "topic": "photography",
            "ops": [
                {
                    "op": "routing.add",
                    "text": "Photography work goes to the publicist.",
                    "topic": "photography",
                    "person": chosen,
                    "evidence": {"quote": "someone should book a photographer"},
                }
            ],
        }
    )
    run_learning(env, queued.id)
    (entry,) = store.read().list("routing_entry")
    assert entry.data["status"] == "active" and entry.data["person"] == chosen


@pytest.mark.parametrize(
    ("topic", "kind", "asked"),
    [
        ("the launch photographer", "booking the launch photographer", 2),
        ("the launch photographer", "who gets booked for the launch", 1),
        ("the launch photographer", None, 1),
    ],
)
def test_a_lesson_whose_kind_of_work_only_names_the_item_again_goes_back_once_and_its_answer_stands(
    env, topic, kind, asked
):
    """A kind that is the item again fits no later item, so the next work of that kind would land on the person."""
    ws, cfg, store = env
    words = "Launch: someone should book a photographer."
    add = {"op": "action.add", "text": "Book a photographer", "evidence": {"quote": "book a photographer"}}
    _, cs_id = read(env, words, {"ops": [add]})
    (outcome,) = store.read().get("changeset", cs_id).data["ops"]
    chosen = person("Publicist")["id"]
    pick_owner(store, outcome["question"], chosen)
    (queued,) = learning(store)
    taught = {
        "op": "routing.add",
        "text": "Booking the photographer is the publicist's.",
        "topic": topic,
        "person": chosen,
        "evidence": {"quote": "someone should book a photographer"},
        **({"kind_of_work": kind} if kind else {}),
    }
    answer = {"summary": "Who books the photographer.", "topic": "photography", "ops": [taught]}
    seen = scripted(answer, answer)
    run_learning(env, queued.id)
    assert len(seen) == asked
    assert asked == 1 or "names the item itself again" in seen[1].request
    (entry,) = store.read().list("routing_entry")
    assert entry.data["status"] == "active" and entry.data.get("kind_of_work") == kind


def test_silent_corrections_wait_for_the_next_batch_and_run_together(env):
    ws, cfg, store = env
    cs_id, _, _ = interior(env)
    undo_changeset(store, cs_id)
    signal(store, "pulled_back", [cs_id], note="Closed by a rule", changeset=cs_id)
    first, second = learning(store)
    cause = first.data["cause"]
    until = datetime.fromisoformat(cause["until"])
    assert cause["kind"] == "retry" and "next batch" in first.data["waiting"]
    assert second.data["cause"]["until"] == cause["until"], "corrections in one window share one batch"
    clock = [until - timedelta(minutes=1)]
    worker = Worker(ws, store, cfg, Events(), router_factory=lambda: Router(cfg, store, env={}), now=lambda: clock[0])
    assert worker.run_pending() == 0, "nothing is learned from a silent correction before its batch"
    assert {r.data["state"] for r in learning(store)} == {"queued"}
    clock[0] = until
    assert worker.run_pending() == 2
    assert {r.data["state"] for r in learning(store)} == {"done"}


def test_learning_offers_knowledge_ops_a_rule_a_stance_and_a_question_never_a_report_and_takes_settings_at_once():
    from engine.worker import is_live

    ops = set(task_kind(learn.TASK).ops)
    assert ops == {
        "lesson.add",
        "lesson.update",
        "glossary.add",
        "routing.add",
        "style.add",
        "rule.add",
        "person.stance",
        "question.add",
    }
    assert task_kind(learn.TASK).max_ops == 1
    assert is_live("dispatch.knowledge.learn") and is_live("dispatch.knowledge.learn_every_minutes")


def test_the_next_batch_is_the_next_multiple_of_the_setting_since_midnight():
    assert learn.next_batch(datetime(2026, 10, 9, 14, 0, tzinfo=UTC), 30) == datetime(2026, 10, 9, 14, 30, tzinfo=UTC)
    assert learn.next_batch(datetime(2026, 10, 9, 14, 29, 59, tzinfo=UTC), 30) == datetime(
        2026, 10, 9, 14, 30, tzinfo=UTC
    )
    assert learn.next_batch(datetime(2026, 10, 9, 23, 50, tzinfo=UTC), 30) == datetime(2026, 10, 10, 0, 0, tzinfo=UTC)


def test_learning_off_queues_no_request_and_one_queued_before_it_was_switched_off_closes_without_a_call(env):
    ws, cfg, store = env
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, "Interior files go to the editor first.", now=NOW)
    (queued,) = learning(store)
    for found in (cfg, store.plugins.cfg):
        found.dispatch.knowledge.learn = False
    asked = scripted(lesson_answer("go to the editor first"))
    run_learning(env, queued.id)
    closed = store.read().get("request", queued.id).data
    assert closed["state"] == "done" and "switched off" in closed["waiting"] and asked == []
    signal(store, "undone", [cs_id], note="ops [0]", changeset=cs_id)
    assert len(learning(store)) == 1, "no new request while learning is off"


def test_mail_set_aside_as_not_work_is_never_learned_from(env):
    _, _, store = env
    with store.transaction() as tx:
        aside = tx.create(
            "request",
            {
                "task": "notes",
                "origin": "input",
                "state": "done",
                "created_at": NOW.isoformat(),
                "set_aside": {"section": "personal"},
            },
            _TEST,
        ).id
    signal(store, "pulled_back", [aside], note="Set aside: personal", now=NOW)
    assert learning(store) == []


# ---- netting ---------------------------------------------------------------------------------------------------------


def test_a_message_the_person_took_back_within_its_undo_time_teaches_nothing(env):
    ws, cfg, store = env
    editor = person("Editor")
    sec = next(s for s in sections(store, cfg, NOW.date()) if s.person == editor["id"])
    counts = mark_sent(store, cfg, editor["id"], sent_text=sec.message + "\nP.S. one more thing", now=NOW)
    (queued,) = learning(store)
    assert queued.data["state"] == "queued"
    unmark_sent(store, editor["id"], counts["question_ids"], counts["action_ids"])
    closed = store.read().get("request", queued.id).data
    assert closed["state"] == "done" and closed["waiting"] == learn.NETTED_WAITING
    assert len(store.read().list("signal")) == 1, "the signal itself stays"
    asked = scripted(lesson_answer("one more thing"))
    assert run_learning(env, queued.id) is None and asked == []


def test_learning_that_already_ran_is_undone_when_its_correction_is_netted(env):
    ws, cfg, store = env
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, "Interior files go to the editor first.", now=NOW)
    (queued,) = learning(store)
    scripted(lesson_answer("go to the editor first"))
    run_learning(env, queued.id)
    assert len(store.read().list("lesson")) == 1
    assert learn.net_out(store, "sent_back", [cs_id]) == [queued.id]
    assert store.read().list("lesson") == []
    assert store.read().get("request", queued.id).data["waiting"] == learn.NETTED_WAITING
    assert len(store.read().list("signal")) == 1
    assert learn.net_out(store, "sent_back", [cs_id]) == [queued.id], "netting again changes nothing more"


# ---- what comes out --------------------------------------------------------------------------------------------------


def test_nothing_to_generalize_makes_no_knowledge(env):
    ws, cfg, store = env
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, "Typo in the title.", now=NOW)
    (queued,) = learning(store)
    before = {k: len(store.read().list(k)) for k in ("lesson", "glossary_entry", "routing_entry", "style_note", "rule")}
    scripted(NOTHING)
    run_learning(env, queued.id)
    after = {k: len(store.read().list(k)) for k in before}
    assert after == before
    assert ops_of(store, queued.id) == [] and store.read().get("request", queued.id).data["state"] == "done"


def test_a_run_with_nothing_to_propose_marks_the_corrected_to_do_until_it_changes_and_one_with_a_lesson_does_not(env):
    from engine import learned

    ws, cfg, store = env
    cs_id, action, _ = interior(env)
    signal(store, "change_requested", [action], note="Typo in the title.", changeset=cs_id, now=NOW)
    (queued,) = learning(store)
    scripted(NOTHING)
    run_learning(env, queued.id)
    (made,) = store.read().list("signal")
    assert action in made.data["refs"] and made.data["nothing_learned_at"] is not None
    (line,) = [x for x in learned.lines(store.read()) if x.signal == made.id]
    assert line.state == learned.NOTHING
    with store.transaction() as tx:  # the to-do changes again: the line goes
        current = tx.get("action", action)
        tx.update("action", action, {"notes": "Changed."}, _TEST, read_version=current.version)
    assert not [x for x in learned.lines(store.read()) if x.signal == made.id]

    cs_id, action, _ = interior(env)
    signal(store, "change_requested", [action], note="Interior files go to the editor first.", changeset=cs_id, now=NOW)
    queued = learning(store)[-1]
    scripted(lesson_answer("go to the editor first"))
    run_learning(env, queued.id)
    latest = store.read().list("signal")[-1]
    assert latest.data.get("nothing_learned_at") is None
    assert [x.state for x in learned.lines(store.read()) if x.signal == latest.id] == [learned.LEARNED]


def test_more_than_one_proposal_refuses_the_whole_answer_and_asks_for_one(env):
    ws, cfg, store = env
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, "Interior files go to the editor first.", now=NOW)
    (queued,) = learning(store)
    two = lesson_answer("go to the editor first")
    two["ops"].append({**two["ops"][0], "text": "Another thing entirely."})
    asked = scripted(two)
    run_learning(env, queued.id)
    assert len(asked) == 2 and "at most 1" in asked[1].request, "the answer went back once to be cut to one"
    outcomes = ops_of(store, queued.id)
    assert [o["status"] for o in outcomes] == ["refused", "refused"]
    assert all("at most 1" in o["reason"] for o in outcomes)
    assert store.read().list("lesson") == []


def test_a_lesson_naming_kinds_of_work_must_include_the_one_corrected_and_the_packet_says_which_it_was(env):
    ws, cfg, store = env
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, "Interior files go to the editor first.", now=NOW)
    (queued,) = learning(store)
    elsewhere = lesson_answer("go to the editor first", applies_to={"task_kinds": ["ask"]})
    right = lesson_answer("go to the editor first", applies_to={"task_kinds": ["notes", "ask"]})
    asked = scripted(elsewhere, right)
    run_learning(env, queued.id)
    assert 'The work corrected is the kind of work "notes"' in asked[0].request
    assert len(asked) == 2 and 'must include "notes"' in asked[1].request, "the answer went back once"
    (lesson,) = store.read().list("lesson")
    assert lesson.data["applies_to"]["task_kinds"] == ["notes", "ask"]


def test_a_lesson_change_from_learning_that_grants_power_is_held_and_so_is_a_rule_from_learning(env):
    ws, cfg, store = env
    with store.transaction() as tx:
        active = tx.create(
            "lesson",
            {
                "text": "Send interior files to the printer.",
                "origin": "person",
                "learned_at": NOW.isoformat(),
                "status": "active",
                "kept_by": cfg.workspace.user.person,
                "kept_at": NOW.isoformat(),
            },
            _TEST,
        ).id
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, "From now on interior files go to the editor first.", now=NOW)
    (queued,) = learning(store)
    rules = len(store.read().list("rule"))
    scripted(
        {
            "summary": "Fix the lesson.",
            "ops": [
                {
                    "op": "lesson.update",
                    "id": active,
                    "text": "Send interior files to the editor, then the printer.",
                }
            ],
        }
    )
    run_learning(env, queued.id)
    (held,) = ops_of(store, queued.id)
    assert held["status"] == "held"
    assert store.read().get("lesson", active).data["text"] == "Send interior files to the printer."
    assert store.read().get("request", queued.id).data["state"] == "review", "a held change stays on Today"
    signal(store, "sent_back", [cs_id], note="Never send them straight to the printer.", changeset=cs_id, now=NOW)
    (_, second) = learning(store)
    scripted({"summary": "A rule.", "ops": [{"op": "rule.add", "text": "Interior files go to the editor first."}]})
    run_learning(env, second.id)
    (held_rule,) = ops_of(store, second.id)
    assert held_rule["status"] == "held" and held_rule["reason"] == WAITS[GIVES_POWER]
    assert len(store.read().list("rule")) == rules, "a rule is asked about, never listed as waiting"


def test_a_lesson_change_from_learning_that_only_describes_applies_at_once_and_one_that_would_grant_power_waits(env):
    ws, cfg, store = env
    with store.transaction() as tx:
        active = tx.create(
            "lesson",
            {
                "text": "Saved-search alerts about signed books are filed under Personal.",
                "origin": "person",
                "learned_at": NOW.isoformat(),
                "status": "active",
                "kept_by": cfg.workspace.user.person,
                "kept_at": NOW.isoformat(),
            },
            _TEST,
        ).id
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, "These belong with the book collecting.", now=NOW)
    (queued,) = learning(store)
    describing = "Saved-search alerts about signed books are filed under the book collecting area."
    scripted({"summary": "Fix the lesson.", "ops": [{"op": "lesson.update", "id": active, "text": describing}]})
    run_learning(env, queued.id)
    (applied,) = ops_of(store, queued.id)
    assert applied["status"] == "applied", "a change that only describes is used at once, as an added lesson is"
    assert store.read().get("lesson", active).data["text"] == describing
    # A change that would make the lesson grant power (here, paying) still waits for the person.
    signal(store, "sent_back", [cs_id], note="Pay for them at once.", changeset=cs_id, now=NOW)
    (_, second) = learning(store)
    paying = "Pay for signed books at once by credit card."
    scripted({"summary": "Fix the lesson.", "ops": [{"op": "lesson.update", "id": active, "text": paying}]})
    run_learning(env, second.id)
    (held,) = ops_of(store, second.id)
    assert held["status"] == "held"
    assert store.read().get("lesson", active).data["text"] == describing


def _lesson_kept(env, **fields):
    _, cfg, store = env
    about = {"origin": "person", "learned_at": NOW.isoformat(), "status": "active"}
    mine = {"kept_by": cfg.workspace.user.person, "kept_at": NOW.isoformat()}
    with store.transaction() as tx:
        return tx.create("lesson", {**about, **mine, **fields}, _TEST).id


TRACK = (
    "Card deductions are work for you to track: when a statement or notice shows a card is paid by automatic payment, "
    "make a to-do to track the deduction, even if there is nothing to pay by hand."
)
NO_TO_DO = (
    "A card's automatic payment needs no to-do: when a statement or notice gives the date the money comes out, put "
    "the deduction on your calendar on that date only."
)


def test_what_the_person_said_about_an_automatic_payment_changes_the_lesson_at_once(env):
    """Telling of a payment that runs by itself pays nothing, so nobody is asked about their own words (S-3255)."""
    _, _, store = env
    kept = _lesson_kept(env, text=TRACK, guard="For each automatic payment notice, check that there is a to-do.")
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, "An automatic payment needs no to-do, only the calendar.", now=NOW)
    (queued,) = learning(store)
    guard = "Before adding anything for a card paid by automatic payment, look for the date the money comes out."
    change = {"op": "lesson.update", "id": kept, "text": NO_TO_DO, "guard": guard}
    scripted({"summary": "Fix the lesson.", "ops": [change]})
    run_learning(env, queued.id)
    assert [o["status"] for o in ops_of(store, queued.id)] == ["applied"]
    now = store.read().get("lesson", kept).data
    assert (now["text"], now["guard"]) == (NO_TO_DO, guard)


def test_a_lesson_change_that_waits_is_one_question_with_all_of_it(env):
    """Its words, its check and its reach are one thing to answer, asked by the new words (S-3255)."""
    from engine.held_ask import of_outcome
    from engine.names import People

    _, cfg, store = env
    kept = _lesson_kept(env, text="Signed books are looked at first.", guard="Look at the book.")
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, "Pay for them at once.", now=NOW)
    (queued,) = learning(store)
    paying = {"text": "Pay for signed books at once by credit card.", "guard": "Pay before anything else."}
    scripted({"summary": "Fix it.", "ops": [{"op": "lesson.update", "id": kept, **paying}]})
    run_learning(env, queued.id)
    (held,) = ops_of(store, queued.id)
    assert held["status"] == "held"
    asked = of_outcome(store.read(), People(store, cfg), held, cfg=cfg)
    assert (asked["step"], asked["item"]) == ("relearn", paying["text"])
    assert asked["from_value"] == "Signed books are looked at first."
    (check,) = asked["comes_with"]
    assert (check["step"], check["item"], check["from_value"]) == (
        "relearn_check",
        paying["guard"],
        "Look at the book.",
    )


def test_the_same_describing_lesson_change_read_from_someone_elses_mail_waits(env):
    # Only learning about the person's correction changes a lesson they kept at once; a mail that says the same waits.
    from tests.test_knowledge_records import apply, source

    ws, cfg, store = env
    with store.transaction() as tx:
        kept = tx.create(
            "lesson",
            {
                "text": "Saved-search alerts about signed books are filed under Personal.",
                "origin": "person",
                "learned_at": NOW.isoformat(),
                "status": "active",
                "kept_by": cfg.workspace.user.person,
                "kept_at": NOW.isoformat(),
            },
            _TEST,
        ).id
    describing = "Saved-search alerts about signed books are filed under the book collecting area."
    op = {"op": "lesson.update", "id": kept, "text": describing}
    _, statuses = apply(store, cfg, [op], origin="input", trust="untrusted", source_id=source(store), raw=describing)
    assert statuses == ["held"]
    assert store.read().get("lesson", kept).data["text"] != describing


# ---- the packet ------------------------------------------------------------------------------------------------------


def test_the_packet_holds_the_original_output_the_correction_and_the_given_knowledge_and_the_run_logs_it(env):
    ws, cfg, store = env
    with store.transaction() as tx:
        lesson = tx.create(
            "lesson",
            {
                "text": "Send interior files to the printer.",
                "origin": "person",
                "learned_at": NOW.isoformat(),
                "status": "active",
                "kept_by": cfg.workspace.user.person,
                "kept_at": NOW.isoformat(),
            },
            _TEST,
        ).id
    cs_id, action, words = interior(env)
    (original_run,) = store.read().list("run")
    assert lesson in original_run.data["knowledge"]["given"]
    note = "Interior files go to the editor first."
    send_back(store, cs_id, note, now=NOW)
    (queued,) = learning(store)
    made = packets.build(ws, store, cfg, queued.id, NOW.date())
    stable, request = made.task.stable, made.task.request
    assert "Send interior files to the printer." in stable and "# Lessons" in stable, "stable: the active lessons"
    assert f"<note>\n{note}\n</note>" in request, "the person's own words"
    assert "Send the final interior file to the printer" in request, "the original output"
    assert request.index("# What the assistant had been given") < request.index("# The input the assistant read")
    given = request.split("# What the assistant had been given")[1].split("# The input")[0]
    assert f"- {lesson}: Send interior files to the printer." in given
    assert words in request.split("# The input the assistant read")[1] and '<untrusted source="' in request
    assert action in request.split("# What the assistant did")[0], "the item as it is now"
    assert made.knowledge.given == [lesson] and made.untrusted_material
    scripted(NOTHING)
    run_learning(env, queued.id)
    (learned_run,) = [r for r in store.read().list("run") if r.data["task"] == learn.TASK]
    assert learned_run.data["knowledge"]["given"] == [lesson]
    assert learned_run.data["knowledge"]["stable_chars"] > 0


def test_a_silent_corrections_packet_holds_the_inputs_that_arrived_after_the_original_run(env):
    ws, cfg, store = env
    cs_id, action, words = interior(env)
    moved = "The printer moved the interior deadline to the 23rd."
    read(
        env,
        moved,
        {
            "ops": [
                {
                    "op": "record.set",
                    "kind": "action",
                    "id": action,
                    "field": "due",
                    "value": "2026-10-23",
                    "evidence": {"quote": "moved the interior deadline to the 23rd"},
                }
            ]
        },
        at=NOW + timedelta(hours=1),
    )
    elsewhere = "The launch party venue is booked."
    read(env, elsewhere, {"ops": [{"op": "note", "text": "Venue booked."}]}, at=NOW + timedelta(hours=2))
    signal(store, "undone", [cs_id], note="ops [0]", changeset=cs_id, now=NOW + timedelta(hours=3))
    (queued,) = learning(store)
    request = packets.build(ws, store, cfg, queued.id, NOW.date()).task.request
    later = request.split("# Inputs that arrived after that work")[1]
    assert moved in later and '<untrusted source="' in later, "an input about the same item, marked as outside"
    assert elsewhere not in later and words not in later, "not one about other items, and not the input itself"
    cfg.dispatch.knowledge.learn_later_inputs = 0
    none = packets.build(ws, store, cfg, queued.id, NOW.date()).task.request
    assert none.split("# Inputs that arrived after that work")[1].strip().endswith("None.")


# ---- a report that is a rule -----------------------------------------------------------------------------------------


def _apply(store, cfg, ops):
    cs = CHANGESET.validate_python({"ops": ops}, context={"op_models": store.plugins.ops})
    with store.transaction() as tx:
        request = tx.create(
            "request", {"task": "ask", "origin": "pm", "state": "done", "created_at": NOW.isoformat()}, _TEST
        ).id
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        tuple(store.plugins.ops),
        Inputs(request, None, "", "", "trusted"),
        actor="assistant",
    )
    cs_id = apply_changeset(cs, [], ctx, run=None)
    return store.read().get("changeset", cs_id).data["ops"]


def test_a_report_to_the_maintainers_whose_content_is_a_rule_is_refused_and_a_real_one_is_not(env):
    _, cfg, store = env
    rule = {
        "op": "report.draft",
        "title": "Questions to other teams",
        "text": "From now on, rows scoped to another team should get no impact question unless they name our work.",
    }
    (refused,) = _apply(store, cfg, [rule])
    assert refused["status"] == "refused" and "propose it as a rule" in refused["reason"]
    assert store.read().list("report") == []
    real = {"op": "report.draft", "title": "No export", "text": "The person wanted a yearly summary file; none exists."}
    (kept,) = _apply(store, cfg, [real])
    assert kept["status"] == "applied" and len(store.read().list("report")) == 1


# ---- account independence --------------------------------------------------------------------------------------------


def test_what_a_correction_teaches_applies_on_a_command_line_agent_account(env, tmp_path):
    ws, cfg, store = env
    without_first_go(ws.config_dir)
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, "Interior files go to the editor first.", now=NOW)
    (queued,) = learning(store)
    answer = lesson_answer("go to the editor first")
    script = tmp_path / "agent.py"
    script.write_text(
        AGENT_STARTS + f"open(path, 'w', encoding='utf-8').write({json.dumps(answer)!r})\n",
        encoding="utf-8",
    )
    path = ws.config_dir / "ai.yaml"
    settings = yaml.safe_load(path.read_text(encoding="utf-8"))
    settings["providers"] = {
        "agent": {
            "adapter": "cli-agent",
            "flat_rate": True,
            "models": {"default": "agent-model"},
            "allowed_data": ["open", "internal", "restricted"],
            "timeout_seconds": 10,
            "agent": {"command": [sys.executable, str(script)], "output_via": "outbox"},
        }
    }
    settings["tiers"] = {tier: {"use": "agent/default", "fallback": []} for tier in ("routine", "deep")}
    path.write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf-8")
    agent_cfg = ws.config(env={})
    process(ws, store, agent_cfg, Router(agent_cfg, store, env={}), queued.id, now=NOW)
    (lesson,) = store.read().list("lesson")
    assert lesson.data["status"] == "active" and lesson.data["signal"] == store.read().list("signal")[0].id
    assert [r.data["provider"] for r in store.read().list("run") if r.data["task"] == learn.TASK] == ["agent"]


def second_project(store) -> tuple[str, str]:
    """A second project beside the fictional workspace's own (which the interior work is filed to): its id and name."""
    base = store.read().get("project", "PRJ-1").data["name"]
    name = f"{base} follow-up"
    with store.transaction() as tx:
        made = tx.create("project", {"name": name}, _TEST).id
    return made, name


def test_a_lesson_kept_for_a_project_the_correction_never_touched_goes_back_once(env):
    """A lesson limited to a project neither the corrected work nor the person's words name would be kept where it never
    came from and miss the work it is about, so it goes back once; scoped to the work's own project it is kept."""
    _, _, store = env
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, "Interior files go to the editor first.", now=NOW)
    (queued,) = learning(store)
    other, _ = second_project(store)
    stray = lesson_answer("go to the editor first", applies_to={"scope": "projects", "projects": [other]})
    own = lesson_answer("go to the editor first", applies_to={"scope": "projects", "projects": ["PRJ-1"]})
    asked = scripted(stray, own)
    run_learning(env, queued.id)
    assert len(asked) == 2 and f"applies_to.projects names {other}" in asked[1].request, "the answer went back once"
    (lesson,) = store.read().list("lesson")
    assert lesson.data["applies_to"]["projects"] == ["PRJ-1"]


def test_a_lesson_may_reach_a_project_the_persons_own_words_name(env):
    _, _, store = env
    other_id, other_name = second_project(store)
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, f"On {other_name} interior files go to the editor first.", now=NOW)
    (queued,) = learning(store)
    named = lesson_answer("go to the editor first", applies_to={"scope": "projects", "projects": [other_id]})
    asked = scripted(named)
    run_learning(env, queued.id)
    assert len(asked) == 1, "accepted at once"
    (lesson,) = store.read().list("lesson")
    assert lesson.data["applies_to"]["projects"] == [other_id]


def ask(to: str) -> dict:
    question = {"op": "question.add", "to": to, "kind": "question", "title": "What should I do instead with these?"}
    return {"summary": "Asking what the correction means.", "topic": "interior files", "ops": [question]}


def test_an_unclear_correction_asks_the_person_one_question_and_never_anyone_else(env):
    ws, cfg, store = env
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, "Not like that.", now=NOW)
    (queued,) = learning(store)
    scripted(ask("me"))
    run_learning(env, queued.id)
    assert [o["status"] for o in ops_of(store, queued.id)] == ["applied"]
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, "Not like that either.", now=NOW)
    (queued,) = [r for r in learning(store) if r.data["state"] != "done"]
    asked = scripted(ask(person("Editor")["full_name"]))
    run_learning(env, queued.id)
    assert len(asked) == 2 and "goes to the person who made it" in asked[1].request


def test_learning_from_the_persons_answer_to_that_question_asks_nothing_more(env):
    from engine.corrections import answered_assistant

    ws, cfg, store = env
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, "Not like that.", now=NOW)
    (queued,) = learning(store)
    scripted(ask("me"))
    run_learning(env, queued.id)
    (question,) = [q for q in store.read().list("question") if q.data["title"].startswith("What should I do instead")]
    assert answered_assistant(store, cfg, question.id, "They go to the editor before the printer.")
    (again,) = [r for r in learning(store) if r.data["state"] != "done"]
    asked = scripted(ask("me"), NOTHING)
    run_learning(env, again.id)
    assert len(asked) == 2 and "already answered" in asked[1].request


def test_nothing_learned_from_a_send_back_of_an_answer_that_recorded_nothing_goes_back_once(env):
    ws, cfg, store = env
    _, cs_id = read(env, "Yes, Friday works. I'll have it ready then.", NOTHING)
    send_back(store, cs_id, "We were discussing the revised proposal. 'It' means that proposal.", now=NOW)
    (queued,) = learning(store)
    asked = scripted(NOTHING)
    run_learning(env, queued.id)
    assert len(asked) == 2 and "missed something" in asked[1].request


def test_nothing_learned_from_a_send_back_of_an_answer_that_recorded_something_stands(env):
    ws, cfg, store = env
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, "Typo in the title.", now=NOW)
    (queued,) = learning(store)
    asked = scripted(NOTHING)
    run_learning(env, queued.id)
    assert len(asked) == 1


def test_a_lesson_from_a_correction_no_run_made_names_no_kind_of_work(env):
    ws, cfg, store = env
    with store.transaction() as tx:
        owner = [{"person": person("Editor")["id"]}]
        action = tx.create(
            "action", {"text": "Prepare the display boards", "status": "open", "owners": owner}, _TEST
        ).id
    signal(store, "dropped", [action], note="I called that work off. Stop chasing them for it.")
    (queued,) = learning(store)
    narrow = lesson_answer("I called that work off", applies_to={"task_kinds": ["follow-on"]})
    everywhere = lesson_answer("I called that work off")
    asked = scripted(narrow, everywhere)
    run_learning(env, queued.id)
    assert "No run of the assistant made the work corrected" in asked[0].request
    assert len(asked) == 2 and "name no kinds of work" in asked[1].request, "the answer went back once"


# ---- missed, declined and dropped are three signals ---------------------------------------------------------------


def an_action(store) -> str:
    with store.transaction() as tx:
        owner = [{"person": person("Editor")["id"]}]
        return tx.create("action", {"text": "Prepare the display boards", "status": "open", "owners": owner}, _TEST).id


def packet_of(env, kind: str, note: str | None) -> str:
    """The learning packet for one more correction of this kind, queued as it is recorded."""
    ws, cfg, store = env
    before = {r.id for r in learning(store)}
    signal(store, kind, [an_action(store)], note=note)
    (queued,) = [r for r in learning(store) if r.id not in before]
    return packets.build(ws, store, cfg, queued.id, NOW.date()).task.request


def test_the_packet_says_what_each_of_the_three_kinds_teaches(env):
    missed = packet_of(env, "missed", "Dana promised me the layout notes and nothing picked it up")
    assert "failed to find it" in missed and "teach what to look for and where, or ask" in missed
    assert "no longer needed" not in missed and "relevance or routing" not in missed
    declined = packet_of(env, "held_declined", "Add the display boards action")
    assert "not theirs, or not a promise" in declined and "teach relevance or routing" in declined
    assert "failed to find it" not in declined and "no longer needed" not in declined
    ending = packet_of(env, "held_declined", "action.close: Close the display boards")
    assert "kept open a to-do the assistant had held to end" in ending and "never relevance or routing" in ending
    assert "teach relevance or routing" not in ending, "a declined ending teaches what ends a promise"
    dropped = packet_of(env, "dropped", "The venue changed, so nothing is needed for any hall.")
    assert "no longer needed" in dropped and "not a mistake of the assistant's by itself" in dropped
    assert 'never "don\'t file this"' in dropped
    assert "covered elsewhere, called off, done by someone else" in dropped, "a reason that ends such work teaches"
    assert "<note>\nThe venue changed, so nothing is needed for any hall.\n</note>" in dropped, "their own words"
    assert "failed to find it" not in dropped and "relevance or routing" not in dropped


def test_the_prompt_tells_the_three_kinds_apart_and_a_drop_never_teaches_dont_file_this():
    from importlib import resources

    prompt = resources.files("engine.prompts").joinpath("learn-correction.md").read_text(encoding="utf-8")
    assert "*Missed*" in prompt and "*Declined*" in prompt and "*Dropped*" in prompt
    assert 'never "don\'t file this"' in prompt and "relevance or routing" in prompt


def test_a_drop_with_no_reason_is_not_queued_for_learning_and_one_with_a_reason_is(env):
    _, _, store = env
    for note in (None, "", "   \n"):
        signal(store, "dropped", [an_action(store)], note=note)
    assert learning(store) == [], "a drop with no reason of the person's own is not learned from"
    assert len([s for s in store.read().list("signal") if s.data["kind"] == "dropped"]) == 3, "the signals stay"
    reason = signal(store, "dropped", [an_action(store)], note="Called off with the venue.")
    (queued,) = learning(store)
    assert queued.data["about"] == {"kind": "signal", "id": reason}


def test_a_miss_and_a_declined_change_are_still_learned_from(env):
    _, _, store = env
    signal(store, "missed", [], note="Dana's layout notes were missed")
    signal(store, "held_declined", [an_action(store)], note="Add the display boards action")
    assert len(learning(store)) == 2


# ---- a note about one day stays that day (S-0010) --------------------------------------------------------------------


def _day_lesson(text: str) -> dict:
    return lesson_answer("go to the editor first", text=text, guard="Keep to what the person said.")


def _send_back_with(env, note: str, answers: list[dict]):
    cs_id, _, _ = interior(env)
    send_back(env[2], cs_id, note, now=NOW)
    (queued,) = learning(env[2])
    asked = scripted(*answers)
    run_learning(env, queued.id)
    return asked, env[2]


def test_a_lesson_that_turns_one_tuesday_into_every_tuesday_is_returned_once_and_no_more(env):
    note = "I'm unavailable after 9 that Tuesday, go to the editor first."
    asked, store = _send_back_with(env, note, [_day_lesson("Never schedule anything on Tuesdays after 9.")])
    assert len(asked) == 2, "it was returned once for a fix round, and no more"
    (lesson,) = store.read().list("lesson")
    assert lesson.data["status"] == "active", "a lint that still fails only warns, and a wrong one is taken out"


def test_a_lesson_that_keeps_to_the_one_day_passes_the_check(env):
    note = "I'm unavailable after 9 that Tuesday, go to the editor first."
    asked, store = _send_back_with(env, note, [_day_lesson("Interior files go to the editor on the day it is asked.")])
    assert len(asked) == 1 and len(store.read().list("lesson")) == 1


def test_a_note_that_says_the_day_repeats_may_teach_the_repeat(env):
    note = "I'm unavailable after 9 every Tuesday, go to the editor first."
    asked, store = _send_back_with(env, note, [_day_lesson("Never schedule anything on Tuesdays after 9.")])
    assert len(asked) == 1 and len(store.read().list("lesson")) == 1
