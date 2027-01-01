"""Server-known provenance, the level it sets and side-bound packets (design 6.18, Part 12): a packet about one side's
item carries no other side's items, work derived from restricted mail is admitted as restricted, and an Ask that spans
sides makes no outward content. Every test reads the packet text or the admitted level; tokens and ids come from
`tests/trust_fixture.py`."""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest

from engine import action_work, facts_tidy, follow_on, meeting_prep, provenance
from engine import packet as packets
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.dispatcher import _data_level, process
from engine.intake import hand_in
from engine.ops import OP_MODELS
from engine.storage import WriteContext
from tests import trust_fixture as shared
from tests.trust_fixture import GENERAL_TOKEN, JOB_TOKEN, PERSONAL_TOKEN, TODAY, TOKENS, make, other_tokens

# The workspace fixtures the sides tests build: each test here works on its own copy.
base, env, four = shared.base, shared.env, shared.four

NOW = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)


def ops_in(schema) -> set[str]:
    """The op names an output schema offers: every value an `op` field is limited to."""
    found: set[str] = set()

    def walk(node) -> None:
        if isinstance(node, dict):
            op = (node.get("properties") or {}).get("op")
            if isinstance(op, dict):
                found.update([op["const"]] if "const" in op else op.get("enum", []))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(schema)
    return found


def text_of(packet) -> str:
    return packet.task.stable + "\n" + packet.task.request


def restrict_accounts(cfg, allowed=("open", "internal")) -> None:
    for account in cfg.ai.providers.values():
        account.allowed_data = list(allowed)


@pytest.fixture(autouse=True)
def _no_responder():
    yield
    set_responder(None)


# ---- the requests, one for each kind of work, about a side's item --------------------------------------------------


def event_of(f, side: str, **more) -> str:
    return make(
        f.store,
        "event",
        title=f"{TOKENS[side]} planning",
        start="2026-10-26",
        project=f.held[side].project,
        trust="trusted",
        **more,
    )


def notes(f, side: str) -> str:
    handed = hand_in(
        f.ws, f.store, note="Look", pasted="Please reply about the timesheet.", project=f.held[side].project, cfg=f.cfg
    )
    return handed.request


def work_on_action(f, side: str) -> str:
    return action_work.hand_over(f.store, f.held[side].action)


def prep(f, side: str) -> str:
    return meeting_prep.ask_for_note(f.store, event_of(f, side))


def after_a_move(f, side: str) -> str:
    from engine.applier import apply_as_person

    entry = event_of(f, side)
    op = {
        "op": "record.edit",
        "record": {"kind": "event", "id": entry},
        "fields": {"start": "2026-10-27"},
        "read_version": f.store.read().get("event", entry).version,
    }
    apply_as_person(f.store, f.cfg, [op], "Changed on screen")
    (queued,) = [r for r in f.store.read().list("request") if r.data["task"] == follow_on.TASK]
    return queued.id


def reading_arrival(f, side: str) -> str:
    entry = event_of(f, side, delivery={"carrier": "A carrier", "tracking": "T-1", "dated": False})
    return make(
        f.store,
        "request",
        task="read-arrival",
        about={"kind": "event", "id": entry},
        note=f"{TOKENS[side]} parcel page",
        origin="schedule",
        state="queued",
        created_at=NOW.isoformat(),
    )


def guessing_fit(f, side: str) -> str:
    held = f.held[side]
    taught = make(
        f.store,
        "lesson",
        text="Sending the invoices is the bookkeeper's work",
        status="active",
        kept_at=NOW.isoformat(),
        activated="correction",
        guess_until_kept=True,
        kind_of_work="sending invoices",
        origin="person",
        learned_at=NOW.isoformat(),
        applies_to={"people": [held.person]},
    )
    return make(
        f.store,
        "request",
        task="guess-fit",
        about={"kind": "action", "id": held.action},
        pairs=[{"action": held.action, "entry": taught}],
        origin="schedule",
        state="queued",
        created_at=NOW.isoformat(),
    )


