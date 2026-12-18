"""Knowledge, search and follow-ups keep to their side (design 6.18, 6.22): two entries are one only when they reach the
same sides, another side's agreement never activates an entry, search and "already known" never offer another side's
records, a term the person explains and a lesson from one side stay on that side unless they say every side, task kinds
that are not side-bound carry only their input's sides' lessons, and a follow-up that changes needs a new approval.

Every test builds on the four-sided fixture (`tests/trust_fixture.py`) with deliberately overlapping words; ids and
tokens come from the fixture."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from engine import proposals, provenance
from engine.storage import WriteContext
from tests import trust_fixture as shared
from tests.followup_copy import chase_of
from tests.trust_fixture import BIZA_TOKEN, make

base, env, four = shared.base, shared.env, shared.four


def kept(f) -> dict:
    now = datetime.now(UTC).isoformat()
    return dict(origin="person", status="active", kept_by=f.me, kept_at=now, learned_at=now, trust="trusted")


def entry_sides(f, stored_id: str, kind: str = "lesson"):
    return provenance.knowledge_sides(f.store.read(), f.cfg, f.store.read().get(kind, stored_id))


# ---- K1, K2: matching and corroboration keep to each side ------------------------------------------------------------


def test_a_term_of_the_same_word_on_two_sides_stays_two_entries(four):
    f = four
    kept_entry = make(
        f.store,
        "glossary_entry",
        term="Launch",
        meaning="a product release",
        project=f.ids["biza"],
        text="Launch: a product release",
        applies_to={"scope": "workspace"},
        **kept(f),
    )
    new = dict(
        term="Launch",
        meaning="a hiring drive",
        project=f.ids["job"],
        text="Launch: a hiring drive",
        applies_to={"scope": "workspace"},
    )
    view = f.store.read()
    assert proposals.duplicate_of(view, "glossary_entry", new, cfg=f.cfg) is None
    assert proposals.duplicate_of(view, "glossary_entry", {**new, "project": f.ids["biza"]}, cfg=f.cfg).id == kept_entry


def test_a_lesson_with_one_sides_words_does_not_fold_into_another_sides_lesson(four):
    f = four
    held = f.held["biza"].lesson
    text = f.store.read().get("lesson", held).data["text"]
    from_job = {"text": text, "applies_to": {"scope": "workspace"}, "evidence": {"source": f.held["job"].source}}
    from_biza = {"text": text, "applies_to": {"scope": "workspace"}, "evidence": {"source": f.held["biza"].source}}
    view = f.store.read()
    assert proposals.duplicate_of(view, "lesson", from_job, cfg=f.cfg) is None
    assert proposals.duplicate_of(view, "lesson", from_biza, cfg=f.cfg).id == held
    # a general proposal is no twin of a tied one either
    assert (
        proposals.duplicate_of(view, "lesson", {"text": text, "applies_to": {"scope": "workspace"}}, cfg=f.cfg) is None
    )


def test_a_discard_on_one_side_does_not_hide_a_close_proposal_on_another(four):
    f = four
    text = "Always send the Launch recap on Friday"
    gone = make(
        f.store,
        "lesson",
        text=text,
        status="discarded",
        origin="assistant",
        trust="trusted",
        learned_at=datetime.now(UTC).isoformat(),
        applies_to={"scope": "workspace"},
        evidence={"source": f.held["biza"].source, "quote": "x"},
    )
    make(f.store, "signal", kind="discarded", refs=[gone], at=datetime.now(UTC).isoformat())
    now = datetime.now(UTC)
    new = {"text": text, "applies_to": {"scope": "workspace"}}
    view = f.store.read()
    job = {**new, "evidence": {"source": f.held["job"].source, "quote": "x"}}
    biza = {**new, "evidence": {"source": f.held["biza"].source, "quote": "x"}}
    assert proposals.near_discard(view, "lesson", job, now, 90, 0.8, f.cfg) is None
    assert proposals.near_discard(view, "lesson", biza, now, 90, 0.8, f.cfg).id == gone


def test_two_waiting_proposals_of_one_wording_on_two_sides_are_both_shown(four):
    f = four
    text = "Always copy the account lead on Launch mails"
    for side in ("job", "biza"):
        make(
            f.store,
            "lesson",
            text=text,
            status="proposed",
            origin="assistant",
            trust="trusted",
            learned_at=datetime.now(UTC).isoformat(),
            applies_to={"scope": "workspace"},
            evidence={"source": f.held[side].source, "quote": "x"},
        )
    view = f.store.read()
    assert len(proposals.every_waiting(view, alike=0.8)) == 1
    assert len(proposals.every_waiting(view, alike=0.8, cfg=f.cfg)) == 2


def test_agreement_from_three_sides_does_not_activate_and_three_messages_from_one_side_do(four):
    f = four
    cites = lambda side: {"source": f.held[side].source, "quote": "q"}  # noqa: E731
    across = {
        "text": "x",
        "applies_to": {"scope": "workspace"},
        "evidence": cites("job"),
        "more_evidence": [cites("biza"), cites("bizb")],
    }
    view = f.store.read()
    assert proposals.corroboration(view, across) == 3  # what it counted before
    assert proposals.corroboration(view, across, f.cfg) == 1
    own = [
        make(
            f.store,
            "source",
            received_at="2026-10-19T09:00:00+00:00",
            kind="mail",
            title=f"another job message {n}",
            content_hash=f"j{n}".ljust(64, "0"),
            trust="untrusted",
            sensitivity="internal",
            projects=[f.ids["job"]],
        )
        for n in (1, 2)
    ]
    same = {**across, "more_evidence": [{"source": s, "quote": "q"} for s in own]}
    view = f.store.read()
    assert proposals.corroboration(view, same, f.cfg) == 3
    # nothing turns a tied entry into one tied to several sides: it keeps counting for its own
    assert provenance.knowledge_sides(view, f.cfg, SimpleNamespace(data={**same, "more_evidence": []})) == {
        f.ids["job"]
    }


def propose_lesson(f, side: str, text: str) -> str:
    """What an input on `side` teaches, through the write path an applied lesson takes."""
    from engine import knowledge
    from engine.ops import LessonAddOp

    standing = knowledge.Standing(
        person=False,
        pm=f.me,
        origin="input",
        trust="untrusted",
        source=f.held[side].source,
        request=None,
        now=f.store.clock(),
        cfg=f.cfg,
    )
    op = LessonAddOp(text=text, applies_to={"scope": "workspace"})
    w = WriteContext(actor="assistant", trust="untrusted", op="lesson.add", evidence={"source": f.held[side].source})
    with f.store.transaction() as tx:
        return knowledge.apply(tx, op, w, standing)[0]["id"]


def test_the_same_lesson_taught_by_two_sides_makes_two_proposals_and_one_side_makes_one(four):
    f = four
    text = "Copy the account lead on every Launch mail"
    first = propose_lesson(f, "biza", text)
    other = propose_lesson(f, "job", text)
    again = propose_lesson(f, "biza", text)
    assert other != first
    assert again == first
    assert entry_sides(f, first) == {f.ids["biza"]} and entry_sides(f, other) == {f.ids["job"]}


# ---- K3: search and "already known" keep to the request's sides ----------------------------------------------


def job_fact(f) -> str:
    return make(
        f.store,
        "fact",
        text="The Launch date is November 3",
        project=f.ids["job"],
        trust="trusted",
        evidence={"source": "note", "quote": "x"},
        source=None,
    )


def test_a_fact_of_the_job_is_no_answer_for_a_business_question_and_still_is_for_the_job(four):
    from engine import search

    f = four
    fact = job_fact(f)
    ask = dict(similarity=0.5, level="restricted")
    assert search.known_answer(f.store, "When is the Launch date?", **ask).id == fact  # across every side
    assert search.known_answer(f.store, "When is the Launch date?", sides=frozenset([f.ids["biza"]]), **ask) is None
    assert search.known_answer(f.store, "When is the Launch date?", sides=frozenset([f.ids["job"]]), **ask).id == fact


def test_a_search_from_a_job_note_returns_no_business_record_and_no_business_lesson(four):
    from engine import search

    f = four
    make(
        f.store,
        "fact",
        text=f"{BIZA_TOKEN} Launch budget",
        project=f.ids["biza"],
        trust="trusted",
        source=None,
        evidence={"source": "note", "quote": "x"},
    )
    query = search.Query(words=f"{BIZA_TOKEN} Launch lesson action")
    job = frozenset([f.ids["job"]])
    every = {h.id for h in search.search(f.ws, f.store, query, limit=50)}
    own = {h.id for h in search.search(f.ws, f.store, query, limit=50, sides=job)}
    assert f.held["biza"].action in every and f.held["biza"].lesson in every
    assert not own & {f.held["biza"].action, f.held["biza"].lesson}
    assert not [h for h in search.search(f.ws, f.store, query, limit=50, sides=job) if h.project == f.ids["biza"]]
    # what is general stays, and so does the side's own
    general = search.search(f.ws, f.store, search.Query(words="GENERAL-TOKEN"), limit=5, sides=job)
    assert f.general in {h.id for h in general}
    own_hits = search.search(f.ws, f.store, search.Query(words="JOB-TOKEN open action"), limit=5, sides=job)
    assert f.held["job"].action in {h.id for h in own_hits}


def test_the_search_provenance_takes_the_requests_sides_and_none_means_every_side(four):
    f = four
    assert provenance.search_sides(f.store, f.cfg, {"project": f.ids["job"]}) == {f.ids["job"]}
    assert provenance.search_sides(f.store, f.cfg, {"source": f.held["biza"].source}) == {f.ids["biza"]}
    assert provenance.search_sides(f.store, f.cfg, {}) is None  # a bare note or an Ask about the whole workspace


def test_an_add_ons_search_on_a_job_request_returns_no_business_record(four):
    from engine.packet import _PackSearch

    f = four
    req_id = make(
        f.store,
        "request",
        task="notes",
        origin="pm",
        state="queued",
        created_at="2026-10-19T09:00:00+00:00",
        project=f.ids["job"],
    )
    find = _PackSearch(f.ws, f.store, f.cfg, f.store.read().get("request", req_id))
    found = {r.id for r in find(f"{BIZA_TOKEN} JOB-TOKEN open action", ("records",), (), 50)}
    assert f.held["job"].action in found
    assert f.held["biza"].action not in found


# ---- K4: a term the person explains stays on its side -----------------------------------------------------------


def term_question(f, side: str, term: str) -> str:
    from engine import new_terms

    request = make(
        f.store,
        "request",
        task="notes",
        origin="pm",
        state="queued",
        created_at="2026-10-19T09:00:00+00:00",
        source=f.held[side].source,
    )
    return make(
        f.store,
        "question",
        to=f.me,
        title=new_terms.TITLE.format(term=term),
        status="open",
        projects=[f.ids[side]],
        resolves=new_terms.resolves_for(term, f.held[side].source, request, "2026-10-19"),
    )


def test_a_term_the_job_defined_is_asked_again_on_a_business_input_and_the_answer_is_tied_to_that_business(four):
    from engine import new_terms

    f = four
    job_term = new_terms.keep_answer(f.store, f.cfg, term_question(f, "job", "LaunchPad"), "the hiring drive")
    assert entry_sides(f, job_term, "glossary_entry") == {f.ids["job"]}
    view = f.store.read()
    assert "launchpad" in new_terms.known_names(view)
    assert "launchpad" in new_terms.known_names(view, sides=frozenset([f.ids["job"]]), cfg=f.cfg)
    assert "launchpad" not in new_terms.known_names(view, sides=frozenset([f.ids["biza"]]), cfg=f.cfg)
    # the business input's scan lists the word again; the job input's does not
    biza_request = make(
        f.store,
        "request",
        task="notes",
        origin="pm",
        state="queued",
        created_at="2026-10-19T09:00:00+00:00",
        source=f.held["biza"].source,
    )
    text = "The LaunchPad review is on Friday, as LaunchPad was last time. LAUNCHPAD"
    asked_on = new_terms.sides_of_input(f.store, f.cfg, biza_request)
    assert asked_on == {f.ids["biza"]}
    listed = lambda sides: {w for w, _ in new_terms.unknown_words(f.store, f.cfg, text, sides)}  # noqa: E731
    assert "LaunchPad" in listed(asked_on)
    assert "LaunchPad" not in listed(frozenset([f.ids["job"]]))
    answer = new_terms.keep_answer(f.store, f.cfg, term_question(f, "biza", "LaunchPad"), "the product release")
    assert answer is not None and answer != job_term
    assert entry_sides(f, answer, "glossary_entry") == {f.ids["biza"]}
    assert entry_sides(f, job_term, "glossary_entry") == {f.ids["job"]}


# ---- K5: a lesson from one side asks its reach when kept -------------------------------------------

PROPOSED = "A job lesson about Launch recaps that the assistant proposed from a job message"


def proposed_from(f, side: str, text: str = PROPOSED) -> str:
    """What the assistant restated from a correction of an item on `side`, waiting for the person's Keep."""
    request = make(
        f.store,
        "request",
        task="learn-correction",
        origin="schedule",
        state="done",
        created_at="2026-10-19T09:00:00+00:00",
        project=f.ids[side],
    )
    return make(
        f.store,
        "lesson",
        text=text,
        status="proposed",
        origin="assistant",
        trust="trusted",
        learned_at=datetime.now(UTC).isoformat(),
        applies_to={"scope": "workspace"},
        evidence={"request": request, "quote": "x"},
    )


