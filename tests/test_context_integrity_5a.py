"""Nothing is associated across sides because it looks alike (design 6.11, 6.18, 6.34): a to-do's "before the <meeting>"
is the meeting of its own side, a real double booking stays a clash, a duplicate check looks within a side, a name never
outweighs a new address, organizations and projects of the same name stay apart across sides, the assistant never files
across sides, and one person's role, organization, team and stance hold only for the side they were taught on.

Every test builds on the four-sided fixture (`tests/trust_fixture.py`) with deliberately overlapping names, titles and
times; ids and tokens come from the fixture."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from engine import cross_side, day_clashes, followups, organizations, provenance, sides
from engine import packet as packets_module
from engine.ai.adapters.stub import set_responder
from engine.applier import Context, Inputs, apply_as_person, check
from engine.knowledge_section import projects_named_in
from engine.names import People
from engine.ops import CHANGESET
from engine.scope import stance_of
from engine.storage import WriteContext
from engine.today_queue import queue
from tests import trust_fixture as shared
from tests.test_side_needed import TODO, hand, lines, pick, run
from tests.trust_fixture import BIZA_TOKEN, TODAY, TOKENS, make

base, env, four = shared.base, shared.env, shared.four

SHARED_TITLE = "Launch sync"
TODAY_TEXT = TODAY.isoformat()


def entry(f, side: str, start: str, title: str = SHARED_TITLE, **more) -> str:
    """A calendar entry on a side, with the same title as the others."""
    return make(
        f.store,
        "event",
        title=title,
        start=start,
        project=f.ids[side],
        trust="trusted",
        evidence={"source": "note", "quote": title},
        **more,
    )


def request_of(f, origin: str = "pm", **data) -> str:
    return make(
        f.store, "request", task="notes", origin=origin, state="queued", created_at="2026-10-19T09:00:00+00:00", **data
    )


def checked(f, ops, *, source=None, request=None, raw="", actor="assistant", confirmed=False, allowed=()):
    """What the applier's checks say about an assistant's ops, with a saved request behind them when one is named."""
    store, cfg = f.store, f.cfg
    request = request or request_of(f)
    cs = CHANGESET.validate_python({"ops": ops}, context={"op_models": store.plugins.ops})
    raw = raw or "\n".join(o["evidence"]["quote"] for o in ops if isinstance(o.get("evidence"), dict))
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        tuple(o["op"] for o in ops) + tuple(allowed),
        Inputs(request, source, raw, "" if source else raw, "trusted"),
        actor=actor,
        confirmed_by_pm=confirmed,
    )
    return check(cs, ctx)


# ---- B1: dates resolve on the item's own side ---------------------------------------------------------------------


def test_before_a_meeting_a_job_to_do_is_tied_to_the_jobs_entry_never_a_sooner_business_one(four):
    """The business entry is sooner and has the same title; the job's to-do names the job's."""
    job = entry(four, "job", "2026-11-20T10:00:00+00:00")
    entry(four, "biza", "2026-11-19T10:00:00+00:00")
    four.cfg.checks.lints["due-reading-differs"] = "return"
    text = "Send the figures before the Launch sync"
    ops = [
        {
            "op": "action.add",
            "text": "Send the figures",
            "owners": [four.me],
            "project": four.ids["job"],
            "due_words": "before the Launch sync",
            "evidence": {"quote": text},
        }
    ]
    found = [
        p for p in checked(four, ops, source=four.held["job"].source, raw=text) if p.check == "due-reading-differs"
    ]
    assert found, "the words name a calendar entry, so the reading differs from none given"
    assert "2026-11-20" in found[0].message and "2026-11-19" not in found[0].message
    stored = four.store.read().get("event", job)
    assert stored is not None and stored.data["project"] == four.ids["job"]


def test_a_named_meeting_of_another_side_is_never_a_candidate_even_when_it_is_the_only_one(four):
    from engine.due_phrases import named_entry
    from engine.provenance import kept_to
    from engine.today import zone

    entry(four, "biza", "2026-11-19T10:00:00+00:00")
    view = four.store.read()
    entries = view.list("event")
    mine = frozenset({four.ids["job"]})
    here, own_side = zone(four.cfg), kept_to(view, four.cfg, mine, "event")
    assert named_entry(entries, "before the Launch sync", TODAY_TEXT, here) is not None  # by title alone it would be
    assert named_entry(entries, "before the Launch sync", TODAY_TEXT, here, own_side) is None
    # An entry on no known side, and an item with no known side, are not narrowed.
    open_entry = make(four.store, "event", title="Open sync", start="2026-11-21T10:00:00+00:00", trust="trusted")
    view = four.store.read()
    keep = kept_to(view, four.cfg, mine, "event")
    assert keep(view.get("event", open_entry))
    assert kept_to(view, four.cfg, None, "event")(view.list("event")[0])


# ---- B2: real clashes stay clashes --------------------------------------------------------------------------------


CLASH_NOW = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)
CLASH_START = "2026-10-21T10:00:00+00:00"
CONFIRMATION = "R-0042"


def booked(f, side: str, title: str, quote: str = CONFIRMATION, **more) -> str:
    return make(
        f.store,
        "event",
        title=title,
        start=CLASH_START,
        project=f.ids[side],
        trust="trusted",
        evidence={"source": "note", "quote": quote},
        **more,
    )


def clashes(f) -> list:
    return day_clashes.upcoming(f.store, f.cfg, CLASH_NOW)


def test_a_job_and_a_business_meeting_at_one_time_with_similar_titles_are_a_clash_even_with_one_confirmation(four):
    booked(four, "job", SHARED_TITLE)
    booked(four, "biza", f"{SHARED_TITLE} call")
    assert len(clashes(four)) == 1, "a real double booking, never hidden as one appointment"


def test_similar_titles_at_one_time_on_one_side_are_a_clash_unless_the_entries_share_an_id_or_their_input(four):
    first = booked(four, "job", SHARED_TITLE, "a line")
    booked(four, "job", f"{SHARED_TITLE} call", "another line")
    assert len(clashes(four)) == 1
    # Made from the same saved input: one appointment held twice.
    source = four.held["job"].source
    with four.store.transaction() as tx:
        for record in tx.list("event"):
            tx.update(
                "event",
                record.id,
                {"source": source},
                shared.WriteContext("pm", "trusted", "test"),
                read_version=record.version,
            )
    assert clashes(four) == []
    assert four.store.read().get("event", first) is not None


def test_one_booking_confirmation_read_twice_on_one_side_is_one_appointment(four):
    booked(four, "job", SHARED_TITLE)
    booked(four, "job", f"{SHARED_TITLE} call")
    assert clashes(four) == []


# ---- C1: duplicate checks look within a side ----------------------------------------------------------------------


def action_op(f, text: str, side: str | None) -> dict:
    op = {"op": "action.add", "text": text, "owners": [f.me], "evidence": {"quote": text}}
    if side:
        op["project"] = f.ids[side]
    return op


def question_op(f, title: str, side: str) -> dict:
    return {
        "op": "question.add",
        "to": f.me,
        "title": title,
        "text": f"{title} Please say.",
        "project": f.ids[side],
    }


def test_a_job_action_is_never_told_it_looks_like_a_business_action_and_a_same_side_one_still_is(four):
    four.cfg.checks.lints["near-duplicate-action"] = "return"
    text = f"{BIZA_TOKEN} open action"  # the exact words of the business side's open action
    across = [p for p in checked(four, [action_op(four, text, "job")]) if p.check == "near-duplicate-action"]
    assert across == [], "no other side's action, and none of its words, reaches the correction round"
    same_side = [p for p in checked(four, [action_op(four, text, "biza")]) if p.check == "near-duplicate-action"]
    assert same_side and four.held["biza"].action in same_side[0].message


def test_a_run_on_no_side_compares_only_with_items_on_no_side(four):
    from engine.provenance import own_items

    four.cfg.checks.lints["near-duplicate-action"] = "return"
    text = f"{BIZA_TOKEN} open action"
    assert [p for p in checked(four, [action_op(four, text, None)]) if p.check == "near-duplicate-action"] == []
    loose = make(four.store, "action", text="Water the plants on Friday", owners=[{"person": four.me}])
    view = four.store.read()
    keep = own_items(view, four.cfg, None)  # an item on no side
    assert keep(view.get("action", loose)) and not keep(view.get("action", four.held["job"].action))
    on_job = own_items(view, four.cfg, frozenset({four.ids["job"]}))
    assert on_job(view.get("action", four.held["job"].action)) and not on_job(view.get("action", loose))


def test_a_promise_looks_like_an_open_promise_only_on_its_own_side(four):
    four.cfg.checks.lints["near-duplicate-promise"] = "return"
    other = make(
        four.store, "person", full_name=f"Colleague {BIZA_TOKEN}", sides=[four.ids["biza"]], name_verified=True
    )
    text = "The colleague will send the signed contract"
    make(
        four.store,
        "action",
        text=text,
        owners=[{"person": other}],
        promised_to=[four.me],
        project=four.ids["biza"],
        status="open",
    )

    def promise(side: str) -> dict:
        return {**action_op(four, text, side), "owners": [other], "promised_to": [four.me]}

    assert [p for p in checked(four, [promise("job")]) if p.check == "near-duplicate-promise"] == []
    assert [p for p in checked(four, [promise("biza")]) if p.check == "near-duplicate-promise"]


def test_a_question_looks_like_an_open_or_closed_one_only_on_its_own_side(four):
    four.cfg.checks.lints["near-duplicate-question"] = "return"
    four.cfg.checks.lints["question-reworded-before"] = "return"
    title = f"{TOKENS['biza']} open question"
    closed = make(
        four.store,
        "question",
        to=four.me,
        title=f"{TOKENS['biza']} closed question",
        status="dropped",
        projects=[four.ids["biza"]],
    )
    reworded = f"{TOKENS['biza']} closed question"

    def names(side: str, text: str) -> set[str]:
        return {p.check for p in checked(four, [question_op(four, text, side)])}

    assert not names("job", title) & {"near-duplicate-question"}
    assert "near-duplicate-question" in names("biza", title)
    assert not names("job", reworded) & {"question-reworded-before", "question-asked-before"}
    assert four.store.read().get("question", closed) is not None


# ---- D1: a name never outweighs a new address ---------------------------------------------------------------------


_PM = WriteContext(actor="pm", trust="trusted", op="test.integrity")
JOB_ADDRESS = "pat@dayjob.example.com"
OTHER_ADDRESS = "pat.lee@otherbiz.example.net"


def reached_at(f, side: str, name: str = "Pat Lee", *addresses: str) -> str:
    person = f.held[side].person
    with f.store.transaction() as tx:
        tx.update(
            "person",
            person,
            {"full_name": name, "how_to_reach": {"email": list(addresses)}},
            _PM,
            read_version=tx.get("person", person).version,
        )
    return person


def test_a_name_with_an_address_nobody_has_is_not_the_person_who_has_other_addresses(four):
    job_pat = reached_at(four, "job", "Pat Lee", JOB_ADDRESS)
    people = People(four.store, four.cfg)
    assert people.match_entries([f"Pat Lee <{OTHER_ADDRESS}>"]) == set()
    resolved = people.resolve(f"Pat Lee <{OTHER_ADDRESS}>")
    assert resolved.status == "ambiguous" and resolved.candidates == (job_pat,), "held for who this is"
    # A known address matches at once, with or without the name beside it.
    assert people.match_entries([f"Pat Lee <{JOB_ADDRESS}>"]) == {job_pat}
    assert people.resolve(JOB_ADDRESS).person == job_pat
    # A name with no address at all still matches the one person who has it.
    assert people.match_entries(["Pat Lee"]) == {job_pat}


def test_a_person_with_no_other_address_is_still_matched_by_name_beside_a_new_one(four):
    """Only for reading the text: who the sender is waits for the person's word (S-1008, `sender_link`)."""
    person = reached_at(four, "job", "Pat Lee")
    assert People(four.store, four.cfg).match_entries([f"Pat Lee <{OTHER_ADDRESS}>"], lenient=True) == {person}
    assert People(four.store, four.cfg).match_entries([f"Pat Lee <{OTHER_ADDRESS}>"]) == set()


