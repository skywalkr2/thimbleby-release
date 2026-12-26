"""The week's plan (design 6.32, the Monday briefing): the goals the person confirms and the message to whoever they
report to. Goals are the person's own words, between the fewest and the most the settings say, kept for the week with
Undo. The message is one request of a draft kind: estimated and held for the go like any other, filed as a pending
draft of the week's text, never sent, and copying it makes it the person's. Names and ids come from the fixtures; the
AI is the stub."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import brief, week_plan
from engine import packet as packets
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import Context, Inputs, apply_as_person, check
from engine.config.schema import Price
from engine.dispatcher import process
from engine.names import People
from engine.ops import CHANGESET
from engine.storage import Store, StoreError, WriteContext
from engine.tasks import task_kind
from engine.texts import read_text, versions
from engine.today import zone
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, without_first_go
from tests.test_many_sides import add_side

# A Monday afternoon on the person's clock (UTC here); the week runs Monday to Friday.
NOW = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)
TODAY = NOW.date()
_PM = WriteContext("pm", "trusted", "test.week")
TOKEN = "week-plan-token"
GOALS = ["Ship the proof", "Close the print order", "Plan the launch"]
REACH = {"how_to_reach": {"email": "lena@example.com"}}
DRAFT = "Hello,\n\nThe proof shipped. The print order closes Thursday.\n\nThank you.\n"


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    without_first_go(ws.config_dir)
    cfg = ws.config(env={"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC"})
    store = Store(ws.db_path, cfg=cfg)
    # The person has a job: the message to whoever they report to is offered to no one else.
    store.job = add_side((ws, cfg, store), "Weekday job", kind="job")
    yield ws, cfg, store
    store.close()
    set_responder(None)


def me(cfg) -> str:
    return cfg.workspace.user.person


def boss(store, name="Lena Fictional") -> str:
    """Someone on the job whom the person reports to."""
    with store.transaction() as tx:
        return tx.create("person", {"full_name": name, "stance": "report_to", "sides": [store.job], **REACH}, _PM).id


def plans(store) -> list:
    return store.read().list("week_plan")


# ---- the goals ------------------------------------------------------------------------------------------------------


def test_the_week_is_the_one_that_ends_on_the_last_working_day(env):
    _, cfg, _ = env
    assert week_plan.week_bounds(cfg, TODAY) == (TODAY, TODAY + timedelta(days=4))
    assert week_plan.week_bounds(cfg, TODAY + timedelta(days=4)) == (TODAY, TODAY + timedelta(days=4))
    # After the last working day the next week is the one that counts.
    saturday = TODAY + timedelta(days=5)
    assert week_plan.week_bounds(cfg, saturday) == (TODAY + timedelta(days=7), TODAY + timedelta(days=11))


def test_confirming_goals_keeps_them_for_the_week_as_the_persons_own_and_says_what_they_replaced(env):
    _, cfg, store = env
    assert week_plan.set_goals(store, cfg, [f"  {g}  " for g in GOALS], NOW) == []
    (plan,) = plans(store)
    assert plan.data["goals"] == GOALS and plan.data["person"] == me(cfg) and plan.data["week"] == TODAY.isoformat()
    assert plan.data["confirmed_at"]
    ledger = [r for r in store.read().ledger(kind="week_plan") if r["field"] == "goals"]
    assert {r["actor"] for r in ledger} == {"pm"}
    again = ["Ship the proof", "Plan the launch", "Print the flyers", "Call the venue"]
    assert week_plan.set_goals(store, cfg, again, NOW) == GOALS  # what Undo sends back
    assert len(plans(store)) == 1 and plans(store)[0].data["goals"] == again


def test_a_later_day_of_the_same_week_confirms_on_the_same_record(env):
    _, cfg, store = env
    week_plan.set_goals(store, cfg, GOALS, NOW)
    week_plan.set_goals(store, cfg, GOALS[::-1], NOW + timedelta(days=2))
    assert len(plans(store)) == 1 and plans(store)[0].data["goals"] == GOALS[::-1]
    week_plan.set_goals(store, cfg, GOALS, NOW + timedelta(days=7))
    assert len(plans(store)) == 2  # the next week is its own record


def test_one_goal_is_enough_for_a_week(env):
    _, cfg, store = env
    assert cfg.steward.brief.goals_min == 1
    assert week_plan.set_goals(store, cfg, GOALS[:1], NOW) == []
    assert plans(store)[0].data["goals"] == GOALS[:1]
    assert brief.build(*_brief_args(env), "monday").goals.goals == GOALS[:1]


def test_no_goal_or_more_than_the_most_is_refused_in_words_that_fit_the_number(env):
    from types import SimpleNamespace

    _, cfg, store = env

    def refusal(fewest, goals):
        rule = SimpleNamespace(goals_min=fewest, goals_max=5)
        with pytest.raises(week_plan.GoalsError) as refused:
            week_plan.cleaned(goals, SimpleNamespace(steward=SimpleNamespace(brief=rule)))
        return str(refused.value)

    assert refusal(2, GOALS[:1]) == "Give at least 2 goals for the week, or none to leave them out."
    assert "at most 5 goals" in refusal(1, [f"Goal {n}" for n in range(6)])
    assert plans(store) == []


def _brief_args(env):
    ws, cfg, store = env
    return ws, store, cfg, NOW


def test_fewer_goals_than_the_fewest_or_more_than_the_most_are_refused_with_the_reason(env):
    _, cfg, store = env
    rule = cfg.steward.brief
    rule.goals_min = 3
    with pytest.raises(week_plan.GoalsError, match=str(rule.goals_min)):
        week_plan.set_goals(store, cfg, GOALS[: rule.goals_min - 1], NOW)
    with pytest.raises(week_plan.GoalsError, match=str(rule.goals_max)):
        week_plan.set_goals(store, cfg, [f"Goal {n}" for n in range(rule.goals_max + 1)], NOW)
    assert plans(store) == []


def test_blank_and_repeated_goals_are_left_out_before_they_are_counted(env):
    _, cfg, store = env
    cfg.steward.brief.goals_min = 2
    with pytest.raises(week_plan.GoalsError):
        week_plan.set_goals(store, cfg, [GOALS[0], "  ", GOALS[0].upper()], NOW)
    week_plan.set_goals(store, cfg, [*GOALS, "", GOALS[1].lower()], NOW)
    assert plans(store)[0].data["goals"] == GOALS


def test_a_long_goal_is_cut_at_a_word_and_none_takes_the_goals_back_out(env):
    _, cfg, store = env
    long = " ".join(["word"] * 80)
    week_plan.set_goals(store, cfg, [long, *GOALS[:2]], NOW)
    assert len(plans(store)[0].data["goals"][0]) <= week_plan.GOAL_LIMIT
    assert week_plan.set_goals(store, cfg, [], NOW)[1:] == GOALS[:2]
    assert plans(store)[0].data["goals"] == [] and plans(store)[0].data["confirmed_at"] is None
    assert week_plan.goals_of(store.read(), me(cfg), TODAY) == []


# ---- who the message is for ----------------------------------------------------------------------------------------


def test_the_message_is_for_the_people_the_person_reports_to_and_nobody_else(env):
    _, cfg, store = env
    assert week_plan.report_to(store.read(), cfg) == []
    first = boss(store, "Lena Fictional")
    with store.transaction() as tx:
        tx.create("person", {"full_name": "Pat Fictional", "stance": "manage"}, _PM)
    second = boss(store, "Avi Fictional")
    assert week_plan.report_to(store.read(), cfg) == [second, first]  # by name


def test_asking_for_the_message_with_nobody_to_report_to_is_refused_and_makes_nothing(env):
    _, cfg, store = env
    with pytest.raises(StoreError, match="report to"):
        week_plan.ask_for_message(store, cfg, NOW)
    assert plans(store) == [] and [r for r in store.read().list("request") if r.data["task"] == week_plan.TASK] == []


def test_asking_queues_one_request_about_the_weeks_record_and_changes_nothing_else(env):
    _, cfg, store = env
    boss(store)
    request = week_plan.ask_for_message(store, cfg, NOW, note="  Keep it short.  ")
    (plan,) = plans(store)
    queued = store.read().get("request", request).data
    assert queued["about"] == {"kind": "week_plan", "id": plan.id} and queued["note"] == "Keep it short."
    assert (queued["origin"], queued["state"], queued["task"]) == ("pm", "queued", week_plan.TASK)
    assert plan.data["goals"] == [] and plan.data.get("message") is None
    with pytest.raises(StoreError, match="already"):
        week_plan.ask_for_message(store, cfg, NOW)


# ---- the kind and its packet ---------------------------------------------------------------------------------------


def test_the_kind_is_a_draft_on_the_weeks_message_text_started_by_the_person(env):
    kind = task_kind(week_plan.TASK)
    assert (kind.output, kind.on, kind.field, kind.ops) == ("draft", "week_plan", "message", ("text.draft",))


def plan_week(store):
    return date.fromisoformat(str(store.read().list("week_plan")[0].data["week"]))


def test_the_packet_has_the_weeks_facts_marked_as_data_after_the_stable_parts(env):
    ws, cfg, store = env
    boss(store, "Lena Fictional")
    mine = "Send the proof pages"
    with store.transaction() as tx:
        action = tx.create(
            "action",
            {
                "text": mine,
                "owners": [{"person": me(cfg)}],
                "due": (TODAY + timedelta(days=2)).isoformat(),
                "project": store.job,
            },
            _PM,
        ).id
    typed = "Book the dentist"
    week_plan.set_goals(store, cfg, [*GOALS, typed], NOW)
    # The goals the assistant offered from the job's to-do are placed on the job side; the one the person typed is not.
    with store.transaction() as tx:
        plan = tx.list("week_plan")[0]
        offer = [{"words": goal, "source": action} for goal in GOALS]
        tx.update("week_plan", plan.id, {"goals_offer": offer}, _PM, read_version=plan.version)
    assert week_plan.unplaced_goals(store.read(), cfg, me(cfg), plan_week(store)) == 1
    request = week_plan.ask_for_message(store, cfg, NOW, note="Keep it to three lines.")
    built = packets.build(ws, store, cfg, request, TODAY)
    text = built.task.request
    assert built.task.kind == week_plan.TASK and built.task.output == "text"
    assert built.about[0] == "week_plan" and built.untrusted_material and built.draft_base is None
    assert mine in text and all(goal in text for goal in GOALS) and "Lena Fictional" in text
    assert typed not in text  # nothing says which side a typed goal is on, so the job's message leaves it out
    assert "Keep it to three lines." in text and text.count("<untrusted") >= 1
    assert "<untrusted" not in built.task.stable and built.task.instructions.startswith("You are")
    assert built.knowledge is not None


def _todo(env, text, **more) -> str:
    _, cfg, store = env
    data = {"text": text, "owners": [{"person": me(cfg)}], "status": "open", "project": store.job, **more}
    with store.transaction() as tx:
        return tx.create("action", data, _PM).id


def _change(env, when, action, **fields) -> None:
    _, _, store = env
    store.clock = lambda: when.isoformat()
    with store.transaction() as tx:
        tx.update("action", action, fields, _PM, read_version=tx.get("action", action).version)


def _told(env, asked=NOW) -> str:
    """The week's facts in the packet of a message asked for at `asked`."""
    ws, cfg, store = env
    store.clock = lambda: asked.isoformat()
    request = week_plan.ask_for_message(store, cfg, asked)
    return packets.build(ws, store, cfg, request, asked.date()).task.request