def tidying(f, side: str, source: str | None = None) -> str:
    """The look at facts on file twice, over one side's own: its fact, and the same said again."""
    said = f"{TOKENS[side]} was mentioned at the market stall"
    project = f.held[side].project
    fact = {"text": said, "project": project, "trust": "untrusted", "basis": "said", "source": source}
    with f.store.transaction() as tx:
        for _ in range(2):
            tx.create("fact", fact, WriteContext("assistant", "untrusted", "test.trust"))
    made = {f.store.read().get("request", r).data["about"]["id"]: r for r in facts_tidy.queue(f.store, f.cfg, NOW)}
    return made[project]


def ask_scoped(f, side: str) -> str:
    return make(
        f.store,
        "request",
        task="ask",
        note="What is open?",
        side=f.held[side].project,
        origin="pm",
        state="queued",
        created_at=NOW.isoformat(),
    )


KINDS = {
    "notes": notes,
    "action-work": work_on_action,
    "meeting-prep": prep,
    "follow-on": after_a_move,
    "read-arrival": reading_arrival,
    "guess-fit": guessing_fit,
    "tidy-facts": tidying,
    "ask scoped to a side": ask_scoped,
}


def build(f, request_id: str):
    return packets.build(f.ws, f.store, f.cfg, request_id, TODAY)


# ---- T4, T7: a job item's packet holds the job's words and no other side's ----------------------------------------


@pytest.mark.parametrize("name", list(KINDS))
def test_a_job_items_packet_holds_the_jobs_words_and_no_other_sides(four, name):
    text = text_of(build(four, KINDS[name](four, "job")))
    assert JOB_TOKEN in text
    for token in other_tokens("job"):
        assert token not in text, f"{token} reached the {name} packet"


def test_what_the_person_wrote_for_no_project_stays_in_a_bound_packet(four):
    assert GENERAL_TOKEN in text_of(build(four, notes(four, "job")))


@pytest.mark.parametrize("side", list(TOKENS))
def test_each_sides_notes_packet_holds_its_own_words_and_no_other_sides(four, side):
    text = text_of(build(four, notes(four, side)))
    assert TOKENS[side] in text
    assert not [t for t in other_tokens(side) if t in text]


def test_the_people_and_projects_of_other_sides_stay_out_of_a_bound_packet(four):
    text = text_of(build(four, notes(four, "job")))

    def named(record_id: str) -> bool:
        return re.search(rf"\b{re.escape(record_id)}\b", text) is not None

    for side in ("personal", "biza", "bizb"):
        assert not named(four.held[side].person) and not named(four.held[side].project)
    assert named(four.held["job"].person) and named(four.held["job"].project)


def test_calendar_entries_of_other_sides_stay_out_of_a_bound_packet(four):
    for side in TOKENS:
        event_of(four, side)
    text = text_of(build(four, notes(four, "job")))
    assert f"{JOB_TOKEN} planning" in text
    assert not [t for t in other_tokens("job") if f"{t} planning" in text]


def test_an_item_filed_on_no_side_is_left_out_of_a_bound_packet(four):
    loose = make(four.store, "project", name="Loose top project")
    make(four.store, "action", text="LOOSE-TOKEN on no side", owners=[{"person": four.me}], project=loose)
    assert "LOOSE-TOKEN" not in text_of(build(four, notes(four, "job")))


def test_a_source_serving_two_sides_carries_both_and_no_third(four):
    served = make(
        four.store,
        "source",
        received_at="2026-10-19T09:00:00+00:00",
        kind="mail",
        title="both",
        content_hash="b" * 64,
        trust="untrusted",
        sensitivity="internal",
        projects=[four.held["job"].project, four.held["biza"].project],
    )
    request = make(
        four.store, "request", task="notes", source=served, origin="input", state="queued", created_at=NOW.isoformat()
    )
    packet = build(four, request)
    text = text_of(packet)
    assert JOB_TOKEN in text and "BIZA-TOKEN" in text
    assert "BIZB-TOKEN" not in text and PERSONAL_TOKEN not in text
    assert packet.provenance.sides == tuple(four.ids[s] for s in ("biza", "job"))


# ---- T5: private Ask and outward drafting are distinct ------------------------------------------------------------


def test_an_unscoped_ask_sees_every_side_and_offers_no_outward_op(four):
    request = make(
        four.store, "request", task="ask", note="What is open?", origin="pm", state="queued", created_at=NOW.isoformat()
    )
    packet = build(four, request)
    text = text_of(packet)
    assert all(token in text for token in TOKENS.values())
    offered = ops_in(packet.task.output_schema)
    assert "answer" in offered
    assert provenance.OUTWARD_OPS & offered == {provenance.OWN_QUESTION_OP}  # to the person alone
    left_out = provenance.OUTWARD_OPS - offered
    assert not [op for op in left_out & set(OP_MODELS) if f'"op": "{op}"' in packet.task.stable]