def test_a_name_alone_does_not_match_a_person_who_is_on_another_side_than_the_input(four):
    biz_pat = reached_at(four, "biza", "Pat Lee", "pat@bizza.example.org")
    request = request_of(four, source=four.held["job"].source)
    on_job = People.for_input(four.store, four.cfg, request, "")
    assert on_job.match_entries(["Pat Lee"]) == set()
    on_biz = People.for_input(four.store, four.cfg, request_of(four, source=four.held["biza"].source), "")
    assert on_biz.match_entries(["Pat Lee"]) == {biz_pat}
    # No saved request behind it: nothing is known about the input's side, so the name stands as before.
    assert People(four.store, four.cfg).match_entries(["Pat Lee"]) == {biz_pat}


def test_a_name_with_an_address_nobody_has_does_not_match_a_person_kept_on_another_side(four):
    """S-1015: a friend saved with only a name is not the sender of a work mail that carries the same name."""
    friend = four.held["personal"].person
    with four.store.transaction() as tx:
        tx.update("person", friend, {"full_name": "Pat Lee"}, _PM, read_version=tx.get("person", friend).version)
    on_job = People.for_input(four.store, four.cfg, request_of(four, source=four.held["job"].source), "")
    assert on_job.match_entries(["Pat Lee <pat.lee@work.example.com>"]) == set()
    on_personal = People.for_input(four.store, four.cfg, request_of(four, source=four.held["personal"].source), "")
    assert on_personal.saved_by_name_only("Pat Lee <pat.lee@home.example.com>") == friend
    assert on_job.saved_by_name_only("Pat Lee <pat.lee@work.example.com>") is None