def kept_through_the_route(f, entry: str, **body):
    """Keep an entry as the Knowledge screen does, then reopen the store to read what was kept."""
    from fastapi.testclient import TestClient

    from api.app import create_app
    from engine.storage import Store

    version = f.store.read().get("lesson", entry).version
    f.store.close()
    client = TestClient(create_app(f.ws, f.cfg, "t", start_worker=False))
    client.headers["Authorization"] = "Bearer t"
    api = f.cfg.server.base_path.rstrip("/") + "/api"
    shown = client.get(f"{api}/knowledge/proposals").json()["proposals"]
    done = client.post(f"{api}/knowledge/{entry}/keep", json={"read_version": version, **body})
    assert done.status_code == 200, done.text
    store = Store(f.ws.db_path, cfg=f.cfg)
    return shown, store


def packet_text(f, store, side: str) -> str:
    from tests.test_trust_boundaries import build, notes, text_of

    f.store = store
    return text_of(build(f, notes(f, side)))


def test_a_lesson_from_a_job_message_shows_its_reach_and_kept_without_a_choice_stays_job_only(four):
    from engine.provenance import Scope

    f = four
    entry = proposed_from(f, "job")
    shown, store = kept_through_the_route(f, entry)
    try:
        card = next(p for p in shown if p["id"] == entry)
        assert card["reach_side"] == f.ids["job"] and card["reach_side_name"]
        kept_entry = store.read().get("lesson", entry)
        assert kept_entry.data["status"] == "active" and not kept_entry.data.get("every_side")
        assert kept_entry.data["applies_to"]["scope"] == "projects"
        assert kept_entry.data["applies_to"]["projects"] == [f.ids["job"]]
        assert Scope(store, f.cfg, frozenset([f.ids["biza"]])).hides_knowledge(kept_entry)
        assert not Scope(store, f.cfg, frozenset([f.ids["job"]])).hides_knowledge(kept_entry)
    finally:
        store.close()