def _part(text, heading) -> str:
    return text.partition(heading)[2].partition("\n\n")[0].partition("\n</untrusted>")[0]


def test_the_message_tells_a_manager_only_what_is_done_now_and_what_day_really_moved(env):
    """S-2241: a to-do opened again is not finished, and one made in the week, put back or given its first day is no
    date that moved."""
    _, _, store = env
    boss(store)
    before, lately = NOW - timedelta(days=20), NOW - timedelta(days=2)
    store.clock = lambda: before.isoformat()
    friday, later = (TODAY + timedelta(days=4)).isoformat(), (TODAY + timedelta(days=9)).isoformat()
    shipped, reopened = _todo(env, "Ship the proof"), _todo(env, "Close the order")
    moved, put_back = _todo(env, "Plan the launch", due=friday), _todo(env, "Book the hall", due=friday)
    first_day, unsure = _todo(env, "Pick a printer"), _todo(env, "Check the rates", due=friday, due_check=True)
    dropped = _todo(env, "Update the leaflet", due=friday)
    store.clock = lambda: lately.isoformat()
    _todo(env, "Made this week", due=friday)
    for one in (shipped, reopened):
        _change(env, lately, one, status="done")
    for one in (moved, put_back, unsure):
        _change(env, lately, one, due=later)
    _change(env, lately, first_day, due=friday)
    _change(env, lately, dropped, due=None)
    _change(env, lately + timedelta(hours=1), reopened, status="open")
    _change(env, lately + timedelta(hours=1), put_back, due=friday)
    text = _told(env)
    assert _part(text, "Finished in the last seven days:") == "\n- Ship the proof"
    assert sorted(_part(text, "Dates that moved in the last seven days:").strip().split("\n")) == [
        f"- Plan the launch (was due {friday}, now due {later})",
        f"- Update the leaflet (was due {friday}, now with no day)",
    ]


