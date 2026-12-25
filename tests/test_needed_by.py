"""A question's "Needed by" and the order of Today's queue (design 5.1, 6.8, 7.7).

The queue orders what needs the person by when it needs them: a question's Needed by, a clash's start, a due day. A
decision that open work waits on names that work and takes its day. Lines with no time come after those with one; equal
times keep the group, then the kind. Needed by is set, corrected and cleared by the person (`record.edit`); the
assistant sets it only from words that say when, at their precision."""

from __future__ import annotations

from datetime import timedelta

import pytest

from engine import today_queue
from engine.applier import Context, Inputs, apply_as_person, apply_changeset, check
from engine.names import People
from engine.ops import CHANGESET
from engine.storage import WriteContext
from tests.test_day_capacity import NOW, build, connected, day, make, me
from tests.test_knowledge_records import request as make_request
from tests.test_queue_busy_day import _answer, _question, _reply


@pytest.fixture
def env(tmp_path):
    ws, cfg, store = build(tmp_path)
    yield ws, cfg, store
    store.close()


def _edit(store, cfg, qid, fields):
    version = store.read().get("question", qid).version
    op = {"op": "record.edit", "record": {"kind": "question", "id": qid}, "fields": fields, "read_version": version}
    apply_as_person(store, cfg, [op], "Change Needed by")
    return store.read().get("question", qid).data["needed_by"]


def _clash(store):
    connected(store, "a", "Standup", f"{day(0)}T09:45:00+00:00", f"{day(0)}T10:30:00+00:00")
    connected(store, "b", "Review", f"{day(0)}T10:00:00+00:00", f"{day(0)}T11:00:00+00:00")


def test_the_busy_day_orders_the_clash_then_the_noon_decision_with_its_held_reply_named_then_the_afternoon_question(
    env,
):
    ws, cfg, store = env
    pm = me(cfg)
    project = store.read().list("project")[0].id
    _clash(store)
    route = _question(store, pm, "Confirm the venue route", "question", project)
    decision = _question(store, pm, "Choose whether to accept the revised proof date", "decision", project)
    _edit(store, cfg, route, {"needed_by": f"{day(0)}T15:00"})
    _edit(store, cfg, decision, {"needed_by": f"{day(0)}T12:00"})
    held = _reply(store, pm, project, decision)
    lines = today_queue.queue(ws, store, cfg, NOW)
    mine = {None, decision, route}
    assert [
        (x.kind, x.question) for x in lines if x.kind in ("clash", "decision", "question") and x.question in mine
    ] == [
        ("clash", None),
        ("decision", decision),
        ("question", route),
    ]
    row = next(x for x in lines if x.question == decision)
    assert [(b["action"], b["text"]) for b in row.blocks] == [(held, "Reply to the printer")]
    assert [b for x in lines if x.question == route for b in x.blocks] == []
    # The held reply has no line of its own while the decision is open.
    assert not any(x.kind == "reply" for x in lines)


def test_an_untimed_line_needs_the_person_today_so_it_ranks_after_what_is_timed_earlier_and_before_what_is_timed_later(
    env,
):
    ws, cfg, store = env
    pm = me(cfg)
    project = store.read().list("project")[0].id
    plain = _question(store, pm, "Pick a colour", "question", project)
    soon = _question(store, pm, "Confirm the route", "question", project)
    choose = _question(store, pm, "Choose the printer", "decision", project)
    later = _question(store, pm, "Confirm next week's venue", "question", project)
    _edit(store, cfg, soon, {"needed_by": f"{day(0)}T14:00"})
    _edit(store, cfg, choose, {"needed_by": f"{day(0)}T14:00"})
    _edit(store, cfg, later, {"needed_by": day(7)})
    ids = (plain, soon, choose, later)
    # Timed earlier today first (equal times keep Decide, then the kind), then the untimed one, then next week's.
    assert [x.question for x in today_queue.queue(ws, store, cfg, NOW) if x.question in ids] == [
        choose,
        soon,
        plain,
        later,
    ]


