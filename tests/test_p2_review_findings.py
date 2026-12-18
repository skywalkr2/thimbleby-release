"""The Phase 2 source-review findings, each reproduced on the four-sided fixture (design 6.18, 6.22): an unplaced run's
searches keep the first packet's boundaries, a later round's content is admitted, the side question's words stay out of
the scoped draft, an unplaced routine run gets no other side's lessons, and an unplaced organization or an attribute
that holds for no side counts as no evidence. Tokens and ids come from `tests/trust_fixture.py`."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from engine import packet as packets
from engine import provenance
from engine import search as workspace_search
from engine.intake import hand_in
from tests import trust_fixture as shared
from tests.trust_fixture import TOKENS, make

base, env, four = shared.base, shared.env, shared.four

NOW = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)
WORDS = "open action question lesson"


def found_tokens(hits) -> set[str]:
    return {token for token in TOKENS.values() if any(token in hit.text for hit in hits)}


def searched(f, request_id: str, kinds=("records", "knowledge", "facts")):
    data = f.store.read().get("request", request_id).data
    sides = provenance.search_sides(f.store, f.cfg, data)
    query = workspace_search.Query(words=WORDS, kinds=kinds)
    return workspace_search.search(f.ws, f.store, query, limit=50, level="restricted", sides=sides)


# ---- R1: private oversight only for a deliberate oversight request ---------------------------------------------------


def test_r1_an_unplaced_input_searches_no_sides_records(four):
    outside = hand_in(four.ws, four.store, note="Look", pasted="Something from outside.", cfg=four.cfg).request
    assert found_tokens(searched(four, outside)) == set()


def test_r1_a_request_whose_side_cannot_be_told_searches_no_sides_records(four):
    loose = make(four.store, "project", name="Loose top project")
    request = make(
        four.store, "request", task="ask", note="What now?", project=loose, origin="pm", state="queued",
        created_at=NOW.isoformat(),
    )  # fmt: skip
    assert found_tokens(searched(four, request)) == set()


def test_r1_an_unplaced_runs_known_answer_offers_no_sides_fact(four):
    from engine.applier import _search_sides

    class _Ctx:
        cfg = four.cfg
        inputs = type("I", (), {"source": None, "request": None})()

    sides = _search_sides(four.store.read(), _Ctx, object())
    assert sides is not None and not sides  # an item on no side asks for what sits on none, never every side
    hit = workspace_search.known_answer(
        four.store, f"{TOKENS['biza']} lesson from a message", similarity=0.1, min_words=1, sides=sides
    )
    assert hit is None or not found_tokens([hit])  # general knowledge may answer; a side's may not


def test_r1_a_deliberate_oversight_ask_still_searches_every_side(four):
    request = make(
        four.store, "request", task="ask", note="What is open?", origin="pm", state="queued",
        created_at=NOW.isoformat(),
    )  # fmt: skip
    assert found_tokens(searched(four, request)) >= {TOKENS["biza"], TOKENS["job"]}


def test_r1_the_add_on_search_of_an_unplaced_run_keeps_the_first_packets_boundaries(four):
    outside = hand_in(four.ws, four.store, note="Look", pasted="Something from outside.", cfg=four.cfg).request
    req = four.store.read().get("request", outside)
    hits = packets._PackSearch(four.ws, four.store, four.cfg, req)(WORDS, ("records", "knowledge"), (), 50)
    assert not [t for t in TOKENS.values() if any(t in h.text for h in hits)]


# ---- R2: what a search round adds is admitted, and a lesson's level is its evidence's -------------------------------

import json  # noqa: E402

from engine.ai.adapters.stub import set_responder  # noqa: E402
from engine.ai.router import Router  # noqa: E402
from engine.dispatcher import process  # noqa: E402

RESTRICTED_TOKEN = "ZEBULON-TOKEN"


@pytest.fixture(autouse=True)
def _no_responder():
    yield
    set_responder(None)


def _only_internal(cfg) -> None:
    for account in cfg.ai.providers.values():
        account.allowed_data = ["open", "internal"]


def test_r2_a_search_round_never_adds_a_record_above_the_level_the_run_was_admitted_at(four):
    make(
        four.store, "action", text=f"{RESTRICTED_TOKEN} restricted follow-up", owners=[{"person": four.me}],
        project=four.held["job"].project, source=four.restricted, status="done",
        done_by=[four.me], reported_by=four.me,
    )  # fmt: skip
    _only_internal(four.cfg)
    asked = []

    def responder(task):
        asked.append(task.request)
        return (
            json.dumps({"search": {"words": "restricted follow-up", "kinds": ["records"]}}) if len(asked) == 1 else "ok"
        )

    set_responder(responder)
    request = hand_in(
        four.ws, four.store, note="Look", pasted="Please reply.", project=four.held["job"].project, cfg=four.cfg
    ).request
    process(four.ws, four.store, four.cfg, Router(four.cfg, four.store, env={}), request, now=NOW)
    kept = four.store.read().get("request", request).data
    carried = any(RESTRICTED_TOKEN in text for text in asked[1:])
    assert not carried or kept["provenance"]["level"] == "restricted", "a restricted record rode an internal call"


def test_r2_making_a_lesson_apply_to_every_side_never_lowers_its_level(four):
    kept = datetime.now(UTC).isoformat()
    lesson = make(
        four.store, "lesson", text="From a restricted message", status="active", origin="person", learned_at=kept,
        kept_at=kept, kept_by=four.me, evidence={"source": four.restricted, "quote": "q"}, every_side=True,
    )  # fmt: skip
    packet = packets.build(four.ws, four.store, four.cfg, notes_on(four, "job"), shared.TODAY)
    assert lesson in packet.knowledge.given  # it reaches every side, so a job's packet carries it
    assert packet.provenance.level == "restricted" and packet.data_level == "restricted"


def notes_on(f, side: str) -> str:
    return hand_in(f.ws, f.store, note="Look", pasted="Please reply.", project=f.held[side].project, cfg=f.cfg).request


def test_r2_what_a_later_round_adds_is_folded_into_the_requests_provenance(four):
    kept = {"sides": [four.ids["job"]], "level": "internal", "unknown": False, "bound": True}
    hit = type("Hit", (), {"record_kind": "action", "id": four.held["personal"].action})()
    restricted = type("Hit", (), {"record_kind": "source", "id": four.restricted})()
    folded = provenance.fold_hits(four.store, four.cfg, kept, [hit, restricted])
    assert set(folded["sides"]) == {four.ids["job"], four.ids["personal"]}
    assert folded["level"] == "restricted" and folded["bound"] is True


# ---- R3: the side question's words never ride into the scoped draft ------------------------------------------------


def test_r3_the_drafting_packet_carries_the_notes_words_and_never_what_the_first_run_said_was_asked(four):
    from engine.applier import apply_as_person

    request = hand_in(four.ws, four.store, note="Please reply to Dana about the launch.", cfg=four.cfg).request
    wants = f"A reply about the {TOKENS['biza']} figure"  # the model's own words, naming another side's content
    set_responder(lambda task: json.dumps({"summary": "Said.", "ops": [{"op": "request.needs_side", "wants": wants}]}))
    process(four.ws, four.store, four.cfg, Router(four.cfg, four.store, env={}), request, now=NOW)
    set_responder(None)
    held = four.store.read().get("request", request).data["needs_side"]
    assert TOKENS["biza"] in held["wants"]  # shown to the person on their Today line
    apply_as_person(
        four.store,
        four.cfg,
        [{"op": "request.pick_side", "id": request, "side": four.ids["job"]}],
        "Picked",
    )
    (draft,) = [r for r in four.store.read().list("request") if r.data["task"] == "side-draft"]
    built = packets.build(four.ws, four.store, four.cfg, draft.id, shared.TODAY)
    text = built.task.stable + "\n" + built.task.request
    assert TOKENS["biza"] not in text and wants not in text
    assert "Please reply to Dana about the launch." in text


# ---- R4: an unplaced routine run gets general lessons, never every side's ------------------------------------------


def _sort_text(f, source: str | None) -> str:
    from engine import mail_sorting

    view = f.store.read()
    sides = provenance.sides_of_source(view, f.cfg, source)
    task, _ = mail_sorting.build_task(f.ws, f.cfg, [], view, sides)
    return task.stable


def test_r4_sorting_mail_from_a_source_on_no_side_carries_no_sides_tied_lessons(four):
    text = _sort_text(four, "a-source-no-side-places")
    assert shared.GENERAL_TOKEN in text
    assert not [t for t in TOKENS.values() if t in text]


def test_r4_sorting_mail_from_a_source_on_a_side_still_carries_its_own_sides_lessons(four):
    text = _sort_text(four, four.held["job"].source)
    assert shared.JOB_TOKEN in text and shared.GENERAL_TOKEN in text
    assert not [t for t in shared.other_tokens("job") if t in text]


def test_r4_lessons_from_the_unplaced_runs_own_source_keep_reaching_it(four):
    loose = make(four.store, "project", name="Loose top project")
    source = make(
        four.store, "source", received_at="2026-10-19T09:00:00+00:00", kind="mail", title="loose mail",
        content_hash="l" * 64, trust="untrusted", sensitivity="internal", projects=[loose],
    )  # fmt: skip
    kept = datetime.now(UTC).isoformat()
    make(
        four.store, "lesson", text="LOOSE-LESSON from the loose mail", status="active", origin="person",
        learned_at=kept, kept_at=kept, kept_by=four.me, evidence={"source": source, "quote": "a line"},
    )  # fmt: skip
    text = _sort_text(four, source)
    assert "LOOSE-LESSON" in text and not [t for t in TOKENS.values() if t in text]


# ---- R5: an unplaced organization or a person attribute that does not hold counts as no evidence ------------------

LEGACY_DOMAIN = "legacy-supplier.example.net"
JOB_CONTACT_DOMAIN = "job-contact.example.org"


def _legacy_org_with_a_business_person_and_an_unplaced_job_contact(f) -> None:
    """An organization from before sides (no side of its own) whose one placed person is on a business, and a contact
    the job's input made at another domain, working for it, who is on no side yet."""
    org = make(f.store, "organization", name="Legacy Supplier")
    make(
        f.store, "person", full_name="Placed Pat", sides=[f.ids["biza"]], name_verified=True, org=org,
        how_to_reach={"email": f"pat@{LEGACY_DOMAIN}"},
    )  # fmt: skip
    make(
        f.store, "person", full_name="Job Jo", name_verified=True, org=org,
        how_to_reach={"email": f"jo@{JOB_CONTACT_DOMAIN}"},
    )  # fmt: skip