PHONE = "+1 555 0100"


def _contact(person: str) -> dict:
    return {
        "op": "person.contact",
        "person": person,
        "kind": "phone",
        "value": PHONE,
        "evidence": {"quote": f"Call me on {PHONE}"},
    }


def _relation(person: str) -> dict:
    return {
        "op": "record.set",
        "kind": "person",
        "id": person,
        "field": "relation",
        "value": "my brother",
        "evidence": {"quote": "my brother"},
    }


def test_a_message_on_one_side_never_proposes_a_contact_detail_or_relation_for_someone_kept_on_another(four):
    """S-1015: work mail can't put a phone or a relation on a friend kept on the personal side only."""
    friend = four.held["personal"].person
    source = four.held["job"].source
    for op in (_contact(friend), _relation(friend)):
        problems = checked(four, [op], source=source, request=request_of(four, "input", source=source))
        assert any(p.severity == "refuse" and "another side" in p.message for p in problems), problems
    # On the friend's own side the detail is proposed as before: it waits for the person's yes.
    personal = four.held["personal"].source
    problems = checked(four, [_contact(friend)], source=personal, request=request_of(four, "input", source=personal))
    assert not any(p.severity == "refuse" for p in problems), problems
    assert any(p.check == "contact-confirm" for p in problems)


def test_the_persons_own_word_may_add_a_detail_for_anyone_on_any_side(four):
    friend = four.held["personal"].person
    source = four.held["job"].source
    problems = checked(
        four, [_contact(friend)], source=source, request=request_of(four, "input", source=source), actor="pm"
    )
    assert not any(p.severity == "refuse" for p in problems), problems


def _named_only(f, side: str, name: str = "Pat Lee") -> str:
    person = f.held[side].person
    with f.store.transaction() as tx:
        tx.update(
            "person",
            person,
            {"full_name": name, "how_to_reach": {}},
            _PM,
            read_version=tx.get("person", person).version,
        )
    return person


def test_a_sender_with_the_name_of_a_friend_saved_without_an_address_is_offered_on_the_persons_word(four):
    """S-1008: the From address of a message is offered for a friend saved with only that name, and waits for the
    person's yes with words that say it links the message; the name alone never matched them."""
    from engine.applier import SENDER_WAITS

    friend = _named_only(four, "personal")
    source = four.held["personal"].source
    raw = "From: Pat Lee <pat.lee@home.example.com>\nTo: me@example.com\nSubject: dinner\n\nSee you at eight."
    on_personal = People.for_input(four.store, four.cfg, request_of(four, "input", source=source), "")
    assert on_personal.match_entries(["Pat Lee <pat.lee@home.example.com>"]) == set()
    assert on_personal.saved_by_name_only("Pat Lee <pat.lee@home.example.com>") == friend
    request = request_of(four, "input", source=source)
    problems = checked(four, [], source=source, request=request, raw=raw, allowed=("person.contact",))
    assert [p.message for p in problems if p.check == "contact-confirm"] == [SENDER_WAITS]


def test_no_address_is_offered_for_a_friend_from_mail_on_another_side_or_for_someone_already_reached(four):
    friend = _named_only(four, "personal")
    raw = "From: Pat Lee <pat.lee@work.example.com>\nTo: me@example.com\nSubject: report\n\nAttached."
    job = four.held["job"].source
    problems = checked(
        four, [], source=job, request=request_of(four, "input", source=job), raw=raw, allowed=("person.contact",)
    )
    assert not [p for p in problems if p.check == "contact-confirm"], "work mail never offers a friend's address"
    reached = reached_at(four, "biza", "Sam Ode", "sam@bizza.example.org")
    on_biz = People.for_input(four.store, four.cfg, request_of(four, "input", source=four.held["biza"].source), "")
    assert on_biz.saved_by_name_only("Sam Ode <sam.other@example.com>") is None
    assert friend != reached


# ---- D2, D3: organizations and projects of one name stay apart across sides -----------------------------------------


ORG_NAME = "Summit Works"


def an_org(f, side: str | None, name: str = ORG_NAME) -> str:
    return make(f.store, "organization", name=name, **({"side": f.ids[side]} if side else {}))


def test_the_same_organization_name_on_two_sides_stays_two_organizations(four):
    store, cfg = four.store, four.cfg
    with store.transaction() as tx:
        job = organizations.resolve(tx, ORG_NAME, _PM, side=four.ids["job"], cfg=cfg, same=False)
    with store.transaction() as tx:
        biza = organizations.resolve(tx, "summit  works", _PM, side=four.ids["biza"], cfg=cfg, same=False)
    with store.transaction() as tx:
        again = organizations.resolve(tx, ORG_NAME, _PM, side=four.ids["job"], cfg=cfg, same=False)
    assert job != biza and again == job
    assert store.read().get("organization", biza).data["side"] == four.ids["biza"]
    with store.transaction() as tx:
        assert organizations.find(tx, ORG_NAME, four.ids["biza"], cfg) == biza
        assert organizations.find(tx, ORG_NAME, four.ids["bizb"], cfg) is None, "never another side's"


def test_an_organization_placed_on_no_side_is_found_from_every_side_as_before(four):
    old = an_org(four, None)
    with four.store.transaction() as tx:
        assert organizations.resolve(tx, ORG_NAME, _PM, side=four.ids["job"], cfg=four.cfg, same=False) == old
        assert organizations.find(tx, ORG_NAME) == old


def test_an_organization_linked_to_a_side_belongs_to_it_without_a_side_of_its_own(four):
    old = an_org(four, None)
    with four.store.transaction() as tx:
        tx.update(
            "project",
            four.ids["biza"],
            {"organization": old},
            _PM,
            read_version=tx.get("project", four.ids["biza"]).version,
        )
    with four.store.transaction() as tx:
        assert organizations.sides_of(tx, four.cfg, tx.get("organization", old)) == frozenset({four.ids["biza"]})
        job = organizations.resolve(tx, ORG_NAME, _PM, side=four.ids["job"], cfg=four.cfg, same=False)
    assert job != old