def test_each_line_says_whether_it_ranks_ahead_of_an_undated_at_risk_row(
    env,
):
    ws, cfg, store = env
    pm = me(cfg)
    project = store.read().list("project")[0].id
    soon = _question(store, pm, "Confirm the route", "question", project)
    plain = _question(store, pm, "Choose the printer", "decision", project)
    later = _question(store, pm, "Confirm next week's venue", "question", project)
    _edit(store, cfg, soon, {"needed_by": f"{day(0)}T14:00"})
    _edit(store, cfg, later, {"needed_by": day(7)})
    flags = {x.question: x.ahead_of_undated_risk for x in today_queue.queue(ws, store, cfg, NOW) if x.question}
    # Timed today, and an undated decision (Decide comes before At risk at the same place), rank ahead of an undated
    # At-risk row; next week's question ranks after it.
    assert (flags[soon], flags[plain], flags[later]) == (True, True, False)


def test_a_day_only_needed_by_today_comes_before_an_untimed_line_and_tomorrows_after_it(env):
    ws, cfg, store = env
    pm = me(cfg)
    project = store.read().list("project")[0].id
    plain = _question(store, pm, "Pick a colour", "question", project)
    today = _question(store, pm, "Confirm the route", "question", project)
    tomorrow = _question(store, pm, "Confirm the venue", "question", project)
    _edit(store, cfg, today, {"needed_by": day(0)})
    _edit(store, cfg, tomorrow, {"needed_by": day(1)})
    assert [x.question for x in today_queue.queue(ws, store, cfg, NOW) if x.question in (plain, today, tomorrow)] == [
        today,
        plain,
        tomorrow,
    ]


def _stalled_request(store, pm, project, held_for_restart, reminder=None):
    """A queued request, about an action with a reminder time when one is given."""
    from engine.worker import RESTART_NEEDED

    fields = {"task": "notes", "origin": "input", "state": "queued", "created_at": NOW.isoformat()}
    if held_for_restart:
        fields["waiting"] = RESTART_NEEDED
    if reminder:
        action = make(
            store,
            "action",
            text="Send the proofs",
            owners=[{"person": pm}],
            status="open",
            project=project,
            remind_at=reminder,
        )
        fields["about"] = {"kind": "action", "id": action}
    return make(store, "request", **fields), (action if reminder else None)


def _order(ws, cfg, store, **more):
    return today_queue.queue(ws, store, cfg, NOW, **more)


@pytest.mark.parametrize("held", [False, True], ids=["stuck", "restart"])
def test_stopped_work_ranks_first_only_when_it_is_known_to_stall_work_due_before_the_clash(env, held):
    ws, cfg, store = env
    pm = me(cfg)
    project = store.read().list("project")[0].id
    _clash(store)
    kind = "restart" if held else "stuck"
    stuck = None if held else (NOW - timedelta(hours=2)).isoformat()
    # (a) A request about an action reminded at 9:15 is held up: the line takes that time, names it, comes first.
    _, action = _stalled_request(store, pm, project, held, reminder=f"{day(0)}T09:15:00+00:00")
    lines = _order(ws, cfg, store, stuck=stuck)
    keys = [x.kind for x in lines]
    line = next(x for x in lines if x.kind == kind)
    assert [b["action"] for b in line.blocks] == [action]
    assert line.needed_by is None and line.due is None
    assert keys.index(kind) < keys.index("clash")


@pytest.mark.parametrize("held", [False, True], ids=["stuck", "restart"])
def test_stopped_work_with_no_known_time_bound_work_takes_the_undated_place_after_the_clash_and_todays_timed_lines(
    env, held
):
    ws, cfg, store = env
    pm = me(cfg)
    project = store.read().list("project")[0].id
    _clash(store)
    noon = _question(store, pm, "Choose the printer", "decision", project)
    _edit(store, cfg, noon, {"needed_by": f"{day(0)}T12:00"})
    plain = _question(store, pm, "Pick a colour", "question", project)
    kind = "restart" if held else "stuck"
    _stalled_request(store, pm, project, held)
    lines = _order(ws, cfg, store, stuck=None if held else (NOW - timedelta(hours=2)).isoformat())
    line = next(x for x in lines if x.kind == kind)
    assert line.blocks == [] and line.needed_by is None and line.due is None
    order = [x.key for x in lines]
    clash = next(x.key for x in lines if x.kind == "clash")
    assert order.index(clash) < order.index(line.key)
    assert order.index(f"question:{noon}") < order.index(line.key)
    # Among the undated lines the group and kind order holds: the stopped line before a plain question.
    assert order.index(line.key) < order.index(f"question:{plain}")