def test_r5_a_contact_on_no_side_at_a_legacy_organization_never_votes_its_domain_onto_a_business(four):
    from engine import sides as sides_module
    from engine.names import People

    _legacy_org_with_a_business_person_and_an_unplaced_job_contact(four)
    people = People(four.store, four.cfg)
    view = four.store.read()
    assert sides_module.domain_side(view, people, four.cfg, JOB_CONTACT_DOMAIN) is None
    assert sides_module.domain_side(view, people, four.cfg, LEGACY_DOMAIN) == four.ids["biza"]  # the placed one stays


def _on_two_sides_with_the_business_team(f, facts_side: str | None):
    """A person on the job and a business whose `team` is the business's team, with a closure on CLOSED."""
    team = make(f.store, "team", name="Business Crew", days_off=[{"start": CLOSED, "label": "Crew closure"}])
    return make(
        f.store, "person", full_name="Dual Dale", sides=[f.ids["job"], f.ids["biza"]], name_verified=True,
        team=team, **({"facts_side": facts_side} if facts_side else {}),
    )  # fmt: skip


def _assistant_context(f, text: str):
    from engine.applier import Context, Inputs
    from engine.names import People

    inputs = Inputs("REQ-1", None, text, text, "trusted")
    return Context(f.store, f.cfg, People(f.store, f.cfg), tuple(f.store.plugins.ops), inputs, actor="assistant")