def test_a_week_in_which_nothing_was_finished_or_moved_says_neither(env):
    _, _, store = env
    boss(store)
    store.clock = lambda: (NOW - timedelta(days=1)).isoformat()
    _todo(env, "Made yesterday", due=(TODAY + timedelta(days=2)).isoformat())
    text = _told(env)
    assert "Finished in the last seven days" not in text and "Dates that moved" not in text
    assert "Made yesterday" in _part(text, "Promised for this week:")


def test_the_message_is_as_of_when_it_was_asked_for(env):
    """S-2245: asked for in the morning, it holds what was finished before the person asked and nothing later that
    morning."""
    _, _, store = env
    boss(store)
    store.clock = lambda: (NOW - timedelta(days=3)).isoformat()
    before_asking, after_asking = _todo(env, "Ship the proof"), _todo(env, "Close the order")
    _change(env, NOW - timedelta(hours=1), before_asking, status="done")
    _change(env, NOW + timedelta(hours=1), after_asking, status="done")
    assert _part(_told(env), "Finished in the last seven days:") == "\n- Ship the proof"


def test_the_message_is_written_from_the_jobs_side_alone(env):
    """Nothing of the person's own life or of a business of theirs is in what the message is written from: not a to-do,
    not a decision waiting, not a person on those sides."""
    ws, cfg, store = env
    boss(store, "Lena Fictional")
    personal = cfg.workspace.project.personal
    business = add_side(env, "Side business", kind="business")
    due = (TODAY + timedelta(days=2)).isoformat()
    words = {"job": "Send the weekly figures", "personal": "Book the dentist", "business": "Order the fabric"}
    with store.transaction() as tx:
        for side, home in (("job", store.job), ("personal", personal), ("business", business)):
            tx.create(
                "action", {"text": words[side], "owners": [{"person": me(cfg)}], "due": due, "project": home}, _PM
            )
        tx.create(
            "question",
            {"to": me(cfg), "title": "Which week suits the dentist?", "kind": "decision", "projects": [personal]},
            _PM,
        )
        tx.create("person", {"full_name": "Sister Fictional", "sides": [personal], "relation": "my sister"}, _PM)
    request = week_plan.ask_for_message(store, cfg, NOW)
    built = packets.build(ws, store, cfg, request, TODAY)
    everything = built.task.request + built.task.stable
    assert words["job"] in everything
    for left_out in (words["personal"], words["business"], "Which week suits the dentist?", "Sister Fictional"):
        assert left_out not in everything