def test_every_side_is_the_persons_explicit_choice_and_then_reaches_both(four):
    from engine.provenance import Scope

    f = four
    entry = proposed_from(f, "job")
    _, store = kept_through_the_route(f, entry, every_side=True)
    try:
        kept_entry = store.read().get("lesson", entry)
        assert kept_entry.data["every_side"] is True and kept_entry.data["applies_to"]["scope"] == "workspace"
        assert provenance.knowledge_sides(store.read(), f.cfg, kept_entry) is None
        for side in ("job", "biza"):
            assert not Scope(store, f.cfg, frozenset([f.ids[side]])).hides_knowledge(kept_entry)
    finally:
        store.close()


def test_a_general_proposal_or_one_the_person_scoped_is_kept_as_before(four):
    f = four
    request = make(
        f.store,
        "request",
        task="learn-correction",
        origin="schedule",
        state="done",
        created_at="2026-10-19T09:00:00+00:00",
    )
    general = make(
        f.store,
        "lesson",
        text="A lesson from no side at all",
        status="proposed",
        origin="assistant",
        trust="trusted",
        learned_at=datetime.now(UTC).isoformat(),
        applies_to={"scope": "workspace"},
        evidence={"request": request, "quote": "x"},
    )
    shown, store = kept_through_the_route(f, general)
    try:
        assert next(p for p in shown if p["id"] == general)["reach_side"] is None
        assert store.read().get("lesson", general).data["applies_to"] == {"scope": "workspace"} or (
            store.read().get("lesson", general).data["applies_to"]["scope"] == "workspace"
        )
        assert not store.read().get("lesson", general).data.get("every_side")
    finally:
        store.close()