def test_the_folder_handover_has_no_link_to_dated_work_so_it_takes_the_undated_place(env):
    ws, cfg, store = env
    _clash(store)
    lines = _order(ws, cfg, store, handover=("diverged", "Other computer"))
    order = [x.key for x in lines]
    clash = next(x.key for x in lines if x.kind == "clash")
    (handover,) = [x for x in lines if x.kind == "handover"]
    assert handover.blocks == [] and order.index(clash) < order.index("handover")


def test_a_paused_account_and_a_first_go_are_undated_and_never_outrank_the_clash(env):
    ws, cfg, store = env
    pm = me(cfg)
    project = store.read().list("project")[0].id
    _clash(store)
    noon = _question(store, pm, "Choose the printer", "decision", project)
    _edit(store, cfg, noon, {"needed_by": f"{day(0)}T12:00"})
    plain = _question(store, pm, "Pick a colour", "question", project)
    lines = _order(ws, cfg, store)
    paused = today_queue.Line(
        key="paused:a", group="risk", kind="paused", until=(NOW + timedelta(hours=5)).isoformat(), since=day(0)
    )
    first = today_queue.Line(key="first_go", group="decide", kind="first_go", since=day(0))
    here = today_queue.zone(cfg)
    end = today_queue._moment(NOW.astimezone(here).date().isoformat(), here) + 1
    order = [x.key for x in sorted([*lines, paused, first], key=lambda x: today_queue._rank(x, here, end))]
    clash = next(x.key for x in lines if x.kind == "clash")
    for undated in (paused, first):
        assert undated.needed_by is None and undated.due is None
        assert order.index(clash) < order.index(undated.key)
        assert order.index(f"question:{noon}") < order.index(undated.key)
    assert order.index(f"question:{plain}") < order.index(paused.key)


def test_a_decision_that_blocks_dated_work_takes_that_works_day(env):
    ws, cfg, store = env
    pm = me(cfg)
    project = store.read().list("project")[0].id
    later = _question(store, pm, "Confirm the route", "question", project)
    _edit(store, cfg, later, {"needed_by": f"{day(3)}"})
    blocker = _question(store, pm, "Choose the printer", "decision", project)
    make(
        store,
        "action",
        text="Send the files",
        owners=[{"person": pm}],
        status="open",
        due=day(1),
        project=project,
        on_hold={"waiting_for": "the printer decision", "since": day(0), "on": blocker},
    )
    assert [x.question for x in today_queue.queue(ws, store, cfg, NOW) if x.question in (later, blocker)] == [
        blocker,
        later,
    ]


def test_after_the_decision_is_answered_the_reply_has_its_own_row_and_the_decision_names_nothing(env):
    ws, cfg, store = env
    pm = me(cfg)
    project = store.read().list("project")[0].id
    decision = _question(store, pm, "Choose whether to accept the revised proof date", "decision", project)
    _reply(store, pm, project, decision)
    _answer(store, decision)
    lines = today_queue.queue(ws, store, cfg, NOW)
    assert not any(x.question == decision for x in lines)
    (reply,) = [x for x in lines if x.kind == "reply"]
    assert reply.reply_reviewed is False


def test_the_person_sets_corrects_and_clears_needed_by_and_a_day_stays_a_day(env):
    _, cfg, store = env
    pm = me(cfg)
    qid = _question(store, pm, "Choose", "decision", store.read().list("project")[0].id)
    assert _edit(store, cfg, qid, {"needed_by": day(2)}) == day(2)
    assert _edit(store, cfg, qid, {"needed_by": f"{day(2)}T11:30"}) == f"{day(2)}T11:30"
    assert _edit(store, cfg, qid, {"needed_by": None}) is None
    with pytest.raises(Exception, match="needed_by"):
        _edit(store, cfg, qid, {"needed_by": "soon"})