def test_the_assistant_naming_an_organization_of_another_side_makes_a_new_one_on_this_side(four):
    biza = an_org(four, "biza")
    request = request_of(four, "input", source=four.held["job"].source)
    op = {"op": "person.add", "full_name": "Quinn Ash", "org": ORG_NAME}
    store, cfg = four.store, four.cfg
    from engine.applier import apply_changeset

    cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        ("person.add",),
        Inputs(request, four.held["job"].source, "Quinn Ash of Summit Works", "", "trusted"),
        actor="assistant",
    )
    apply_changeset(cs, check(cs, ctx), ctx, run=None)
    made = [p for p in store.read().list("person") if p.data["full_name"] == "Quinn Ash"]
    assert len(made) == 1 and made[0].data["org"] != biza
    new = store.read().get("organization", made[0].data["org"])
    assert new.data["name"] == ORG_NAME and new.data["side"] == four.ids["job"]


def test_the_persons_own_note_asks_whether_it_is_the_same_organization_and_their_yes_reuses_it(four):
    from engine.applier import apply_changeset, release

    biza = an_org(four, "biza")
    store, cfg = four.store, four.cfg
    request = make(
        store,
        "request",
        task="notes",
        origin="pm",
        state="queued",
        created_at="2026-10-19T09:00:00+00:00",
        note="Pat works at Summit Works",
        project=four.ids["job"],
    )
    note = "Pat works at Summit Works"
    op = {
        "op": "record.set",
        "kind": "person",
        "id": four.held["job"].person,
        "field": "org",
        "value": ORG_NAME,
        "evidence": {"quote": note},
    }
    cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})
    ctx = Context(
        store, cfg, People(store, cfg), ("record.set",), Inputs(request, None, "", note, "trusted"), actor="assistant"
    )
    changeset = apply_changeset(cs, check(cs, ctx), ctx, run=None)
    held = store.read().get("changeset", changeset).data["ops"][0]
    assert held["status"] == "held" and "same organization" in held["reason"]
    release(store, cfg, changeset, 0)
    assert store.read().get("person", four.held["job"].person).data["org"] == biza


def test_a_project_name_is_taken_only_within_a_side(four):
    def add(parent: str, name: str = "Launch"):
        return apply_as_person(four.store, four.cfg, [{"op": "project.add", "name": name, "parent": parent}], "Added")

    add(four.ids["job"])
    add(four.ids["biza"])  # the same name on another side is another project
    named = [p.id for p in four.store.read().list("project") if p.data["name"] == "Launch"]
    assert len(named) == 2
    with pytest.raises(Exception, match="already a project called Launch"):
        add(four.ids["job"])
    with pytest.raises(Exception, match="already a project called"):
        apply_as_person(four.store, four.cfg, [{"op": "project.add", "name": "Day Job"}], "Added")


def test_a_new_side_may_share_its_name_with_a_project_inside_another_side(four):
    apply_as_person(four.store, four.cfg, [{"op": "project.add", "name": "Launch", "parent": four.ids["job"]}], "Added")
    made = sides.set_business(four.ws, four.store, four.cfg, "Launch", kind="job")
    assert made.created


def test_a_note_on_one_side_names_that_sides_project_of_a_shared_name(four):
    ids = {}
    for side in ("job", "biza"):
        apply_as_person(
            four.store, four.cfg, [{"op": "project.add", "name": "Launch", "parent": four.ids[side]}], "Added"
        )
    view = four.store.read()
    launches = {
        sides.side_of_project(view, four.cfg, p.id): p.id for p in view.list("project") if p.data["name"] == "Launch"
    }
    ids.update(launches)
    both = projects_named_in(view, "the Launch went well", four.cfg)
    assert set(both) == set(launches.values()), "by name alone either is named"
    on_job = projects_named_in(view, "the Launch went well", four.cfg, frozenset({four.ids["job"]}))
    assert on_job == [launches[four.ids["job"]]]
    assert projects_named_in(view, "the Launch went well", four.cfg, frozenset({four.ids["biza"]})) == [
        launches[four.ids["biza"]]
    ]


# ---- A1: the assistant never files or links across sides -------------------------------------------------------------


def job_run(f):
    """A request on the job's side: a mail the job's source carries."""
    return request_of(f, "input", source=f.held["job"].source)


def refused_across(f, ops, **kw) -> list:
    return [
        p for p in checked(f, ops, request=job_run(f), source=f.held["job"].source, **kw) if p.check == "cross-side"
    ]


def made_there(f, side: str):
    """A series, an entry, a to-do and a fact of the side, for the ops that name an existing record."""
    series = make(f.store, "series", title=f"{TOKENS[side]} weekly", project=f.ids[side], trust="trusted")
    event = make(
        f.store,
        "event",
        title=f"{TOKENS[side]} review",
        start="2026-11-20T10:00:00+00:00",
        project=f.ids[side],
        trust="trusted",
    )
    fact = make(
        f.store,
        "fact",
        text=f"{TOKENS[side]} fact",
        project=f.ids[side],
        trust="trusted",
        evidence={"source": "note", "quote": "x"},
    )
    return SimpleNamespace(series=series, event=event, fact=fact)


def other_side_ops(f) -> dict[str, dict]:
    biz = made_there(f, "biza")
    mine = f.held["job"].action
    quote = "the words"
    return {
        "action.add": {**action_op(f, "Send the figures", "biza"), "evidence": {"quote": quote}},
        "question.add": question_op(f, "Which figures do you want?", "biza"),
        "fact": {"op": "fact", "text": "The figures are final", "project": f.ids["biza"], "evidence": {"quote": quote}},
        "note": {"op": "note", "text": "Figures are final", "project": f.ids["biza"]},
        "event.add": {
            "op": "event.add",
            "title": "Figures review",
            "start": "2026-11-25T10:00:00+00:00",
            "project": f.ids["biza"],
            "evidence": {"quote": quote},
        },
        "record.set project.parent": {
            "op": "record.set",
            "kind": "project",
            "id": make(f.store, "project", name="Sub of job", parent=f.ids["job"]),
            "field": "parent",
            "value": f.ids["biza"],
        },
        "record.set action.event": {
            "op": "record.set",
            "kind": "action",
            "id": mine,
            "field": "event",
            "value": biz.event,
        },
        "record.set action.series": {
            "op": "record.set",
            "kind": "action",
            "id": mine,
            "field": "series",
            "value": biz.series,
        },
        "project.add children": {
            "op": "project.add",
            "name": "Umbrella",
            "parent": f.ids["job"],
            "children": [make(f.store, "project", name="Sub of biz", parent=f.ids["biza"])],
        },
        "action.tie": {"op": "action.tie", "id": mine, "event": biz.event, "evidence": {"quote": quote}},
        "agenda.add": {"op": "agenda.add", "event": biz.event, "action": mine, "evidence": {"quote": quote}},
        "fact.supersedes": {
            "op": "fact",
            "text": "The figures changed",
            "project": f.ids["job"],
            "supersedes": biz.fact,
            "evidence": {"quote": quote},
        },
    }