def test_the_learn_correction_prompt_says_a_correction_reaches_its_own_side_unless_the_person_said_every_side():
    from pathlib import Path

    text = Path("engine/prompts/learn-correction.md").read_text(encoding="utf-8")
    assert "unless the user said every side" in text


# ---- K6: task kinds that are not side-bound bring in no other side's procedures or terms ------


def test_a_business_sources_sorting_packet_carries_the_businesss_lesson_and_no_job_lesson(four):
    from engine import mail_sorting
    from tests.trust_fixture import GENERAL_TOKEN, JOB_TOKEN

    f = four
    # the fixture's lessons apply to every kind of work, so sorting reads them
    view = f.store.read()
    header = [mail_sorting.Header("k1", "pat@example.com", "Launch plan")]
    biza = provenance.sides_of_source(view, f.cfg, f.held["biza"].source)
    task, _ = mail_sorting.build_task(f.ws, f.cfg, header, view, biza)
    assert BIZA_TOKEN in task.stable and GENERAL_TOKEN in task.stable
    assert not [t for t in (JOB_TOKEN, shared.BIZB_TOKEN, shared.PERSONAL_TOKEN) if t in task.stable]
    # a run whose side is unknown reads the general lessons and none tied to a side (design 6.18, unplaced work)
    unknown, _ = mail_sorting.build_task(f.ws, f.cfg, header, view)
    assert GENERAL_TOKEN in unknown.stable
    assert not [t for t in (JOB_TOKEN, BIZA_TOKEN, shared.BIZB_TOKEN, shared.PERSONAL_TOKEN) if t in unknown.stable]