def _assistant(env, qid, value, quote, raw):
    _, cfg, store = env
    op = {
        "op": "record.set",
        "kind": "question",
        "id": qid,
        "field": "needed_by",
        "value": value,
        "evidence": {"quote": quote},
    }
    cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        tuple(store.plugins.ops),
        Inputs(make_request(store, "input", task="notes"), None, "", raw, "untrusted"),
    )
    return cs, ctx


def _made_question(store, pm, title, project):
    """A decision question the assistant made from an earlier mail: a later mail fills its date at once (one the
    person made waits for their Keep)."""
    with store.transaction() as tx:
        made = WriteContext("engine", "untrusted", "test.made")
        return tx.create(
            "question", dict(to=pm, title=title, kind="decision", status="open", projects=[project]), made
        ).id


def test_the_assistant_sets_it_only_from_words_that_say_when_and_at_their_precision(env):
    _, cfg, store = env
    qid = _made_question(store, me(cfg), "Choose", store.read().list("project")[0].id)
    raw = "We need your call on the proof date by Friday, please."
    quote = "by Friday"
    cs, ctx = _assistant(env, qid, day(4), quote, raw)
    assert [p.message for p in check(cs, ctx) if p.severity == "refuse"] == []
    apply_changeset(cs, [], ctx, run=None)
    assert store.read().get("question", qid).data["needed_by"] == day(4)
    # A time the words never gave is refused; a value already there is the person's to correct.
    other = _made_question(store, me(cfg), "Choose again", store.read().list("project")[0].id)
    cs, ctx = _assistant(env, other, f"{day(4)}T09:00", quote, raw)
    assert any("not a time" in p.message for p in check(cs, ctx) if p.severity == "refuse")
    cs, ctx = _assistant(env, qid, day(5), quote, raw)
    assert any("already set" in p.message for p in check(cs, ctx) if p.severity == "refuse")
    cs, ctx = _assistant(env, other, day(4), "by Monday", raw)
    assert any("isn't in the input" in p.message for p in check(cs, ctx) if p.severity == "refuse")


def test_the_record_form_draws_needed_by_as_a_day_with_an_optional_time_never_a_text_box(tmp_path):
    from fastapi.testclient import TestClient

    from api.app import create_app
    from engine.workspace import init_workspace
    from tests.conftest import DEMO_B

    ws = init_workspace(tmp_path / "api-ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/", "storage.backups.automatic": False})
    app = create_app(ws, cfg, "needed-by-token", ui_dist=tmp_path / "no-ui")
    with TestClient(app, headers={"Authorization": "Bearer needed-by-token"}) as client:
        fields = client.get("/api/kinds/question").json()["fields"]
    assert next(f for f in fields if f["name"] == "needed_by")["type"] == "day_or_time"


# ---- a named-side view uses only that side's held work ---------------------------------------------------------------


def _held_action(store, pm, project, text, hold_on, **more):
    return make(
        store,
        "action",
        text=text,
        owners=[{"person": pm}],
        status="open",
        reply_owed=True,
        project=project,
        reply="Dec 14 works for us.",
        on_hold={"waiting_for": "the decision", "since": day(0), "on": hold_on},
        **more,
    )


def _view(ws, cfg, store, side):
    """What a side's view shows for each line it draws (the screen leaves out other sides' lines): its place, the
    words it names and the time it is ranked by."""
    here = today_queue.zone(cfg)
    return [
        (x.key, [(b["text"], b.get("due")) for b in x.blocks], today_queue.needs_person_at(x, here))
        for x in today_queue.queue(ws, store, cfg, NOW, stuck=(NOW - timedelta(hours=2)).isoformat(), side=side)
        if side is None or (not x.side or x.side == side) and (not x.sides or side in x.sides)
    ]