CLOSED = "2026-11-17"


def _day_off_findings(f, owner: str, project: str) -> list:
    from engine.applier import check
    from engine.ops import CHANGESET

    op = {
        "op": "action.add", "text": "Send the timesheet", "owners": [owner], "project": project, "due": CLOSED,
        "evidence": {"quote": "send the timesheet"},
    }  # fmt: skip
    cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": f.store.plugins.ops})
    text = "Please send the timesheet."
    ctx = _assistant_context(f, text)
    return [p for p in check(cs, ctx) if p.check == "due-on-day-off"]


def test_r5_a_team_said_to_hold_for_a_business_never_gives_a_jobs_to_do_a_day_off(four):
    person = _on_two_sides_with_the_business_team(four, four.ids["biza"])
    assert _day_off_findings(four, person, four.ids["job"]) == []
    assert _day_off_findings(four, person, four.ids["biza"]), "on the business it is the person's team"


def test_r5_a_team_with_no_word_on_which_side_it_holds_for_gives_no_side_a_day_off(four):
    person = _on_two_sides_with_the_business_team(four, None)
    assert _day_off_findings(four, person, four.ids["job"]) == []
    assert _day_off_findings(four, person, four.ids["biza"]) == []


def test_r5_a_person_on_one_side_keeps_their_team_wherever_it_is_read(four):
    team = make(four.store, "team", name="Crew", days_off=[{"start": CLOSED, "label": "Crew closure"}])
    one = make(four.store, "person", full_name="Solo Sam", sides=[four.ids["job"]], name_verified=True, team=team)
    assert _day_off_findings(four, one, four.ids["job"])


def _other_team_findings(f, project: str) -> list:
    from engine.applier import check
    from engine.ops import CHANGESET

    colleague = f.held["job"].person
    op = {
        "op": "action.add", "text": "Send the timesheet", "owners": [colleague], "project": project,
        "evidence": {"quote": "send the timesheet"},
    }  # fmt: skip
    cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": f.store.plugins.ops})
    text = "Please send the timesheet."
    ctx = _assistant_context(f, text)
    return [p for p in check(cs, ctx) if p.check == "other-team-item"]


def test_r5_the_persons_business_team_never_calls_a_jobs_to_do_for_a_colleague_another_teams_item(four):
    team = make(four.store, "team", name="Business Crew")
    with four.store.transaction() as tx:
        mine = tx.get("person", four.me)
        tx.update(
            "person", four.me,
            {"sides": [four.ids["job"], four.ids["biza"]], "team": team, "facts_side": four.ids["biza"]},
            shared._T, read_version=mine.version,
        )  # fmt: skip
    assert _other_team_findings(four, four.ids["job"]) == []
    assert _other_team_findings(four, four.ids["biza"]), "on the business, the colleague is on another team"