def test_only_a_person_with_a_job_is_asked_who_they_report_to_and_only_among_the_people_on_it(tmp_path):
    from tests.e2e_just_me import the_person

    ws = init_workspace(tmp_path / "alone", git=False, you=the_person())
    cfg = ws.config(env={"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC"})
    store = Store(ws.db_path, cfg=cfg)
    try:
        personal = cfg.workspace.project.personal
        with store.transaction() as tx:
            sister = tx.create(
                "person", {"full_name": "Sister Fictional", "sides": [personal], "relation": "my sister"}, _PM
            ).id
        # Their own life alone: no message and nothing asked, whoever is on file.
        assert week_plan.message_of(store.read(), cfg, store, NOW) is None
        with pytest.raises(StoreError, match="job"):
            week_plan.ask_for_message(store, cfg, NOW)
        # A business of their own is nobody's job: still nothing asked.
        business = add_side((ws, cfg, store), "Side business", kind="business")
        assert week_plan.message_of(store.read(), cfg, store, NOW) is None
        # A job with nobody on it yet: nothing to pick from, so nothing asked.
        job = add_side((ws, cfg, store), "Weekday job", kind="job")
        assert week_plan.message_of(store.read(), cfg, store, NOW) is None
        # With people on the job, those and only those are offered: not the sister, not someone on the business.
        with store.transaction() as tx:
            lena = tx.create("person", {"full_name": "Lena Fictional", "role": "manager", "sides": [job]}, _PM).id
            pat = tx.create("person", {"full_name": "Pat Fictional", "role": "colleague", "sides": [job]}, _PM).id
            tx.create("person", {"full_name": "Supplier Fictional", "sides": [business]}, _PM)
        asked = week_plan.message_of(store.read(), cfg, store, NOW)
        assert asked.state == "ask" and asked.choices == (lena, pat) and sister not in asked.choices
    finally:
        store.close()


def test_a_packet_for_a_week_with_nobody_to_report_to_is_refused(env):
    ws, cfg, store = env
    someone = boss(store)
    request = week_plan.ask_for_message(store, cfg, NOW)
    with store.transaction() as tx:
        found = tx.get("person", someone)
        tx.update("person", someone, {"stance": "alongside"}, _PM, read_version=found.version)
    with pytest.raises(packets.PacketRefused, match="reports to"):
        packets.build(ws, store, cfg, request, TODAY)