def test_an_ask_scoped_to_a_side_keeps_its_outward_ops(four):
    packet = build(four, ask_scoped(four, "job"))
    assert {"act.draft", "question.add"} <= ops_in(packet.task.output_schema)


def test_an_unscoped_asks_run_may_not_use_an_outward_op(four):
    request = make(
        four.store,
        "request",
        task="ask",
        note="Reply to the colleague",
        origin="pm",
        state="queued",
        created_at=NOW.isoformat(),
    )
    allowed = provenance.offered_ops(
        four.store,
        four.cfg,
        four.store.read().get("request", request).data,
        "ask",
        ("answer", "act.draft", "question.add"),
    )
    assert allowed == ("answer",)
    scoped = four.store.read().get("request", ask_scoped(four, "job")).data
    assert provenance.offered_ops(four.store, four.cfg, scoped, "ask", ("answer", "act.draft")) == (
        "answer",
        "act.draft",
    )


def test_the_ask_route_carries_the_side(four):
    from fastapi.testclient import TestClient

    from api.app import create_app

    four.store.close()
    client = TestClient(create_app(four.ws, four.cfg, "t", start_worker=False))
    client.headers["Authorization"] = "Bearer t"
    api = four.cfg.server.base_path.rstrip("/") + "/api"
    made = client.post(f"{api}/ask", json={"question": "What is open?", "side": four.held["job"].project})
    assert made.status_code == 200
    from engine.storage import Store

    store = Store(four.ws.db_path, cfg=four.cfg)
    try:
        assert store.read().get("request", made.json()["id"]).data["side"] == four.held["job"].project
    finally:
        store.close()


# ---- T1: provenance ------------------------------------------------------------------------------------------------


def test_provenance_names_the_sides_and_level_of_what_a_packet_carries(four):
    job = build(four, notes(four, "job")).provenance
    assert job.sides == (four.held["job"].project,) and job.level == "internal" and not job.unknown and job.bound
    personal = build(four, notes(four, "personal")).provenance
    assert personal.sides == (four.held["personal"].project,) and personal.level == "restricted"


def test_a_restricted_message_on_a_side_sets_the_level_of_work_about_it(four):
    action = make(
        four.store,
        "action",
        text="From a restricted message",
        owners=[{"person": four.me}],
        project=four.held["job"].project,
        source=four.restricted,
    )
    built = build(four, action_work.hand_over(four.store, action))
    assert built.provenance.level == "restricted" and built.data_level == "restricted"


def test_a_part_whose_side_cannot_be_told_is_unknown_and_counts_as_restricted(four):
    outside = hand_in(four.ws, four.store, note="Look", pasted="Something from outside.", cfg=four.cfg).request
    built = build(four, outside)
    assert built.provenance.unknown and built.provenance.level == "restricted"
    assert not [token for token in TOKENS.values() if token in text_of(built)]  # nothing of any side rides along


def test_a_bare_note_of_the_persons_own_is_bound_to_no_side_and_reads_the_whole_workspace(four):
    built = build(four, hand_in(four.ws, four.store, note="Remember to call", cfg=four.cfg).request)
    assert not built.provenance.bound
    assert set(built.provenance.sides) == set(four.ids.values())
    assert all(token in text_of(built) for token in TOKENS.values())


def test_an_item_on_a_project_under_no_side_is_bound_to_the_items_that_sit_on_no_side(four):
    loose = make(four.store, "project", name="Loose top project")
    mine = make(four.store, "action", text="LOOSE-TOKEN own", owners=[{"person": four.me}], project=loose)
    built = build(four, action_work.hand_over(four.store, mine))
    assert "LOOSE-TOKEN" in text_of(built) and built.provenance.unknown and built.provenance.level == "restricted"
    assert not [token for token in TOKENS.values() if token in text_of(built)]