def _two_sides(env):
    from tests.test_many_sides import add_side

    ws, cfg, store = env
    pm = me(cfg)
    a = next(p.id for p in store.read().list("project") if p.id == "PRJ-2")
    b = add_side(env, "Side B")
    decision_a = _question(store, pm, "Choose the proof date", "decision", a)
    _edit(store, cfg, decision_a, {"needed_by": f"{day(0)}T12:00"})
    decision_b = _question(store, pm, "Choose the cover", "decision", b)
    reply_a = _held_action(store, pm, a, "Reply to the A printer", decision_a)
    reply_b = _held_action(store, pm, b, "Reply to the B printer", decision_a, due=day(1))
    _held_action(store, pm, b, "Reply about the B cover", decision_b)
    for project, reminder, words in ((a, "10:30", "Send the A proofs"), (b, "09:15", "Send the B proofs")):
        action = make(
            store, "action", text=words, owners=[{"person": pm}], status="open", project=project,
            remind_at=f"{day(0)}T{reminder}:00+00:00",
        )  # fmt: skip
        make(store, "request", task="notes", origin="input", state="queued", created_at=NOW.isoformat(),
             about={"kind": "action", "id": action})  # fmt: skip
    return pm, a, b, decision_a, reply_a, reply_b


def test_a_side_view_names_ranks_and_times_a_row_by_that_sides_work_only_and_other_sides_changes_never_move_it(env):
    ws, cfg, store = env
    pm, a, b, decision_a, reply_a, reply_b = _two_sides(env)
    base = _view(ws, cfg, store, a)
    rows = {key: blocks for key, blocks, _ in base}
    # The decision names only its own side's held reply and is timed by its own Needed by, never the B reply's day.
    assert [t for t, _ in rows[f"question:{decision_a}"]] == ["Reply to the A printer"]
    here = today_queue.zone(cfg)
    assert dict((k, w) for k, _, w in base)[f"question:{decision_a}"] == today_queue._moment(f"{day(0)}T12:00", here)
    # The stuck line names only A's stalled work and is ranked by A's time.
    assert [t for t, _ in rows["stuck"]] == ["Send the A proofs"]
    # Everything names both.
    every = {k: b_ for k, b_, _ in _view(ws, cfg, store, None)}
    assert [t for t, _ in every[f"question:{decision_a}"]] == ["Reply to the A printer", "Reply to the B printer"]
    assert [t for t, _ in every["stuck"]] == ["Send the B proofs", "Send the A proofs"]
    # Other-side work added, renamed or rescheduled leaves A's view exactly as it was.
    new = _held_action(store, me(cfg), b, "Reply early on B", decision_a, due=day(-1))
    assert _view(ws, cfg, store, a) == base
    for fields in ({"text": "Reply to the renamed B printer"}, {"due": day(-3)}, {"due": day(5)}):
        with store.transaction() as tx:
            found = tx.get("action", reply_b)
            tx.update(
                "action", reply_b, fields, WriteContext(actor="pm", trust="trusted", op="t"), read_version=found.version
            )
        assert _view(ws, cfg, store, a) == base
    assert new
    # With no work of its own in scope a stopped line has no time and takes the undated place.
    with store.transaction() as tx:
        for stored in store.read().list("request"):
            tx.update(
                "request",
                stored.id,
                {"state": "done"},
                WriteContext(actor="pm", trust="trusted", op="t"),
                read_version=tx.get("request", stored.id).version,
            )
    only_b = _view(ws, cfg, store, a)
    assert dict((k, w) for k, _, w in only_b)["stuck"] is None


def test_the_send_hold_holds_in_every_view_while_the_decision_is_open_and_the_reply_then_needs_its_own_approval(
    env,
):
    from engine.applier import apply_as_person

    ws, cfg, store = env
    pm, a, b, decision_a, reply_a, reply_b = _two_sides(env)
    for side in (None, a, b):
        lines = today_queue.queue(ws, store, cfg, NOW, side=side)
        assert not any(x.kind == "reply" for x in lines)
    assert store.read().get("action", reply_b).data["reply_reviewed"] is False
    _answer(store, decision_a)
    for side in (None, b):
        lines = today_queue.queue(ws, store, cfg, NOW, side=side)
        assert {x.key for x in lines if x.kind == "reply"} >= {f"reply:{reply_b}"}
    # Released, the reply is still a draft: its approval is its own explicit act.
    assert store.read().get("action", reply_b).data["reply_reviewed"] is False
    apply_as_person(store, cfg, [{"op": "action.reply", "id": reply_b}], "Approve the reply")
    assert store.read().get("action", reply_b).data["reply_reviewed"] is True