# ---- the run, the draft and Copy ------------------------------------------------------------------------------------


def run(env, request_id: str):
    ws, cfg, store = env
    return process(ws, store, cfg, Router(cfg, store, env={}), request_id, now=NOW)


def drafted(env, text: str = DRAFT):
    _, cfg, store = env
    boss(store)
    asked: list = []
    set_responder(lambda task: asked.append(task) or text)
    request = week_plan.ask_for_message(store, cfg, NOW)
    run(env, request)
    return request, asked


def test_a_run_files_a_pending_draft_and_the_state_says_a_draft_waits_with_its_words(env):
    _, cfg, store = env
    request, asked = drafted(env)
    (plan,) = plans(store)
    (draft,) = versions(store.read(), "week_plan", plan.id, "message")
    assert (draft.data["status"], draft.data["source"]) == ("pending", "draft")
    assert plan.data.get("message") is None  # nothing is the person's text until they copy it
    message = week_plan.message_of(store.read(), cfg, store, NOW)
    assert (message.state, message.draft, message.text.strip()) == ("draft", draft.id, DRAFT.strip())
    assert message.to and asked and asked[0].kind == week_plan.TASK
    assert store.read().get("request", request).data["state"] == "review"
    assert store.read().list("run")[-1].data["knowledge"]  # the knowledge log, like every kind


def test_the_run_is_estimated_and_waits_for_the_go_above_the_amount_to_confirm(env):
    ws, cfg, store = env
    use = cfg.ai.tiers["routine"].use
    cfg.ai.prices[use] = Price(input_per_million=500_000.0, output_per_million=500_000.0)
    cfg.ai.budgets.per_run_usd = 1000.0
    cfg.ai.budgets.confirm_above_usd = 0.0
    boss(store)
    asked: list = []
    set_responder(lambda task: asked.append(task) or DRAFT)
    request = week_plan.ask_for_message(store, cfg, NOW)
    assert week_plan.message_of(store.read(), cfg, store, NOW).state == "working"
    run(env, request)
    held = store.read().get("request", request).data
    assert (held["state"], held["approval"]) == ("needs_you", "required") and held["estimate_usd"] > 0
    assert asked == []
    message = week_plan.message_of(store.read(), cfg, store, NOW)
    assert (message.state, message.estimate_usd) == ("needs_go", held["estimate_usd"])


def test_a_draft_that_stopped_says_why_and_asking_again_takes_its_place(env):
    """The tries at the draft all come back unreadable: the briefing says so, and the person's next press works."""
    _, cfg, store = env
    boss(store)
    cfg.dispatch.retries = 0
    set_responder(lambda task: "")
    first = week_plan.ask_for_message(store, cfg, NOW, note="Keep it short.")
    run(env, first)
    held = store.read().get("request", first).data
    assert held["state"] == "needs_you" and held.get("approval") != "required"
    message = state_of(cfg, store)
    assert (message.state, message.why) == ("stopped", held["waiting"]) and message.why
    again = week_plan.ask_for_message(store, cfg, NOW + timedelta(minutes=5))
    old = store.read().get("request", first).data
    assert (old["state"], old["superseded_by"]) == ("done", again)
    assert store.read().get("request", again).data["note"] == "Keep it short."  # what they said for it is kept
    assert state_of(cfg, store).state == "working"
    with pytest.raises(StoreError, match="already has"):
        week_plan.ask_for_message(store, cfg, NOW + timedelta(minutes=6))
    # Only the new one waits or runs; the one it replaced can't be started again.
    assert [r.id for r in store.read().list("request") if r.data["state"] != "done"] == [again]
    set_responder(lambda task: DRAFT)
    run(env, first)
    assert state_of(cfg, store).state == "working"
    run(env, again)
    assert state_of(cfg, store).state == "draft"
    assert len([v for v in versions(store.read(), "week_plan", plans(store)[0].id, "message")]) == 1


def test_copying_the_message_makes_the_draft_the_persons_and_the_state_says_kept(env):
    _, cfg, store = env
    drafted(env)
    assert week_plan.copied(store, cfg, NOW) is True
    (plan,) = plans(store)
    assert read_text(store, plan.data["message"]).strip() == DRAFT.strip()
    message = week_plan.message_of(store.read(), cfg, store, NOW)
    assert (message.state, message.text.strip()) == ("kept", DRAFT.strip())
    assert week_plan.copied(store, cfg, NOW) is False  # nothing is waiting any more
    assert store.read().list("signal") == []  # copying as it is corrects nothing