OTHER_SIDE_OPS = [
    "action.add",
    "question.add",
    "fact",
    "note",
    "event.add",
    "record.set project.parent",
    "record.set action.event",
    "record.set action.series",
    "project.add children",
    "action.tie",
    "agenda.add",
    "fact.supersedes",
]


@pytest.mark.parametrize("name", OTHER_SIDE_OPS)
def test_a_run_on_the_job_is_refused_an_op_naming_a_business_record_and_the_reason_names_both_sides(four, name):
    op = other_side_ops(four)[name]
    found = refused_across(four, [op], raw="the words")
    assert found, f"{name} naming another side's record is refused"
    names = sides.side_names(four.store.read(), four.cfg)
    assert names[four.ids["biza"]] in found[0].message and names[four.ids["job"]] in found[0].message
    assert {p.severity for p in found} == {"refuse"}


def test_the_same_ops_naming_the_runs_own_side_are_not_refused_and_apply(four):
    from engine.applier import apply_changeset

    mine = made_there(four, "job")
    ops = [
        {**action_op(four, "Send the figures", "job"), "evidence": {"quote": "the words"}},
        {"op": "note", "text": "Figures are final", "project": four.ids["job"]},
        {
            "op": "record.set",
            "kind": "action",
            "id": four.held["job"].action,
            "field": "event",
            "value": mine.event,
            "evidence": {"quote": "the words"},
        },
    ]
    assert refused_across(four, ops, raw="the words") == []
    store, cfg = four.store, four.cfg
    cs = CHANGESET.validate_python({"ops": ops}, context={"op_models": store.plugins.ops})
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        tuple(o["op"] for o in ops),
        Inputs(job_run(four), four.held["job"].source, "the words", "", "trusted"),
        actor="assistant",
    )
    cid = apply_changeset(cs, check(cs, ctx), ctx, run=None)
    results = store.read().get("changeset", cid).data["ops"]
    assert [o["status"] for o in results] == ["applied"] * 3, [o["reason"] for o in results]


def test_the_assistant_applying_across_sides_is_refused_at_the_write_boundary_and_nothing_is_filed(four):
    from engine.applier import apply_changeset

    store, cfg = four.store, four.cfg
    op = other_side_ops(four)["action.add"]
    before = len(store.read().list("action"))
    cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        ("action.add",),
        Inputs(job_run(four), four.held["job"].source, "the words", "", "trusted"),
        actor="assistant",
    )
    cid = apply_changeset(cs, [], ctx, run=None)  # the write boundary checks again whatever the caller passed
    outcome = store.read().get("changeset", cid).data["ops"][0]
    assert outcome["status"] == "refused" and "never files or links across sides" in outcome["reason"]
    assert len(store.read().list("action")) == before


def test_the_persons_own_ops_are_not_checked_for_sides(four):
    biz = made_there(four, "biza")
    op = {"op": "record.set", "kind": "action", "id": four.held["job"].action, "field": "event", "value": biz.event}
    assert [p for p in checked(four, [op], request=job_run(four), actor="pm") if p.check == "cross-side"] == []
    assert [p for p in checked(four, [op], request=job_run(four), confirmed=True) if p.check == "cross-side"] == []
    apply_as_person(four.store, four.cfg, [op], "Moved")  # the person's own change applies
    assert four.store.read().get("action", four.held["job"].action).data["event"] == biz.event


def test_a_record_on_no_side_is_never_another_side(four):
    loose = make(four.store, "project", name="Loose end")
    op = {**action_op(four, "Send the figures", None), "project": loose}
    assert refused_across(four, [op], raw="Send the figures") == []


# ---- A2: a request on no side never associates by itself -----------------------------------------------------------


QUOTE = "remind me to check the timesheet"


@pytest.fixture(autouse=True)
def _no_responder():
    yield
    set_responder(None)


def launch_projects(f) -> dict[str, str]:
    """A project of the same name, Launch, inside the business and inside the job."""
    for side in ("biza", "job"):
        apply_as_person(f.store, f.cfg, [{"op": "project.add", "name": "Launch", "parent": f.ids[side]}], "Added")
    view = f.store.read()
    return {sides.side_of_project(view, f.cfg, p.id): p.id for p in view.list("project") if p.data["name"] == "Launch"}


def files_to(f, project: str, extra=()):
    def respond(task) -> str:
        todo = {"op": "action.add", "text": TODO, "owners": ["me"], "project": project, "evidence": {"quote": QUOTE}}
        return json.dumps({"summary": "Filed.", "ops": [todo, *extra]})

    return respond


def todos(f) -> list:
    return [a for a in f.store.read().list("action") if a.data["text"] == TODO]


def test_a_bare_note_that_files_to_a_business_project_makes_the_to_do_unfiled_and_asks_the_side_once(four):
    launch = launch_projects(four)[four.ids["biza"]]
    request = hand(four)
    extra = [{"op": "note", "text": "The timesheet is Friday's", "evidence": {"quote": QUOTE}}]
    run(four, request, files_to(four, launch, extra))
    (made,) = todos(four)
    assert made.data.get("project") is None, "no similar-name guess applies without the pick"
    (line,) = lines(four)
    assert line.request == request and TODO in line.text.replace("a to-do", TODO) or line.text
    held = four.store.read().get("request", request).data["needs_side"]
    assert held["wants"] == "" and len(held["proposed"]) == 1
    cs = four.store.read().get("changeset", held["proposed"][0]["changeset"]).data["ops"]
    assert [o["status"] for o in cs] == ["applied", "applied"]
    from engine.today_queue import queue

    held_lines = [x for x in queue(four.ws, four.store, four.cfg, NOW) if x.kind == "held"]
    assert held_lines == [], "one line asks for the side"