def test_the_sorting_of_a_sources_mail_is_run_with_that_sources_sides(four, monkeypatch):
    from engine import mail_sorting

    f = four
    seen = []
    monkeypatch.setattr(mail_sorting, "_sort_batch", lambda *a, **k: seen.append(a[-2:]) or mail_sorting._Try(why="x"))
    headers = [mail_sorting.Header("k1", "pat@example.com", "Launch plan")]
    mail_sorting.sort(f.ws, f.store, f.cfg, None, headers, "internal", False, frozenset([f.ids["job"]]), "a-mailbox")
    assert seen == [(frozenset([f.ids["job"]]), "a-mailbox")]  # its sides, and the source its lessons rest on


def learned_for(f, task: str, sides):
    from datetime import date

    from engine.names import PacketPeople
    from engine.packet import _learned

    kind = f.store.plugins.task_kind(task)
    return _learned(
        f.store,
        f.cfg,
        kind,
        PacketPeople(f.store, f.cfg),
        projects=[],
        source=None,
        text="",
        today=date(2026, 10, 19),
        sides=sides,
    )


def test_a_look_at_the_personal_area_or_a_person_carries_no_other_sides_lessons(four):
    from tests.trust_fixture import GENERAL_TOKEN, JOB_TOKEN, PERSONAL_TOKEN

    f = four
    for task, sides in (
        ("area-read", frozenset([f.ids["personal"]])),
        ("knowledge-person", frozenset([f.ids["biza"]])),
    ):
        learned = learned_for(f, task, sides)
        text = learned.stable + learned.per_input
        own = PERSONAL_TOKEN if task == "area-read" else BIZA_TOKEN
        assert GENERAL_TOKEN in text, task
        assert own in text, task
        assert JOB_TOKEN not in text, task
        assert not [
            t
            for t in shared.other_tokens("personal" if task == "area-read" else "biza")
            if t in text and t != GENERAL_TOKEN
        ], task
    # with no known side nothing is left out
    assert JOB_TOKEN in learned_for(f, "area-read", None).stable