def to_send(cfg, store, lena: str) -> dict:
    """The op the briefing's Review before sending makes."""
    message = week_plan.message_of(store.read(), cfg, store, NOW)
    recipient = {"person": lena, "kind": "email", "role": "to"}
    return {
        "op": "act.draft",
        "channel": "copy",
        "target": {"kind": "message", "action": "send", "recipients": [recipient]},
        "parts": {"subject": "My week", "body": message.text},
        "week": message.week,
    }


def state_of(cfg, store):
    return week_plan.message_of(store.read(), cfg, store, NOW)


def test_the_message_drafted_to_go_out_names_the_week_and_the_briefing_says_it_waits_then_that_it_went(env):
    _, cfg, store = env
    drafted(env)
    (lena,) = week_plan.report_to(store.read(), cfg)
    op = to_send(cfg, store, lena)
    apply_as_person(store, cfg, [op], "Drafted an act")
    (act,) = store.read().list("act")
    assert act.data["week"] == plans(store)[0].id
    waiting = state_of(cfg, store)
    assert (waiting.state, waiting.act, waiting.sent_at) == ("waiting", act.id, None)
    assert waiting.text.strip() == DRAFT.strip()
    # A second one for the same week is refused while the first waits, and nothing is made.
    with pytest.raises(StoreError, match="already waiting to go out"):
        apply_as_person(store, cfg, [op], "Drafted an act")
    assert len(store.read().list("act")) == 1

    def stands(status: str, **more) -> None:
        with store.transaction() as tx:
            now = tx.get("act", act.id)
            tx.update("act", act.id, {"status": status, **more}, _PM, read_version=now.version)

    # Each still needs the person or the app, and the briefing says which it is, with the reason where there is one.
    refused = {"kind": "refused", "reason": "The address was refused.", "at": NOW.isoformat()}
    for status, more, why in (
        ("approved", {}, None),
        ("sending", {}, None),
        ("stale", {}, None),
        ("failed", {"failure": refused}, "The address was refused."),
        ("uncertain", {"failure": None, "uncertain_reason": "The answer was lost."}, "The answer was lost."),
    ):
        stands(status, **more)
        now = state_of(cfg, store)
        assert (now.state, now.act_status, now.why) == ("waiting", status, why)
        with pytest.raises(StoreError, match="already waiting to go out"):
            apply_as_person(store, cfg, [op], "Drafted an act")
    stands("sent", sent_at=NOW.isoformat(), sent_by="person")
    sent = state_of(cfg, store)
    assert (sent.state, sent.act) == ("sent", act.id) and datetime.fromisoformat(sent.sent_at) == NOW
    with pytest.raises(StoreError, match="already went out"):
        apply_as_person(store, cfg, [op], "Drafted an act")


def test_taking_the_message_back_puts_the_briefing_back_on_its_draft_and_it_can_be_sent_again(env):
    _, cfg, store = env
    drafted(env)
    (lena,) = week_plan.report_to(store.read(), cfg)
    op = to_send(cfg, store, lena)
    apply_as_person(store, cfg, [op], "Drafted an act")
    (act,) = store.read().list("act")
    apply_as_person(store, cfg, [{"op": "act.withdraw", "id": act.id}], "Taken back")
    assert (state_of(cfg, store).state, state_of(cfg, store).act) == ("draft", None)
    apply_as_person(store, cfg, [op], "Drafted an act")
    assert state_of(cfg, store).state == "waiting"


def test_only_the_person_drafts_the_weeks_message_and_only_for_a_week_that_is_there(env):
    """The assistant, an add-on and the engine never say a message is the week's, so none of them can make the briefing
    say it is on its way or was sent."""
    ws, cfg, store = env
    drafted(env)
    (lena,) = week_plan.report_to(store.read(), cfg)
    op = to_send(cfg, store, lena)
    with pytest.raises(StoreError, match="gone"):
        apply_as_person(store, cfg, [{**op, "week": "WEEK-nowhere"}], "Drafted an act")
    changeset = CHANGESET.validate_python({"summary": "A message.", "ops": [op]})
    for actor in ("assistant", "engine"):
        ctx = Context(
            store=store,
            cfg=cfg,
            people=People(store, cfg),
            allowed_ops=("act.draft",),
            inputs=Inputs(None, None, "", "A note.", "trusted"),
            actor=actor,
        )
        assert "act-week" in {p.check for p in check(changeset, ctx) if p.severity == "refuse"}, actor
    assert store.read().list("act") == []