def test_picking_the_job_leaves_the_to_do_off_the_business_project_and_keeps_it(four):
    launch = launch_projects(four)[four.ids["biza"]]
    request = hand(four)
    run(four, request, files_to(four, launch))
    pick(four, request, four.ids["job"])
    (made,) = todos(four)
    assert made.data.get("project") is None and lines(four) == []


def test_picking_the_job_drops_a_note_for_the_business_project_with_a_note_in_what_changed(four):
    launch = launch_projects(four)[four.ids["biza"]]
    request = hand(four)
    kept = {"op": "note", "text": "The timesheet is Friday's", "project": launch, "evidence": {"quote": QUOTE}}
    run(four, request, lambda task: json.dumps({"summary": "Kept.", "ops": [kept]}))
    changeset = four.store.read().get("request", request).data["needs_side"]["proposed"][0]["changeset"]
    assert [o["status"] for o in four.store.read().get("changeset", changeset).data["ops"]] == ["held"]
    pick(four, request, four.ids["job"])
    outcome = four.store.read().get("changeset", changeset).data["ops"][0]
    assert outcome["status"] == "refused" and "another side than the one you picked" in outcome["reason"]
    assert four.store.read().get("changeset", changeset).data["status"] == "applied"


def test_picking_that_business_applies_the_filing_to_its_project(four):
    launch = launch_projects(four)[four.ids["biza"]]
    request = hand(four)
    run(four, request, files_to(four, launch))
    changeset = four.store.read().get("request", request).data["needs_side"]["proposed"][0]["changeset"]
    pick(four, request, four.ids["biza"])
    (made,) = todos(four)
    assert made.data["project"] == launch and lines(four) == []
    assert four.store.read().get("changeset", changeset).data["ops"][0]["status"] == "applied"
    assert drafts_of(four) == [], "nothing outward was asked, so nothing is drafted"


def test_leaving_it_for_no_side_keeps_the_to_do_with_no_project(four):
    launch = launch_projects(four)[four.ids["biza"]]
    request = hand(four)
    run(four, request, files_to(four, launch))
    pick(four, request, None)
    (made,) = todos(four)
    assert made.data.get("project") is None and lines(four) == []


def test_a_note_that_files_nothing_to_an_existing_record_is_asked_nothing(four):
    request = hand(four)
    run(four, request, files_to(four, None))
    assert len(todos(four)) == 1 and lines(four) == []


def drafts_of(f):
    return [r for r in f.store.read().list("request") if r.data["task"] == "side-draft"]


NOW = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)


# ---- E1: a person's role, organization, team and stance never govern another side by assumption ----


def shared_person(f, **fields) -> str:
    """One real person on the job and on the first business, with a stance and a role."""
    person = f.held["job"].person
    with f.store.transaction() as tx:
        tx.update(
            "person",
            person,
            {"sides": [f.ids["job"], f.ids["biza"]], "stance": "watch", "role": "Team lead", **fields},
            _PM,
            read_version=tx.get("person", person).version,
        )
    return person


def owes(f, person: str, side: str) -> str:
    return make(
        f.store,
        "action",
        text=f"Send the {TOKENS[side]} report",
        owners=[{"person": person}],
        project=f.ids[side],
        status="open",
    )


def to_send(f) -> set[str]:
    return followups.actions_to_send(f.store, f.cfg)


def stance_on(f, person: str, side: str) -> str:
    return stance_of(f.store.read(), f.cfg.steward, person, f.ids[side])


def say(f, person: str, side: str) -> None:
    apply_as_person(f.store, f.cfg, [{"op": "person.facts_side", "id": person, "side": side}], "Said")


def test_a_stance_taught_on_the_job_does_not_silence_a_business_follow_up_for_the_same_person(four):
    person = shared_person(four, facts_side=four.ids["job"])
    on_job, on_biz = owes(four, person, "job"), owes(four, person, "biza")
    assert stance_on(four, person, "job") == "watch"
    assert stance_on(four, person, "biza") == four.cfg.steward.default_stance
    sending = to_send(four)
    assert on_biz in sending and on_job not in sending, "the business is followed up; the job's is only watched"


def test_a_value_with_no_side_applies_to_neither_side_until_the_person_answers(four):
    person = shared_person(four)
    on_job, on_biz = owes(four, person, "job"), owes(four, person, "biza")
    assert stance_on(four, person, "job") == stance_on(four, person, "biza") == four.cfg.steward.default_stance
    assert {on_job, on_biz} <= to_send(four)
    (line,) = [x for x in queue(four.ws, four.store, four.cfg, NOW) if x.kind == "person_side"]
    assert line.person == person and sorted(line.choices) == sorted([four.ids["job"], four.ids["biza"]])
    assert line.group == "decide" and len(line.names) == len(line.choices)
    say(four, person, four.ids["job"])
    assert [x for x in queue(four.ws, four.store, four.cfg, NOW) if x.kind == "person_side"] == []
    assert stance_on(four, person, "job") == "watch" and on_job not in to_send(four)


def test_every_side_applies_to_both_and_the_answer_is_the_persons_with_undo(four):
    from engine.applier import undo

    person = shared_person(four)
    owes(four, person, "job"), owes(four, person, "biza")
    cs = apply_as_person(four.store, four.cfg, [{"op": "person.facts_side", "id": person, "side": "all"}], "Said")
    assert stance_on(four, person, "job") == stance_on(four, person, "biza") == "watch"
    assert undo(four.store, cs).restored
    assert four.store.read().get("person", person).data.get("facts_side") is None
    assert stance_on(four, person, "biza") == four.cfg.steward.default_stance


def test_a_person_on_one_side_holds_there_only_and_is_never_asked(four):
    # S-0913 (design 6.34): a side reads only its own relationship, so a person on the job alone is seen as the
    # workspace's default on a side they aren't on.
    person = four.held["job"].person
    with four.store.transaction() as tx:
        found = tx.get("person", person)
        tx.update("person", person, {"stance": "watch", "sides": [four.ids["job"]]}, _PM, read_version=found.version)
    assert stance_on(four, person, "job") == "watch"
    assert stance_on(four, person, "biza") == four.cfg.steward.default_stance
    assert [x for x in queue(four.ws, four.store, four.cfg, NOW) if x.kind == "person_side"] == []


def test_the_side_answered_must_be_one_the_person_is_on_and_only_the_person_answers(four):
    person = shared_person(four)
    with pytest.raises(Exception, match="not one of the sides"):
        say(four, person, four.ids["bizb"])
    found = checked(four, [{"op": "person.facts_side", "id": person, "side": "all"}], request=job_run(four))
    assert any(p.check == "person-only" for p in found), "the assistant never answers for the person"
    edit = {
        "op": "record.edit",
        "record": {"kind": "person", "id": person},
        "fields": {"facts_side": four.ids["bizb"]},
        "read_version": four.store.read().get("person", person).version,
    }
    with pytest.raises(Exception, match="not one of the sides"):
        apply_as_person(four.store, four.cfg, [edit], "Edited")