# ---- K7: a follow-up that changes needs a new approval ---------------------------------------------

SENT = "2026-09-01T09:00:00+00:00"
CHASE_DAY = datetime(2026, 10, 19, 9, 0, tzinfo=UTC)


def sent_question(f, person: str, side: str = "biza", added: str = "job", **more) -> str:
    """A question asked of `person` that used information from another side, which the person allowed when it went."""
    from engine import act_sides

    data = dict(
        to=person,
        title="Which Launch date is firm?",
        text="",
        links=[],
        status="sent",
        sent_at=SENT,
        projects=[f.ids[side]],
        added_sides=[f.ids[added]],
        sides_unknown=False,
    )
    data.update(more)
    data["sides_allowed"] = {
        "sides": data["added_sides"],
        "unknown": False,
        "covers": act_sides.base_of({"question": act_sides.question_base(data)}),
        "by": f.me,
        "at": SENT,
    }
    return make(f.store, "question", **data)


def change(f, kind: str, record_id: str, **fields) -> None:
    with f.store.transaction() as tx:
        tx.update(kind, record_id, fields, shared._T, read_version=tx.get(kind, record_id).version)


def chase(f, person: str, question: str):
    from engine import followups

    return followups.mark_followed_up(f.store, f.cfg, person, [question], [], now=CHASE_DAY)


def section_of(f, person: str):
    from engine import followups

    return next(s for s in followups.sections(f.store, f.cfg, CHASE_DAY.date()) if s.person == person)


def test_an_unchanged_follow_up_to_an_allowed_question_needs_nothing_new(four):
    f = four
    person = f.held["biza"].person
    asked = sent_question(f, person)
    s = section_of(f, person)
    assert s.nudge is not None and s.nudge.question_ids == [asked] and s.nudge_sides_problem is None
    assert chase(f, person, asked)["question_ids"] == [asked]