def test_a_workspace_with_one_side_binds_nothing(env):
    ws, cfg, store = env
    keep = cfg.workspace.project
    keep.sides[:] = []
    keep.business = None
    handed = hand_in(ws, store, note="Look", pasted="Something.", cfg=cfg).request
    assert not packets.build(ws, store, cfg, handed, TODAY).provenance.bound


def test_the_provenance_is_kept_on_the_request_before_the_call(four):
    restrict_accounts(four.cfg)
    request = notes(four, "personal")
    process(four.ws, four.store, four.cfg, Router(four.cfg, four.store, env={}), request, now=NOW)
    kept = four.store.read().get("request", request).data["provenance"]
    assert kept["level"] == "restricted" and kept["sides"] == [four.held["personal"].project]


# ---- T2: the level is the provenance's ------------------------------------------------------------------------------


def admitted_as(f, request_id: str):
    """What the router is told: the request, run with accounts allowed only the lower levels."""
    restrict_accounts(f.cfg)
    process(f.ws, f.store, f.cfg, Router(f.cfg, f.store, env={}), request_id, now=NOW)
    return f.store.read().get("request", request_id).data


def from_restricted_mail(f, make_work):
    """Work on a job item that came from restricted mail."""
    return make_work


def test_action_work_on_an_action_from_restricted_mail_is_refused_to_an_account_allowed_internal(four):
    action = make(
        four.store,
        "action",
        text="From a restricted message",
        owners=[{"person": four.me}],
        project=four.held["job"].project,
        source=four.restricted,
    )
    request = action_work.hand_over(four.store, action)
    assert _data_level(four.store, four.store.read().get("request", request).data) == "internal"  # the record alone
    data = admitted_as(four, request)
    assert data["state"] == "needs_you" and data["cause"]["kind"] == "data_level"
    assert data["cause"]["level"] == "restricted"


def test_a_job_items_work_is_admitted_as_internal_and_runs_on_an_account_allowed_internal(four):
    set_responder(lambda task: "A draft for the job.")
    data = admitted_as(four, work_on_action(four, "job"))
    assert data["state"] != "needs_you" or data["cause"]["kind"] != "data_level"
    assert data["provenance"]["level"] == "internal"


DERIVED = {
    "meeting-prep": lambda f: meeting_prep.ask_for_note(f.store, event_of(f, "job", source=f.restricted, attendees=[])),
    "follow-on": lambda f: _moved_from_restricted(f),
    "read-arrival": lambda f: _arrival_from_restricted(f),
    "guess-fit": lambda f: _guess_on_restricted_action(f),
    "tidy-facts": lambda f: tidying(f, "job", f.restricted),
    "notes on an action": lambda f: make(
        f.store,
        "request",
        task="notes",
        about={"kind": "action", "id": _restricted_action(f)},
        origin="pm",
        state="queued",
        created_at=NOW.isoformat(),
    ),
}


def _restricted_action(f) -> str:
    return make(
        f.store,
        "action",
        text="From a restricted message",
        owners=[{"person": f.me}],
        project=f.held["job"].project,
        source=f.restricted,
    )


def _moved_from_restricted(f) -> str:
    from engine.applier import apply_as_person

    entry = event_of(f, "job", source=f.restricted)
    op = {
        "op": "record.edit",
        "record": {"kind": "event", "id": entry},
        "fields": {"start": "2026-10-27"},
        "read_version": f.store.read().get("event", entry).version,
    }
    apply_as_person(f.store, f.cfg, [op], "Changed on screen")
    (queued,) = [r for r in f.store.read().list("request") if r.data["task"] == follow_on.TASK]
    return queued.id


def _arrival_from_restricted(f) -> str:
    entry = event_of(f, "job", source=f.restricted, delivery={"carrier": "A carrier", "tracking": "T", "dated": False})
    return make(
        f.store,
        "request",
        task="read-arrival",
        about={"kind": "event", "id": entry},
        note="parcel page",
        origin="schedule",
        state="queued",
        created_at=NOW.isoformat(),
    )


def _guess_on_restricted_action(f) -> str:
    action = _restricted_action(f)
    f.held["job"].action = action
    return guessing_fit(f, "job")


@pytest.mark.parametrize("name", list(DERIVED))
def test_work_derived_from_restricted_mail_keeps_its_origins_level(four, name):
    request = DERIVED[name](four)
    assert build(four, request).data_level == "restricted"
    if name == "follow-on":
        return  # a move with nothing tied to it asks for no call, so there is no admission to refuse
    data = admitted_as(four, request)
    assert data["state"] == "needs_you" and data["cause"]["kind"] == "data_level"