@pytest.mark.parametrize(
    "op",
    [
        lambda f, p: {"op": "person.stance", "id": p, "stance": "report_to", "evidence": {"quote": "words"}},
        lambda f, p: {
            "op": "record.set",
            "kind": "person",
            "id": p,
            "field": "role",
            "value": "Client",
            "evidence": {"quote": "words"},
        },
        lambda f, p: {
            "op": "record.set",
            "kind": "person",
            "id": p,
            "field": "org",
            "value": "Acme",
            "evidence": {"quote": "words"},
        },
        lambda f, p: {
            "op": "record.set",
            "kind": "person",
            "id": p,
            "field": "why_they_matter",
            "value": "Signs",
            "evidence": {"quote": "words"},
        },
    ],
)
def test_the_assistants_change_of_a_persons_details_waits_for_the_person_naming_the_sides(four, op):
    person = shared_person(four, facts_side=four.ids["job"])
    found = [
        p for p in checked(four, [op(four, person)], request=job_run(four), raw="words") if p.check == "person-sides"
    ]
    assert found and found[0].severity == "hold"
    names = sides.side_names(four.store.read(), four.cfg)
    assert names[four.ids["job"]] in found[0].message and names[four.ids["biza"]] in found[0].message


def test_the_assistants_change_for_a_person_on_one_side_is_not_held(four):
    person = four.held["job"].person
    op = {
        "op": "record.set",
        "kind": "person",
        "id": person,
        "field": "role",
        "value": "Client",
        "evidence": {"quote": "words"},
    }
    assert [p for p in checked(four, [op], request=job_run(four), raw="words") if p.check == "person-sides"] == []


def test_a_packet_on_a_side_reads_a_persons_details_only_when_they_hold_for_it(four):
    person = shared_person(four, facts_side=four.ids["job"])
    for side, shown in (("job", True), ("biza", False)):
        scope = provenance.scope_for(four.store, four.cfg, frozenset({four.ids[side]}))
        with provenance.bound_to(scope):
            text = packets_module._people(four.store, four.cfg)
        line = next(x for x in text.splitlines() if x.startswith(f"- {person}"))
        assert ("Team lead" in line and "only watches" in line) is shown
    say(four, person, "all")
    scope = provenance.scope_for(four.store, four.cfg, frozenset({four.ids["biza"]}))
    with provenance.bound_to(scope):
        line = next(x for x in packets_module._people(four.store, four.cfg).splitlines() if x.startswith(f"- {person}"))
    assert "Team lead" in line and "only watches" in line


def test_a_packet_shows_how_someone_relates_to_the_user_only_on_the_personal_side(four):
    """S-1272: the people list of a personal-side run carries the relation the user set up, so the assistant records no
    second fact saying it; a work side's run, and a run on no side, never read it."""
    person = shared_person(four, relation="my daughter", sides=[four.ids["personal"], four.ids["job"]])
    seen = {}
    for side in ("personal", "job"):
        scope = provenance.scope_for(four.store, four.cfg, frozenset({four.ids[side]}))
        with provenance.bound_to(scope):
            seen[side] = packets_module._people(four.store, four.cfg)
    line = next(x for x in seen["personal"].splitlines() if x.startswith(f"- {person}"))
    assert "relation: " in line and "my daughter" in line
    assert "my daughter" not in seen["job"]
    assert "my daughter" not in packets_module._people(four.store, four.cfg), "a run on no side never reads it"


def test_the_search_tells_projects_of_one_name_apart_by_their_side(four):
    from engine.header_search import search

    for side in ("job", "biza"):
        apply_as_person(
            four.store, four.cfg, [{"op": "project.add", "name": "Launch", "parent": four.ids[side]}], "Added"
        )
    hits = [h for h in search(four.store, four.cfg, "launch", TODAY) if h.kind == "project" and h.title == "Launch"]
    names = sides.side_names(four.store.read(), four.cfg)
    assert sorted(h.detail for h in hits) == sorted([names[four.ids["job"]], names[four.ids["biza"]]])


# ---- S-1008: a contact detail, a relation or a sender's address from mail is its own question -----------------------


def _held_from(f, side: str, ops: list[dict], raw: str) -> tuple[str, list[dict], str]:
    """Apply an assistant's ops from a message on one side, returning the changeset, its outcomes and its request."""
    from engine.applier import apply_changeset

    source = f.held[side].source
    request = request_of(f, "input", source=source)
    cs = CHANGESET.validate_python({"ops": ops}, context={"op_models": f.store.plugins.ops})
    ctx = Context(
        f.store,
        f.cfg,
        People(f.store, f.cfg),
        tuple(f.store.plugins.ops),
        Inputs(request, source, raw, raw, "untrusted"),
        actor="assistant",
    )
    cs_id = apply_changeset(cs, [], ctx, run=None, now=datetime.now(UTC))
    return cs_id, f.store.read().get("changeset", cs_id).data["ops"], request


def _asked(f, outcome: dict, request: str) -> dict | None:
    from engine import held_ask

    return held_ask.describe(
        f.store.read(), People(f.store, f.cfg), outcome["op"], cfg=f.cfg, reason=outcome.get("reason"), request=request
    )


def _on_both(f) -> str:
    """The job's person, also kept on the second business: one person on two sides."""
    person = f.held["job"].person
    with f.store.transaction() as tx:
        found = tx.get("person", person)
        tx.update("person", person, {"sides": [f.ids["job"], f.ids["biza"]]}, _PM, read_version=found.version)
    return person


def test_a_phone_number_from_mail_is_asked_with_the_person_value_side_and_words_and_yes_undoes(four):
    from engine.applier import release, undo

    person = _on_both(four)
    name = four.store.read().get("person", person).data["full_name"]
    words = f"{name}, mobile 555 0142"
    op = {"op": "person.contact", "person": person, "kind": "phone", "value": "555 0142", "evidence": {"quote": words}}
    cs_id, (outcome,), request = _held_from(four, "biza", [op], f"From: office@biz.example.com\n\n{words}")
    assert outcome["status"] == "held"
    asked = _asked(four, outcome, request)
    side = four.store.read().get("project", four.ids["biza"]).data["name"]
    assert asked == {
        "ask": "contact",
        "item": name,
        "value": "555 0142",
        "detail_kind": "phone",
        "side_name": side,
        "quote": words,
    }, "the question names the kind, the person, the value, the side it came from and the quoted words"
    assert "555 0142" not in str(four.store.read().get("person", person).data.get("how_to_reach"))
    release(four.store, four.cfg, cs_id, 0)
    assert "555 0142" in str(four.store.read().get("person", person).data.get("how_to_reach"))
    assert undo(four.store, cs_id).restored == [0]
    assert "555 0142" not in str(four.store.read().get("person", person).data.get("how_to_reach"))