def test_the_queue_route_passes_a_known_side_to_the_engine_and_refuses_an_unknown_one(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from api.app import create_app
    from engine.workspace import init_workspace
    from tests.conftest import DEMO_B

    ws = init_workspace(tmp_path / "api-ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/", "storage.backups.automatic": False})
    app = create_app(ws, cfg, "queue-side-token", ui_dist=tmp_path / "no-ui")
    seen = []
    real = today_queue.queue
    monkeypatch.setattr(today_queue, "queue", lambda *a, **k: seen.append(k.get("side")) or real(*a, **k))
    with TestClient(app, headers={"Authorization": "Bearer queue-side-token"}) as client:
        side = "PRJ-2"
        assert client.get("/api/today/queue", params={"side": side}).status_code == 200
        assert client.get("/api/today/queue", params={"side": "unassigned"}).status_code == 200
        assert client.get("/api/today/queue").status_code == 200
        refused = client.get("/api/today/queue", params={"side": "PRJ-nowhere"})
    assert refused.status_code == 422
    assert seen == [side, "unassigned", None]


# ---- one table of every kind of line --------------------------------------------------------------------------------


def test_every_kind_of_line_has_its_place_and_its_time_in_the_one_table():
    """S-2272: a kind left out of the table would sort by a guess. The parts a time is read from are the line's own."""
    from dataclasses import fields
    from typing import get_args

    from api.schemas import QueueLineView

    kinds = set(get_args(QueueLineView.model_fields["kind"].annotation))
    assert set(today_queue.KINDS) == kinds
    of_a_line = {f.name for f in fields(today_queue.Line)}
    for kind, row in today_queue.KINDS.items():
        assert isinstance(row.place, int | float), kind
        assert isinstance(row.time, tuple) and set(row.time) <= of_a_line, kind


def test_a_due_reminder_and_an_overdue_promise_come_before_undated_questions(env):
    ws, cfg, store = env
    pm = me(cfg)
    project = store.read().list("project")[0].id
    for n in range(3):
        _question(store, pm, f"Which paper for stand {n}?", "question", project)
    mine = {"owners": [{"person": pm}], "status": "open", "project": project}
    other = next(p.id for p in store.read().list("person") if p.id != pm)
    remind_at = (NOW - timedelta(minutes=5)).isoformat()
    make(store, "action", text="Call the bank", remind_at=remind_at, **mine)
    make(store, "action", text="Send the report", due=day(-10), promised_to=[other], **mine)
    make(store, "action", text="Water the plants", due=day(-1), **mine)
    lines = [x for x in today_queue.queue(ws, store, cfg, NOW) if x.kind in RANKED]
    assert [x.kind for x in lines] == ["promise", "overdue", "reminder", *["question"] * 3]


def test_a_reminder_ranks_by_its_moment_an_invitation_by_its_start_and_a_promise_by_its_day(env):
    _, cfg, _ = env
    here = today_queue.zone(cfg)
    soon, later = f"{day(0)}T10:00:00+00:00", f"{day(3)}T10:00:00+00:00"

    def at(kind, **said):
        return today_queue.needs_person_at(today_queue.Line(key="k", group="risk", kind=kind, **said), here)

    assert at("reminder", at=soon) == at("invitation", at=soon) == today_queue._moment(soon, here)
    assert at("reminder_digest", reminders=[{"at": later}, {"at": soon}]) == today_queue._moment(soon, here)
    assert at("promise", due=day(0)) == today_queue._moment(day(0), here)
    assert at("promise") is None and at("whose", due=day(0)) is None


RANKED = ("question", "promise", "overdue", "reminder")