def test_provenance_never_widens_what_an_account_may_see(four):
    restrict_accounts(four.cfg, ("open", "internal"))
    data = admitted_as(four, notes(four, "personal"))
    assert data["state"] == "needs_you" and data["cause"]["kind"] == "data_level"
    assert data["cause"]["level"] == "restricted"


def test_a_retry_checks_the_level_the_packet_carried_not_only_the_requests_own(four):
    restrict_accounts(four.cfg)
    request = notes(four, "personal")
    assert _data_level(four.store, four.store.read().get("request", request).data) == "internal"
    process(four.ws, four.store, four.cfg, Router(four.cfg, four.store, env={}), request, now=NOW)
    assert _data_level(four.store, four.store.read().get("request", request).data) == "restricted"


# ---- T3: knowledge is general or tied -------------------------------------------------------------------------------


def sides_of(f, entry_id: str, kind: str = "lesson"):
    return provenance.knowledge_sides(f.store.read(), f.cfg, f.store.read().get(kind, entry_id))


def test_a_lesson_from_a_message_on_a_side_is_tied_to_that_side(four):
    for side in TOKENS:
        assert sides_of(four, four.held[side].lesson) == frozenset([four.held[side].project])


def test_what_the_person_wrote_for_no_project_is_general(four):
    assert sides_of(four, four.general) is None


def test_a_packs_or_seed_entry_with_no_evidence_is_general(four):
    for origin, extra in (("pack", {"pack": "a-pack"}), ("seed", {})):
        entry = make(
            four.store,
            "lesson",
            text="Shipped guidance",
            status="active",
            kept_at=NOW.isoformat(),
            kept_by=four.me,
            origin=origin,
            learned_at=NOW.isoformat(),
            **extra,
        )
        assert sides_of(four, entry) is None


def test_an_entry_naming_a_project_is_tied_to_its_side(four):
    entry = make(
        four.store,
        "glossary_entry",
        term="a term",
        meaning="what it means",
        project=four.held["bizb"].project,
        status="active",
        kept_at=NOW.isoformat(),
        kept_by=four.me,
        origin="person",
        text="a term means something",
        learned_at=NOW.isoformat(),
    )
    assert sides_of(four, entry, "glossary_entry") == frozenset([four.held["bizb"].project])


def test_an_entry_from_an_input_whose_side_cannot_be_told_is_tied_to_no_side_that_exists(four):
    stray = make(
        four.store,
        "source",
        received_at="2026-10-19T09:00:00+00:00",
        kind="mail",
        title="stray",
        content_hash="s" * 64,
        trust="untrusted",
        sensitivity="internal",
    )
    entry = make(
        four.store,
        "lesson",
        text="STRAY-TOKEN learned from a message",
        status="active",
        kept_at=NOW.isoformat(),
        kept_by=four.me,
        origin="input",
        learned_at=NOW.isoformat(),
        evidence={"source": stray, "quote": "a line"},
    )
    assert sides_of(four, entry) == frozenset()
    assert "STRAY-TOKEN" not in text_of(build(four, notes(four, "job")))


# ---- T6: the Monday message ----------------------------------------------------------------------------------------


def test_the_monday_message_takes_confirmed_goals_and_lessons_from_the_job_side_only(four):
    from engine import week_plan

    job, biza = four.held["job"], four.held["biza"]
    make(four.store, "person", full_name="Lena Fictional", stance="report_to", sides=[job.project])
    jobs_goal, business_goal = "Ship the timesheets", "Renegotiate the supplier contract"
    make(
        four.store,
        "week_plan",
        person=four.me,
        week="2026-10-19",
        goals=[jobs_goal, business_goal],
        confirmed_at=NOW.isoformat(),
        goals_offer=[{"words": jobs_goal, "source": job.action}, {"words": business_goal, "source": biza.action}],
    )
    request = week_plan.ask_for_message(four.store, four.cfg, NOW)
    text = text_of(build(four, request))
    assert jobs_goal in text and business_goal not in text
    assert JOB_TOKEN in text and not [t for t in other_tokens("job") if t in text]
    assert GENERAL_TOKEN in text