def test_a_relation_from_mail_is_asked_with_its_side_and_no_leaves_the_person_untouched(four):
    from engine.applier import decline_held

    person = _on_both(four)
    name = four.store.read().get("person", person).data["full_name"]
    words = f"{name} is our bookkeeper now"
    op = {"op": "record.set", "kind": "person", "id": person, "field": "relation", "value": "our bookkeeper"}
    op["evidence"] = {"quote": words}
    cs_id, (outcome,), request = _held_from(four, "job", [op], f"From: someone@job.example.com\n\n{words}.")
    assert outcome["status"] == "held"
    asked = _asked(four, outcome, request)
    assert asked is not None and asked["ask"] == "relation" and asked["item"] == name
    assert asked["value"] == "our bookkeeper" and asked["quote"] == words
    assert asked["side_name"] == four.store.read().get("project", four.ids["job"]).data["name"]
    before = four.store.read().get("person", person)
    decline_held(four.store, cs_id, 0)
    after = four.store.read().get("person", person)
    assert after.data.get("relation") is None and after.version == before.version


def test_a_sender_for_a_friend_saved_with_only_a_name_is_asked_is_this_them_and_yes_saves_and_undoes(four):
    from engine.applier import decline_held, release, undo

    friend = _named_only(four, "personal")
    raw = "From: Pat Lee <pat.lee@home.example.com>\nTo: me@example.com\nSubject: dinner\n\nSee you at eight."
    source = four.held["personal"].source
    request = request_of(four, "input", source=source)
    offered = sender_link_offer(four, raw)
    cs_id, (outcome,), request = _held_from(four, "personal", offered, raw)
    asked = _asked(four, outcome, request)
    assert asked is not None and asked["ask"] == "sender" and asked["item"] == "Pat Lee"
    assert asked["value"] == "pat.lee@home.example.com" and asked["quote"].startswith("From: Pat Lee")
    assert asked["side_name"] == four.store.read().get("project", four.ids["personal"]).data["name"]
    release(four.store, four.cfg, cs_id, 0)
    reached = str(four.store.read().get("person", friend).data.get("how_to_reach"))
    assert "pat.lee@home.example.com" in reached
    assert undo(four.store, cs_id).restored == [0]
    assert "pat.lee@home.example.com" not in str(four.store.read().get("person", friend).data.get("how_to_reach"))
    # No leaves both the address and the message's link untouched.
    cs_two, _, _ = _held_from(four, "personal", sender_link_offer(four, raw), raw)
    decline_held(four.store, cs_two, 0)
    assert "pat.lee@home.example.com" not in str(four.store.read().get("person", friend).data.get("how_to_reach"))
    on_personal = People.for_input(four.store, four.cfg, request, "")
    assert on_personal.match_entries(["Pat Lee <pat.lee@home.example.com>"]) == set()


def sender_link_offer(f, raw: str) -> list[dict]:
    """The address the rule offers for the sender of `raw`, as op dicts."""
    from engine import sender_link

    people = People(f.store, f.cfg)
    offered = sender_link.proposals(raw, f.store.read(), f.cfg, people, "email", [])
    return [o.model_dump(exclude_none=True) for o in offered]


# ---- An item on another side is never changed by itself (S-1286) ----------------------------------------------------


def _waits_across(f, ops, **kw) -> list:
    return [p for p in checked(f, ops, **kw) if p.check == cross_side.CHANGE_WAITS]


def test_a_mail_on_one_side_closing_a_to_do_on_another_waits_for_the_persons_yes_and_is_not_refused(four):
    op = {"op": "action.close", "id": four.held["biza"].action}
    kw = {"request": job_run(four), "source": four.held["job"].source}
    waits = _waits_across(four, [op], **kw)
    assert len(waits) == 1 and waits[0].severity == "hold"
    names = sides.side_names(four.store.read(), four.cfg)
    assert names[four.ids["job"]] in waits[0].message and names[four.ids["biza"]] in waits[0].message
    assert four.held["biza"].action not in waits[0].message  # said in words, not by id
    assert [p for p in checked(four, [op], **kw) if p.check == "cross-side"] == []


def test_every_kind_of_change_to_another_sides_item_waits(four):
    there = four.held["biza"].action
    ops = [
        {"op": "action.drop", "id": there, "reason": "not needed"},
        {"op": "record.set", "kind": "action", "id": there, "field": "due", "value": "2026-11-30"},
    ]
    for op in ops:
        assert _waits_across(four, [op], request=job_run(four), source=four.held["job"].source), op["op"]


def test_a_change_to_an_item_on_the_runs_own_side_does_not_wait(four):
    op = {"op": "action.close", "id": four.held["job"].action}
    assert _waits_across(four, [op], request=job_run(four), source=four.held["job"].source) == []


def test_the_persons_own_note_on_one_side_asking_to_close_anothers_to_do_is_their_yes(four):
    own = request_of(four, "pm", project=four.ids["job"])
    op = {"op": "action.close", "id": four.held["biza"].action}
    assert _waits_across(four, [op], request=own) == []
    assert _waits_across(four, [op], request=own, actor="pm") == []
    assert _waits_across(four, [op], request=job_run(four), confirmed=True) == []


def test_a_change_waiting_across_sides_applies_nothing_until_the_person_says_yes(four):
    from engine.applier import apply_changeset, release

    store, cfg = four.store, four.cfg
    there = four.held["biza"].action
    cs = CHANGESET.validate_python(
        {"ops": [{"op": "action.close", "id": there, "evidence": {"quote": "the words"}}]},
        context={"op_models": store.plugins.ops},
    )
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        ("action.close",),
        Inputs(job_run(four), four.held["job"].source, "the words", "", "trusted"),
        actor="assistant",
    )
    cid = apply_changeset(cs, check(cs, ctx), ctx, run=None)
    outcome = store.read().get("changeset", cid).data["ops"][0]
    assert outcome["status"] == "held" and "waits for your yes" in outcome["reason"]
    assert store.read().get("action", there).data["status"] == "open"
    release(store, cfg, cid, 0)
    assert store.read().get("action", there).data["status"] != "open"