def test_a_follow_up_whose_question_changed_its_words_or_sides_needs_the_persons_tick_again(four):
    import pytest

    from engine import followups
    from engine.applier import apply_as_person

    f = four
    person = f.held["biza"].person
    words, sides_ = sent_question(f, person), sent_question(f, person, title="Is the Launch budget agreed?")
    change(f, "question", words, title="Which Launch date is now firm?")  # new words
    change(f, "question", sides_, added_sides=[f.ids["job"], f.ids["bizb"]])  # a side it newly uses
    s = section_of(f, person)
    assert s.nudge is not None and s.nudge_uses_sides and s.nudge_sides_problem
    for found in (words, sides_):
        with pytest.raises(followups.FollowUpError) as refused:
            chase(f, person, found)
        assert refused.value.args[0] == s.nudge_sides_problem
    # nothing was marked as chased
    assert not [q for q in f.store.read().list("question") if q.data.get("followed_up")]
    # the person ticks again (the same tick as for the first message), then the chase can go
    apply_as_person(
        f.store,
        f.cfg,
        [
            {"op": "question.allow_sides", "id": words, "sides": [f.ids["job"]]},
            {"op": "question.allow_sides", "id": sides_, "sides": [f.ids["job"], f.ids["bizb"]]},
        ],
        "Allowed",
    )
    assert section_of(f, person).nudge_sides_problem is None
    assert chase(f, person, words)["question_ids"] == [words]


def test_a_question_that_now_goes_to_someone_else_cannot_be_recorded_as_chased_for_the_first(four):
    import pytest

    from engine import followups

    f = four
    first, other = f.held["biza"].person, f.held["bizb"].person
    asked = sent_question(f, first)
    change(f, "question", asked, to=other)
    with pytest.raises(followups.FollowUpError):
        chase(f, first, asked)


def test_a_source_that_is_now_limited_to_others_keeps_its_question_out_of_the_follow_up(four):
    import pytest

    from engine import followups

    f = four
    person = f.held["biza"].person
    asked = sent_question(f, person, source=f.held["biza"].source)
    assert section_of(f, person).nudge.question_ids == [asked]
    change(f, "source", f.held["biza"].source, audience={"people": [f.held["bizb"].person]})
    s = section_of(f, person)
    assert [x["id"] for x in s.limited] == [asked] and (s.nudge is None or asked not in s.nudge.question_ids)
    with pytest.raises(followups.FollowUpError) as refused:
        chase(f, person, asked)
    assert "limited" in refused.value.args[0]


def test_a_follow_up_for_something_not_due_is_refused(four):
    import pytest

    from engine import followups

    f = four
    person = f.held["biza"].person
    fresh = sent_question(f, person, sent_at="2026-10-18T09:00:00+00:00")
    with pytest.raises(followups.FollowUpError):
        chase(f, person, fresh)


def test_the_follow_ups_route_withholds_the_changed_chase_and_the_same_tick_allows_it(four):
    from fastapi.testclient import TestClient

    from api.app import create_app
    from engine.storage import Store

    f = four
    person = f.held["biza"].person
    asked = sent_question(f, person)
    change(f, "question", asked, title="Which Launch date is now firm?")
    f.store.close()
    client = TestClient(create_app(f.ws, f.cfg, "t", start_worker=False))
    client.headers["Authorization"] = "Bearer t"
    api = f.cfg.server.base_path.rstrip("/") + "/api"
    found = next(x for x in client.get(f"{api}/followups").json() if x["person"] == person)
    assert found["nudge"]["withheld"] and found["nudge"]["text"] == ""
    assert [x["id"] for x in found["nudge"]["uses_sides"]] == [f.ids["job"]]
    refused = client.post(f"{api}/followups/{person}/followed-up", json={"question_ids": [asked], "action_ids": []})
    assert refused.status_code == 409
    assert client.post(f"{api}/followups/{person}/allow-sides", json={"allow": True}).status_code == 200
    again = next(x for x in client.get(f"{api}/followups").json() if x["person"] == person)
    assert again["nudge"]["withheld"] is None and again["nudge"]["text"]
    done = client.post(f"{api}/followups/{person}/followed-up", json=chase_of(again))
    assert done.status_code == 200, done.text
    store = Store(f.ws.db_path, cfg=f.cfg)
    try:
        assert store.read().get("question", asked).data["followed_up"]
    finally:
        store.close()