def test_setting_the_draft_aside_is_a_signal_and_the_message_can_be_asked_for_again(env):
    _, cfg, store = env
    drafted(env)
    (plan,) = plans(store)
    (draft,) = versions(store.read(), "week_plan", plan.id, "message")
    found = store.read().get("text_version", draft.id)
    apply_as_person(
        store, cfg, [{"op": "text.discard", "version": draft.id, "read_version": found.version}], "Set aside"
    )
    (signal,) = store.read().list("signal")
    assert signal.data["kind"] == "dropped" and signal.data["refs"] == [plan.id]
    assert week_plan.message_of(store.read(), cfg, store, NOW).state == "none"
    week_plan.ask_for_message(store, cfg, NOW)


def test_a_draft_waiting_is_not_asked_for_again(env):
    _, cfg, store = env
    drafted(env)
    with pytest.raises(StoreError, match="already"):
        week_plan.ask_for_message(store, cfg, NOW)


# ---- the routes ---------------------------------------------------------------------------------------------------


@pytest.fixture
def client(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    without_first_go(ws.config_dir)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui")
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as http:
        # The person has a job, set up as setup sets it up; the running app takes the side in as its own loop does.
        made = http.post("/api/setup/business", json={"name": "Weekday job", "kind": "job"})
        assert made.status_code == 200, made.text
        app.state.worker.apply_live()
        app.state.store.job = made.json()["project"]
        yield http, app.state.store, ws
    set_responder(None)


def test_the_goal_route_confirms_answers_with_what_it_replaced_and_explains_a_refusal(client):
    http, store, _ = client
    save = lambda goals, seen: http.put("/api/brief/goals", json={"goals": goals, "seen": seen})  # noqa: E731
    first = save([f" {g} " for g in GOALS], [])
    assert first.status_code == 200 and first.json() == {"previous": [], "goals": GOALS}
    second = save(GOALS[::-1], GOALS)
    assert second.json() == {"previous": GOALS, "goals": GOALS[::-1]}
    refused = save([f"Goal {n}" for n in range(6)], GOALS[::-1])
    assert refused.status_code == 422 and "at most" in refused.json()["detail"]
    undone = save(second.json()["previous"], second.json()["goals"])
    assert undone.json() == {"previous": GOALS[::-1], "goals": GOALS}


def test_goals_saved_somewhere_else_are_never_written_over_by_a_page_that_never_saw_them(client):
    """The page was opened on the offer; another window then confirmed goals of its own (S-2558)."""
    http, store, _ = client
    page = http.get("/api/brief", params={"form": "monday"}).json()["goals"]
    assert page["confirmed"] is False
    save = lambda goals, seen, week: http.put(  # noqa: E731
        "/api/brief/goals", json={"goals": goals, "seen": seen, "week": week}
    )
    assert save(["My saved goal"], [], page["first"]).status_code == 200
    late = save(["Offer A"], [], page["first"])
    assert late.status_code == 409 and late.headers["X-Cockpit-Needs"] == "look-again"
    now = http.get("/api/brief", params={"form": "monday"}).json()["goals"]
    assert now["goals"] == ["My saved goal"]
    # On the goals as they are now it is the person's own choice, and its Undo puts them back.
    kept = save(["Offer A"], now["goals"], page["first"]).json()
    assert save(kept["previous"], kept["goals"], page["first"]).json()["goals"] == ["My saved goal"]
    # A page left open from the week before never sets this week's goals.
    before = (date.fromisoformat(page["first"]) - timedelta(days=7)).isoformat()
    assert save(["Offer A"], ["My saved goal"], before).status_code == 409
    assert http.put("/api/brief/goals", json={"goals": ["Offer A"]}).status_code == 422


def test_the_brief_route_names_the_form_the_goals_and_the_message_state(client):
    http, store, ws = client
    with store.transaction() as tx:
        tx.create("person", {"full_name": "Quinn Fictional", "role": "manager", "sides": [store.job]}, _PM)
    monday = http.get("/api/brief", params={"form": "monday"})
    assert monday.status_code == 200
    body = monday.json()
    assert body["form"] == "monday" and body["goals"]["confirmed"] is False
    assert body["message"]["state"] == "ask" and body["message"]["to"] == []
    # The choices are the people on the job, each with the part they have there.
    assert [(c["name"], c["role"]) for c in body["message"]["choices"]] == [("Quinn Fictional", "manager")]
    morning = http.get("/api/brief", params={"form": "morning"}).json()
    assert morning["form"] == "morning" and morning["goals"] is None
    assert http.get("/api/brief", params={"form": "noon"}).status_code == 422
    with store.transaction() as tx:
        tx.create("person", {"full_name": "Lena Fictional", "stance": "report_to", "sides": [store.job]}, _PM)
    asked = http.post("/api/brief/message", json={"note": "Short."})
    assert asked.status_code == 200 and asked.json()["request"]
    again = http.post("/api/brief/message", json={})
    assert again.status_code == 409
    body = http.get("/api/brief", params={"form": "monday"}).json()
    assert (
        body["message"]["state"] in ("working", "needs_go", "draft")
        and body["message"]["to"][0]["name"] == "Lena Fictional"
    )


def test_a_double_press_of_send_makes_one_message_and_the_briefing_names_the_one_that_waits(client):
    http, store, ws = client
    with store.transaction() as tx:
        who = {"full_name": "Lena Fictional", "stance": "report_to", "sides": [store.job], **REACH}
        lena = tx.create("person", who, _PM).id
        week, _ = week_plan.week_bounds(store.plugins.cfg, datetime.now(zone(store.plugins.cfg)).date())
        person = store.plugins.cfg.workspace.user.person
        plan = tx.create("week_plan", {"person": person, "week": week.isoformat()}, _PM).id
    recipient = {"person": lena, "kind": "email", "role": "to"}
    body = {
        "kind": "message",
        "action": "send",
        "week": plan,
        "recipients": [recipient],
        "parts": {"subject": "My week", "body": DRAFT},
    }
    first, second = http.post("/api/acts", json=body), http.post("/api/acts", json=body)
    assert first.status_code == second.status_code == 200, (first.text, second.text)
    assert first.json()["id"] == second.json()["id"] and len(store.read().list("act")) == 1
    message = http.get("/api/brief", params={"form": "monday"}).json()["message"]
    assert (message["state"], message["act"], message["week"]) == ("waiting", first.json()["id"], plan)
    assert (message["act_status"], message["why"]) == ("draft", None)


def test_copying_with_no_message_waiting_is_refused(client):
    http, _, _ = client
    assert http.post("/api/brief/message/copied").status_code == 409


def test_asking_for_a_message_with_nobody_to_report_to_is_refused_on_the_route(client):
    http, _, _ = client
    assert http.post("/api/brief/message", json={}).status_code == 409


# ---- asking once who the message is for ------------------------------------------------------------------------------


def test_choosing_who_the_person_reports_to_marks_them_as_the_persons_own_change_with_undo(env):
    _, cfg, store = env
    with store.transaction() as tx:
        lena = tx.create("person", {"full_name": "Lena Fictional", "sides": [store.job]}, _PM).id
    changeset = week_plan.set_report_to(store, cfg, lena)
    assert week_plan.report_to(store.read(), cfg) == [lena]
    entry = next(e for e in store.read().changes_of(changeset) if e["field"] == "stance")
    assert (entry["actor"], entry["after"]) == ("pm", "report_to")
    from engine.applier import undo

    undo(store, changeset)
    assert week_plan.report_to(store.read(), cfg) == []


def test_the_person_cannot_be_the_one_they_report_to_and_a_stranger_is_refused(env):
    _, cfg, store = env
    with pytest.raises(StoreError, match="report"):
        week_plan.set_report_to(store, cfg, me(cfg))
    with pytest.raises(StoreError, match="report"):
        week_plan.set_report_to(store, cfg, "PER-9999")


def test_the_who_route_marks_a_person_or_says_nobody_and_both_can_be_taken_back(client):
    http, store, _ = client
    with store.transaction() as tx:
        lena = tx.create("person", {"full_name": "Lena Fictional", "sides": [store.job]}, _PM).id
    asking = http.get("/api/brief", params={"form": "monday"}).json()["message"]
    assert asking["state"] == "ask" and lena in [c["person"] for c in asking["choices"]]
    nobody = http.post("/api/brief/message/for", json={"nobody": True})
    assert nobody.status_code == 200 and nobody.json()["changeset"] is None
    assert http.get("/api/brief", params={"form": "monday"}).json()["message"] is None
    assert http.post("/api/brief/message/for", json={"nobody": False}).status_code == 200
    assert http.get("/api/brief", params={"form": "monday"}).json()["message"]["state"] == "ask"
    chosen = http.post("/api/brief/message/for", json={"person": lena})
    assert chosen.status_code == 200 and chosen.json()["changeset"]
    after = http.get("/api/brief", params={"form": "monday"}).json()["message"]
    assert after["state"] == "none" and [p["person"] for p in after["to"]] == [lena]
    assert http.post("/api/brief/message/for", json={"person": "PER-9999"}).status_code == 409
    assert http.post("/api/brief/message/for", json={}).status_code == 422
