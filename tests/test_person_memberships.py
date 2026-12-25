"""One person, many side memberships, many roles (design 6.34, S-0913).

The owner's example runs through these tests: someone who is a peer consultant at the person's job and both a beta
reader and a beta tester in the person's own business, with one identity and one set of contact details. Each side reads
only its own membership. Built on the four-sided fixture (`tests/trust_fixture.py`)."""

from __future__ import annotations

from typing import Any

import pytest

from engine import person_facts
from engine.person_memberships import move_stored, moved
from engine.scope import stance_of
from engine.storage import WriteContext
from engine.storage.export import export_data
from tests import trust_fixture as shared

base, env, four = shared.base, shared.env, shared.four

_PM = WriteContext(actor="pm", trust="trusted", op="test.memberships")


def _set(f: Any, person: str, **fields: Any) -> dict[str, Any]:
    with f.store.transaction() as tx:
        tx.update("person", person, fields, _PM, read_version=tx.get("person", person).version)
    return dict(f.store.read().get("person", person).data)


def _person(f: Any) -> str:
    return f.held["job"].person


# The migration, case by case.


def test_a_person_on_one_side_takes_their_values_onto_that_sides_membership(four):
    data = _set(four, _person(four), sides=[four.ids["job"]], role="peer consultant", stance="alongside")
    changes = moved(data)
    assert changes is not None
    assert changes["memberships"] == [
        {"side": four.ids["job"], "roles": [{"name": "peer consultant"}], "stance": "alongside"}
    ]
    assert changes["role"] is None and changes["stance"] is None


def test_the_job_and_gig_person_keeps_the_job_role_on_the_job_and_starts_empty_in_the_business(four):
    job, biz = four.ids["job"], four.ids["biza"]
    person = _person(four)
    reach = dict(four.store.read().get("person", person).data.get("how_to_reach") or {})
    _set(four, person, sides=[job, biz], role="peer consultant", stance="manage", facts_side=job)
    assert move_stored(four.store) >= 1
    data = dict(four.store.read().get("person", person).data)
    assert [m["side"] for m in data["memberships"]] == [job, biz]
    assert person_facts.on_side(data, job)["role"] == "peer consultant"
    assert person_facts.on_side(data, biz)["role"] is None
    assert data.get("role") is None and data.get("facts_side") is None
    assert (data.get("how_to_reach") or {}) == reach, "one set of contact details, untouched"
    # The business roles are added to the business's own membership.
    members = [dict(m) for m in data["memberships"]]
    members[1]["roles"] = [{"name": "beta reader"}, {"name": "beta tester"}]
    data = _set(four, person, memberships=members)
    assert person_facts.on_side(data, biz)["role"] == "beta reader, beta tester"
    assert "beta" not in str(person_facts.on_side(data, job)), "the business's roles never show on the job"
    assert "peer consultant" not in str(person_facts.on_side(data, biz)), "the job's role never shows in the business"
    assert stance_of(four.store.read(), four.cfg.steward, person, biz) == four.cfg.steward.default_stance
    assert stance_of(four.store.read(), four.cfg.steward, person, job) == "manage"


def test_values_said_to_hold_for_every_side_go_onto_each_sides_membership(four):
    job, biz = four.ids["job"], four.ids["biza"]
    data = _set(four, _person(four), sides=[job, biz], stance="watch", facts_side="all")
    changes = moved(data)
    assert [m.get("stance") for m in changes["memberships"]] == ["watch", "watch"]


def test_values_on_several_sides_with_no_side_said_stay_on_the_person_for_them_to_place(four):
    job, biz = four.ids["job"], four.ids["biza"]
    data = _set(four, _person(four), sides=[job, biz], role="Team lead", stance="watch")
    changes = moved(data)
    assert changes["memberships"] == [{"side": job}, {"side": biz}]
    assert "role" not in changes and "stance" not in changes, "nothing is guessed: the values stay where they are"
    after = {**data, **changes}
    assert person_facts.undecided(after), "Today still asks which side they are for"
    assert person_facts.on_side(after, job)["stance"] is None
    assert person_facts.on_side(after, None)["stance"] is None


def test_a_person_on_no_side_and_a_forgotten_person_are_left_alone(four):
    assert moved({"full_name": "x", "role": "Team lead"}) is None
    assert moved({"full_name": "x", "sides": ["a"], "forgotten_on": "2026-01-01"}) is None


def test_the_move_runs_once(four):
    _set(four, _person(four), sides=[four.ids["job"]], role="peer consultant")
    assert move_stored(four.store) >= 1
    assert move_stored(four.store) == 0


def test_values_said_for_a_side_the_person_has_left_stay_undecided_and_are_asked_about_once(four):
    from datetime import UTC, datetime

    from engine.applier import apply_as_person
    from engine.today_queue import queue

    job, biz = four.ids["job"], four.ids["biza"]
    person = _person(four)
    now = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)
    _set(four, person, sides=[biz], role="Team lead", stance="watch", facts_side=job)
    assert move_stored(four.store) >= 1
    data = dict(four.store.read().get("person", person).data)
    assert [m["side"] for m in data["memberships"]] == [biz]
    assert person_facts.role_text(data["memberships"][0]) is None, "the side they are on starts empty"
    assert data["role"] == "Team lead" and data["facts_side"] == job, "the values stay on the person, undecided"
    assert person_facts.on_side(data, biz)["role"] is None, "the side they are on never reads the other side's values"
    assert person_facts.on_side(data, None)["stance"] is None, "nor does work on no side"
    assert person_facts.undecided(data)
    # Starting again moves nothing and asks once.
    assert move_stored(four.store) == 0
    for _ in range(2):
        asks = [x for x in queue(four.ws, four.store, four.cfg, now) if x.kind == "person_side" and x.person == person]
        assert len(asks) == 1 and asks[0].choices == [biz]
    apply_as_person(four.store, four.cfg, [{"op": "person.facts_side", "id": person, "side": biz}], "Said")
    data = dict(four.store.read().get("person", person).data)
    assert person_facts.on_side(data, biz)["role"] == "Team lead" and data.get("facts_side") is None
    assert not [x for x in queue(four.ws, four.store, four.cfg, now) if x.kind == "person_side" and x.person == person]


# The one read door.


def test_the_memberships_list_never_leaves_the_door(four):
    job, biz = four.ids["job"], four.ids["biza"]
    data = {
        "full_name": "x",
        "sides": [job, biz],
        "memberships": [{"side": job, "roles": [{"name": "peer consultant"}]}, {"side": biz, "stance": "manage"}],
    }
    for side in (job, biz, None):
        assert "memberships" not in person_facts.on_side(data, side)
    assert person_facts.on_side(data, None)["role"] is None, "work on no side sees no side's membership"
    assert person_facts.value(data, "stance", biz) == "manage"
    assert person_facts.value(data, "stance", job) is None


def test_placing_undecided_values_puts_them_on_that_sides_membership_and_undo_takes_them_back(four):
    from engine.applier import apply_as_person, undo

    job, biz = four.ids["job"], four.ids["biza"]
    person = _person(four)
    _set(four, person, sides=[job, biz], role="Team lead", stance="watch")
    move_stored(four.store)
    cs = apply_as_person(four.store, four.cfg, [{"op": "person.facts_side", "id": person, "side": biz}], "Said")
    data = dict(four.store.read().get("person", person).data)
    assert person_facts.on_side(data, biz)["stance"] == "watch"
    assert person_facts.on_side(data, biz)["role"] == "Team lead"
    assert person_facts.on_side(data, job)["stance"] is None
    assert not person_facts.undecided(data)
    assert undo(four.store, cs).restored
    assert person_facts.undecided(dict(four.store.read().get("person", person).data))


def test_forgetting_a_person_blanks_every_side_they_were_on_and_what_they_were_there(four):
    import sqlite3

    from engine.applier import apply_as_person

    job, biz = four.ids["job"], four.ids["biza"]
    person = _person(four)
    marker = "Tidewatch steward"
    _set(
        four,
        person,
        sides=[job, biz],
        memberships=[
            {"side": job, "roles": [{"name": marker}], "stance": "manage", "team": "TEAM-1"},
            {"side": biz, "roles": [{"name": "beta reader"}], "track_only": True},
        ],
    )
    version = four.store.read().get("person", person).version
    forget = [{"op": "person.forget", "person": person, "read_version": version}]
    apply_as_person(four.store, four.cfg, forget, "Forgot")
    data = dict(four.store.read().get("person", person).data)
    assert data["memberships"] == [] and data["sides"] == []
    assert not any(data.get(f) for f in ("org", "team", "stance", "track_only", "facts_side", "side"))
    conn = sqlite3.connect(four.store.path)
    try:
        rows = conn.execute("SELECT * FROM records").fetchall() + conn.execute("SELECT * FROM ledger").fetchall()
    finally:
        conn.close()
    assert marker not in repr(rows), "the role is gone from the record and the ledger"
    out = four.store.path.parent / "forget-export"
    files = export_data(four.store, out)
    assert files and not any(marker in f.read_text(errors="replace", encoding="utf-8") for f in files if f.is_file()), (
        "and the export"
    )


# The person's own membership changes.


def test_adding_an_existing_person_to_a_side_editing_what_they_do_there_and_taking_them_off_each_undo(four):
    from engine.applier import apply_as_person, undo

    job, biz = four.ids["job"], four.ids["biza"]
    person = _person(four)
    _set(four, person, sides=[job], memberships=[{"side": job, "roles": [{"name": "peer consultant"}]}])
    joined = apply_as_person(
        four.store,
        four.cfg,
        [{"op": "person.join", "id": person, "side": biz, "fields": {"roles": [{"name": "beta reader"}]}}],
        "Added",
    )
    data = dict(four.store.read().get("person", person).data)
    assert set(data["sides"]) == {job, biz}
    assert person_facts.on_side(data, biz)["role"] == "beta reader"
    changed = apply_as_person(
        four.store,
        four.cfg,
        [
            {
                "op": "person.membership",
                "id": person,
                "side": biz,
                "fields": {"roles": [{"name": "beta reader"}, {"name": "beta tester"}], "stance": "manage"},
            }
        ],
        "Changed",
    )
    data = dict(four.store.read().get("person", person).data)
    assert person_facts.on_side(data, biz)["role"] == "beta reader, beta tester"
    assert person_facts.on_side(data, job)["role"] == "peer consultant", "the other side is untouched"
    assert person_facts.on_side(data, job)["stance"] is None
    left = apply_as_person(four.store, four.cfg, [{"op": "person.leave", "id": person, "side": biz}], "Took off")
    data = dict(four.store.read().get("person", person).data)
    assert biz not in data["sides"] and person_facts.membership_of(data, biz) is None
    for cs in (left, changed, joined):
        assert undo(four.store, cs).restored
    data = dict(four.store.read().get("person", person).data)
    assert data["sides"] == [job] and person_facts.membership_of(data, biz) is None


def test_a_membership_change_names_a_side_they_are_on_and_the_assistant_never_makes_one(four):
    from engine.applier import apply_as_person

    job, biz = four.ids["job"], four.ids["biza"]
    person = _person(four)
    _set(four, person, sides=[job], memberships=[{"side": job}])
    with pytest.raises(Exception, match="aren't on that side"):
        apply_as_person(
            four.store, four.cfg, [{"op": "person.membership", "id": person, "side": biz, "fields": {}}], "Changed"
        )
    with pytest.raises(Exception, match="already on that side"):
        apply_as_person(four.store, four.cfg, [{"op": "person.join", "id": person, "side": job}], "Added")


def test_a_stance_for_someone_on_several_sides_goes_on_the_side_named_and_never_on_another(four):
    from engine.applier import apply_as_person

    job, biz = four.ids["job"], four.ids["biza"]
    person = _person(four)
    _set(four, person, sides=[job, biz], memberships=[{"side": job}, {"side": biz}])
    with pytest.raises(Exception, match="say which side"):
        apply_as_person(four.store, four.cfg, [{"op": "person.stance", "id": person, "stance": "watch"}], "Said")
    apply_as_person(
        four.store, four.cfg, [{"op": "person.stance", "id": person, "stance": "watch", "side": job}], "Said"
    )
    assert stance_of(four.store.read(), four.cfg.steward, person, job) == "watch"
    assert stance_of(four.store.read(), four.cfg.steward, person, biz) == four.cfg.steward.default_stance


def test_an_older_edit_of_a_role_lands_on_a_persons_only_side_and_is_refused_for_several(four):
    from engine.applier import apply_as_person

    job, biz = four.ids["job"], four.ids["biza"]
    person = _person(four)

    def edit(fields):
        version = four.store.read().get("person", person).version
        op = {
            "op": "record.edit",
            "record": {"kind": "person", "id": person},
            "fields": fields,
            "read_version": version,
        }
        return apply_as_person(four.store, four.cfg, [op], "Edited")

    _set(four, person, sides=[job], memberships=[{"side": job}])
    edit({"role": "peer consultant", "stance": "manage"})
    data = dict(four.store.read().get("person", person).data)
    assert person_facts.on_side(data, job)["role"] == "peer consultant" and data.get("role") is None
    assert stance_of(four.store.read(), four.cfg.steward, person, job) == "manage"
    _set(four, person, sides=[job, biz], memberships=[*data["memberships"], {"side": biz}])
    with pytest.raises(Exception, match="say which side"):
        edit({"role": "beta reader"})
    edit({"sides": [biz]})
    data = dict(four.store.read().get("person", person).data)
    assert person_facts.membership_of(data, job) is None, "a side taken away takes its membership with it"


# Every read of a side's values goes through the door (S-0913, part R).


def _gig(f: Any) -> dict[str, str]:
    """The job-and-gig person: a peer consultant on a team and organization at the job, a beta reader and beta tester on
    another team and organization in the business. Returns their id and the ids and names the two sides give them."""
    job, biz = f.ids["job"], f.ids["biza"]
    made = {
        "job_team": shared.make(f.store, "team", name="Delivery crew"),
        "biz_team": shared.make(f.store, "team", name="Reader circle"),
        "job_org": shared.make(f.store, "organization", name="Day Job Org"),
        "biz_org": shared.make(f.store, "organization", name="Gig Press"),
    }
    made["person"] = shared.make(
        f.store,
        "person",
        full_name="Gig Person",
        name_verified=True,
        sides=[job, biz],
        how_to_reach={"email": "gig@gig-press.example.com"},
        memberships=[
            {
                "side": job,
                "roles": [{"name": "peer consultant"}],
                "team": made["job_team"],
                "org": made["job_org"],
                "stance": "manage",
            },
            {
                "side": biz,
                "roles": [{"name": "beta reader"}, {"name": "beta tester"}],
                "team": made["biz_team"],
                "org": made["biz_org"],
                "stance": "alongside",
            },
        ],
    )
    return made


def _action_on(f: Any, side: str, person: str) -> Any:
    project = f.ids[side]
    action_id = shared.make(f.store, "action", text="Send the notes", owners=[{"person": person}], project=project)
    return f.store.read().get("action", action_id)


def test_an_owner_is_named_with_the_team_of_the_side_the_work_is_on(four):
    from engine.names import People

    gig = _gig(four)
    people = People(four.store, four.cfg)
    people.owner_format = "{full_name} ({team})"
    entry = {"person": gig["person"]}
    job_line = people.owner(entry, _action_on(four, "job", gig["person"]).data)
    biz_line = people.owner(entry, _action_on(four, "biza", gig["person"]).data)
    assert "Delivery crew" in job_line and "Reader circle" not in job_line
    assert "Reader circle" in biz_line and "Delivery crew" not in biz_line
    assert "crew" not in people.owner(entry) and "circle" not in people.owner(entry), "no side, no side's team"


def test_a_records_page_names_an_owner_with_the_team_of_the_work_side(four):
    from engine import record_page

    gig = _gig(four)
    _action_on(four, "biza", gig["person"])
    shown = record_page.page(
        four.store, "project", four.ids["biza"], pm=four.me, owner_format="{full_name} ({team})", cfg=four.cfg
    )
    assert shown is not None
    text = str(shown)
    assert "Reader circle" in text and "Delivery crew" not in text


def test_a_section_for_a_side_names_the_organization_of_that_side(four):
    from datetime import date

    from engine import followups

    gig = _gig(four)
    for side in ("job", "biza"):
        shared.make(
            four.store,
            "question",
            to=gig["person"],
            title=f"Question on {side}",
            projects=[four.ids[side]],
            status="open",
        )
    found = {
        s.side: s.org_name
        for s in followups.sections_by_side(four.store, four.cfg, date(2026, 10, 19))
        if s.person == gig["person"]
    }
    assert found.get(four.ids["job"]) == "Day Job Org"
    assert found.get(four.ids["biza"]) == "Gig Press"


def test_a_message_opens_with_a_relation_only_for_someone_whose_only_side_is_personal(four):
    from engine import greetings
    from engine.names import People

    gig = _gig(four)
    with four.store.transaction() as tx:
        tx.update(
            "person", gig["person"], {"relation": "sister"}, _PM, read_version=tx.get("person", gig["person"]).version
        )
    people = People(four.store, four.cfg)
    assert gig["person"] not in people.own_life
    assert greetings.opening(four.cfg, people, gig["person"]) == four.cfg.language.messages.greeting.format(
        first_name=people.first_name(gig["person"])
    ), "a person on the job and the business gets no relation's opening"
    from engine import packet as packets
    from engine import provenance

    for scope in (frozenset({four.ids["job"]}), frozenset({four.ids["biza"]}), None):
        bound = provenance.scope_for(four.store, four.cfg, scope) if scope else None
        with provenance.bound_to(bound):
            assert "sister" not in packets._people(four.store, four.cfg), "a relation never reaches a packet"


def test_a_mail_domain_is_decided_by_an_organization_only_on_the_side_it_is_the_organization_of(four):
    from engine import sides
    from engine.names import People

    gig = _gig(four)
    job, biz = four.ids["job"], four.ids["biza"]
    domain = "gig-press.example.com"
    view = four.store.read()
    # One organization on the business's membership alone; the job's is another, so the domain doesn't name a side.
    assert sides.domain_side(view, People(four.store, four.cfg), four.cfg, domain) is None
    with four.store.transaction() as tx:
        data = dict(tx.get("person", gig["person"]).data)
        members = [dict(m) for m in data["memberships"]]
        members[0]["org"] = gig["biz_org"]  # the job's membership names the business's organization too
        tx.update(
            "person",
            gig["person"],
            {"memberships": members, "sides": [job]},
            _PM,
            read_version=tx.get("person", gig["person"]).version,
        )
    view = four.store.read()
    assert sides.domain_side(view, People(four.store, four.cfg), four.cfg, domain) == job
    assert gig["biz_org"] and biz


def test_a_packet_on_one_side_lists_that_sides_membership_and_no_other(four):
    from engine import packet as packets
    from engine import provenance

    gig = _gig(four)
    for side, shown, hidden in (
        ("job", "peer consultant", "beta"),
        ("biza", "beta reader, beta tester", "peer consultant"),
    ):
        scope = provenance.scope_for(four.store, four.cfg, frozenset({four.ids[side]}))
        with provenance.bound_to(scope):
            line = next(
                x for x in packets._people(four.store, four.cfg).splitlines() if x.startswith(f"- {gig['person']}")
            )
        assert shown in line and hidden not in line
        assert ("Delivery crew" in line) is (side == "job") and ("Reader circle" in line) is (side == "biza")
        assert ("Day Job Org" in line) is (side == "job") and ("Gig Press" in line) is (side == "biza")
    with provenance.bound_to(None):
        line = next(x for x in packets._people(four.store, four.cfg).splitlines() if x.startswith(f"- {gig['person']}"))
    assert "peer consultant" not in line and "beta" not in line, "a packet on no side reads no side's membership"


def test_routing_for_a_team_reaches_only_an_input_on_the_side_the_team_is_on(four):
    from datetime import date

    from engine.config.schema import KnowledgeSettings
    from engine.knowledge_section import per_input_section

    gig = _gig(four)
    entry = shared.make(
        four.store,
        "routing_entry",
        topic="zzz-unmatched",
        team=gig["biz_team"],
        text="Ask the reader circle",
        origin="person",
        learned_at="2026-10-19T09:00:00+00:00",
        kept_at="2026-10-19T09:00:00+00:00",
        kept_by=four.me,
        status="active",
    )

    def routed(side: str) -> bool:
        found = per_input_section(
            four.store.read(),
            "extract",
            [four.ids[side]],
            [gig["person"]],
            "nothing here",
            date(2026, 10, 19),
            KnowledgeSettings(),
        )
        return entry in found.ids

    assert routed("biza") and not routed("job")


def test_the_teams_page_lists_a_person_under_each_team_they_are_on_through_a_membership(four):
    from api.routes import _teams_of

    gig = _gig(four)
    data = dict(four.store.read().get("person", gig["person"]).data)
    assert _teams_of(four.store.read(), four.cfg, data) == {gig["job_team"], gig["biz_team"]}


def test_no_module_reads_a_persons_memberships_around_the_door():
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    allowed = {
        "engine/person_facts.py",
        "engine/person_memberships.py",
        "engine/records.py",
        "engine/people_forget.py",
        "engine/sync.py",
        "engine/applier.py",
        "engine/ops.py",
    }
    # person_facts' own functions are the door; anything else reaching the list is not.
    pattern = re.compile(r"""\[["']memberships["']\]|\.get\(\s*["']memberships["']|(?<!person_facts)\.memberships\b""")
    found = []
    for folder in ("engine", "api"):
        for path in sorted((root / folder).rglob("*.py")):
            rel = path.relative_to(root).as_posix()
            if rel in allowed or rel.startswith("engine/storage/"):
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if pattern.search(line):
                    found.append(f"{rel}:{number}: {line.strip()}")
    assert not found, "read a person's memberships through person_facts.on_side:\n" + "\n".join(found)


# The People section's routes (the screen is tested in the browser).


def test_a_sides_people_show_only_that_sides_roles_and_adding_editing_and_removing_each_undo(four):
    from fastapi.testclient import TestClient

    from api.app import create_app
    from engine.applier import undo

    job, biz = four.ids["job"], four.ids["biza"]
    person = _person(four)
    _set(four, person, sides=[job], memberships=[{"side": job, "roles": [{"name": "peer consultant"}]}])
    four.store.close()
    client = TestClient(create_app(four.ws, four.cfg, "tok", start_worker=False))
    client.headers["Authorization"] = "Bearer tok"
    api = four.cfg.server.base_path.rstrip("/") + "/api"

    def people(side):
        answer = client.get(f"{api}/sides/{side}/people")
        assert answer.status_code == 200, answer.text
        return answer.json()

    assert any(p["id"] == person for p in people(biz)["addable"])
    added = client.post(
        f"{api}/sides/{biz}/people", json={"person": person, "fields": {"roles": [{"name": "beta reader"}]}}
    )
    assert added.status_code == 200, added.text
    edited = client.post(
        f"{api}/sides/{biz}/people/{person}", json={"roles": [{"name": "beta reader"}, {"name": "beta tester"}]}
    )
    assert edited.status_code == 200, edited.text
    on_biz = next(p for p in people(biz)["people"] if p["id"] == person)
    on_job = next(p for p in people(job)["people"] if p["id"] == person)
    assert [r["name"] for r in on_biz["roles"]] == ["beta reader", "beta tester"]
    assert [r["name"] for r in on_job["roles"]] == ["peer consultant"]
    assert "peer consultant" not in str(people(biz)) and "beta" not in str(people(job)), "no side shows another's"
    assert client.post(f"{api}/sides/NOPE/people", json={"person": person}).status_code == 404
    removed = client.post(f"{api}/sides/{biz}/people/{person}/remove")
    assert removed.status_code == 200, removed.text
    assert not any(p["id"] == person for p in people(biz)["people"])
    from engine.storage import Store

    store = Store(four.ws.db_path, cfg=four.cfg)
    try:
        for cs in (removed, edited, added):
            assert undo(store, cs.json()["changeset"]).restored
        data = dict(store.read().get("person", person).data)
        assert data["sides"] == [job] and person_facts.membership_of(data, biz) is None
    finally:
        store.close()


def test_two_changes_to_what_someone_is_on_a_side_are_both_kept_unless_they_change_the_same_part(four):
    from fastapi.testclient import TestClient

    from api.app import create_app
    from engine import sides

    job, biz = four.ids["job"], four.ids["biza"]
    personal = sides.personal_project(four.store.read(), four.cfg)
    person = _person(four)
    on = [{"side": job, "roles": [{"name": "editor"}]}, {"side": biz}, {"side": personal}]
    _set(four, person, sides=[job, biz, personal], memberships=on)
    four.store.close()
    client = TestClient(create_app(four.ws, four.cfg, "tok", start_worker=False))
    client.headers["Authorization"] = "Bearer tok"
    api = four.cfg.server.base_path.rstrip("/") + "/api"

    def row(side: str) -> dict[str, Any]:
        return next(p for p in client.get(f"{api}/sides/{side}/people").json()["people"] if p["id"] == person)

    def change(side: str, **fields: Any) -> Any:
        return client.post(f"{api}/sides/{side}/people/{person}", json={**fields, "read_version": read})

    read = row(job)["version"]
    assert change(job, roles=[{"name": "lead editor"}]).status_code == 200
    # Another part of the same side, and the same part of another side, were not touched: both are kept.
    assert change(job, why_they_matter="Knows the printer").status_code == 200
    assert change(biz, roles=[{"name": "beta reader"}]).status_code == 200
    late = change(job, roles=[{"name": "proofreader"}], stance="manage")
    assert late.status_code == 409 and late.headers["X-Cockpit-Needs"] == "look-again"
    now = row(job)
    assert [r["name"] for r in now["roles"]] == ["lead editor"] and now["why_they_matter"] == "Knows the printer"
    assert now["stance"] is None, "a refused change is refused whole"
    assert [r["name"] for r in row(biz)["roles"]] == ["beta reader"]
    # How they relate is kept on the person: refused with the rest of its change too.
    assert change(personal, relation="my cousin").status_code == 200
    both = change(personal, relation="my friend", why_they_matter="Kind")
    assert both.status_code == 409 and both.headers["X-Cockpit-Needs"] == "look-again"
    assert (row(personal)["relation"], row(personal)["why_they_matter"]) == ("my cousin", None)


def _client(f: Any) -> tuple[Any, str]:
    from fastapi.testclient import TestClient

    from api.app import create_app

    f.store.close()
    client = TestClient(create_app(f.ws, f.cfg, "tok", start_worker=False))
    client.headers["Authorization"] = "Bearer tok"
    return client, f.cfg.server.base_path.rstrip("/") + "/api"


def test_a_persons_details_are_refused_only_when_the_same_detail_changed_since_they_were_read(four):
    from engine import sides

    personal = sides.personal_project(four.store.read(), four.cfg)
    person = _person(four)
    reach = {"email": ["ana@example.com"], "phone": ["555 0100"]}
    _set(four, person, sides=[four.ids["job"], personal], memberships=[], how_to_reach=reach, relation=None)
    client, api = _client(four)

    def row() -> dict[str, Any]:
        return next(p for p in client.get(f"{api}/people").json() if p["id"] == person)

    def dates() -> list[str]:
        found = client.get(f"{api}/sides/{personal}/people").json()["people"]
        return [d["name"] for d in next(p for p in found if p["id"] == person)["dates"]]

    def change(**fields: Any) -> Any:
        return client.post(f"{api}/people/{person}", json=fields)

    opened = row()["version"]
    birthday = {"name": "Birthday", "month": 3, "day": 14}
    # Somebody else changes their relation, their phone and their dates while the form is open.
    others = change(relation="my cousin", how_to_reach={**reach, "phone": ["555 0199"]}, dates=[birthday])
    assert others.status_code == 200 and others.json()["changeset"]
    # Another detail, and another kind of contact detail, were not touched: both changes are kept.
    kept = change(
        full_name="Ana Renamed", how_to_reach={**reach, "email": ["renamed@example.com"]}, read_version=opened
    )
    assert kept.status_code == 200
    now = row()
    assert (now["name"], now["relation"]) == ("Ana Renamed", "my cousin")
    assert now["how_to_reach"] == {"email": ["renamed@example.com"], "phone": ["555 0199"]}
    # The same detail changed since is refused, and nothing else of that save is kept.
    for late in (
        {"relation": "my friend", "first_name": "Annie"},
        {"how_to_reach": {**reach, "phone": ["555 0111"]}, "first_name": "Annie"},
        {"dates": [], "first_name": "Annie"},
    ):
        refused = change(**late, read_version=opened)
        assert refused.status_code == 409 and refused.headers["X-Cockpit-Needs"] == "look-again", late
    assert row() == now and dates() == ["Birthday"]
    # Told, the person saves again on what is there now, details and dates in one change with one Undo.
    done = change(relation="my friend", dates=[], read_version=now["version"])
    assert done.status_code == 200 and row()["relation"] == "my friend" and dates() == []
    assert client.post(f"{api}/changesets/{done.json()['changeset']}/undo", json={}).status_code == 200
    assert row()["relation"] == "my cousin" and dates() == ["Birthday"]


def test_a_role_kept_on_someones_one_side_shows_on_their_form_and_is_refused_only_when_it_changed(four):
    job, person = four.ids["job"], _person(four)
    _set(four, person, sides=[job], memberships=[{"side": job, "roles": [{"name": "editor"}]}])
    client, api = _client(four)

    def row() -> dict[str, Any]:
        return next(p for p in client.get(f"{api}/people").json() if p["id"] == person)

    opened = row()
    assert opened["role"] == "editor", "a form that shows nothing would write over a role nobody saw"
    side = f"{api}/sides/{job}/people/{person}"
    assert client.post(side, json={"why_they_matter": "Knows the printer"}).status_code == 200
    lead = client.post(f"{api}/people/{person}", json={"role": "lead editor", "read_version": opened["version"]})
    assert lead.status_code == 200 and row()["role"] == "lead editor"
    late = client.post(f"{api}/people/{person}", json={"role": "proofreader", "read_version": opened["version"]})
    assert late.status_code == 409 and row()["role"] == "lead editor"
    found = client.get(f"{api}/sides/{job}/people").json()["people"]
    assert next(p for p in found if p["id"] == person)["why_they_matter"] == "Knows the printer"


# The Monday message's recipients (6.35): only a job side's membership chooses them.


def test_a_stance_on_another_side_never_chooses_who_the_weeks_message_goes_to(four):
    from engine import week_plan

    job, biz = four.ids["job"], four.ids["biza"]
    person = _person(four)
    _set(four, person, sides=[biz], memberships=[{"side": biz, "stance": "report_to"}])
    assert week_plan.report_to(four.store.read(), four.cfg) == [], "a business stance doesn't address the job's message"
    _set(four, person, sides=[biz], memberships=[], stance="report_to")
    assert week_plan.report_to(four.store.read(), four.cfg) == [], "nor does a value on someone not on the job"
    _set(four, person, sides=[job, biz], memberships=[{"side": job, "stance": "report_to"}, {"side": biz}], stance=None)
    assert week_plan.report_to(four.store.read(), four.cfg) == [person]


def test_saying_nobody_gets_the_weeks_message_stays_said_when_a_stance_changes_on_the_job(four):
    from datetime import UTC, datetime

    from engine import week_plan
    from engine.names import People

    job, biz = four.ids["job"], four.ids["biza"]
    person = _person(four)
    now = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)
    me = People(four.store, four.cfg).pm
    _set(four, person, sides=[job, biz], memberships=[{"side": job}, {"side": biz}])
    week_plan.set_reports_to_nobody(four.store, four.cfg, now, True)
    assert week_plan.message_of(four.store.read(), four.cfg, four.store, now) is None, "nobody, so no message"
    _set(four, person, memberships=[{"side": job, "stance": "watch"}, {"side": biz, "stance": "report_to"}])
    view = four.store.read()
    assert week_plan.said_nobody(view, me), "the saved choice stays"
    assert week_plan.message_of(view, four.cfg, four.store, now) is None, "no message, and no question asked again"


def test_a_persons_own_page_lists_each_side_they_are_on_with_that_sides_roles(four):
    from fastapi.testclient import TestClient

    from api.app import create_app

    job, biz = four.ids["job"], four.ids["biza"]
    person = _person(four)
    _set(
        four,
        person,
        sides=[job, biz],
        memberships=[
            {"side": job, "roles": [{"name": "peer consultant"}]},
            {"side": biz, "roles": [{"name": "beta reader"}, {"name": "beta tester"}]},
        ],
    )
    four.store.close()
    client = TestClient(create_app(four.ws, four.cfg, "tok", start_worker=False))
    client.headers["Authorization"] = "Bearer tok"
    api = four.cfg.server.base_path.rstrip("/") + "/api"
    got = client.get(f"{api}/people/{person}/memberships")
    assert got.status_code == 200, got.text
    by_side = {x["side"]: [r["name"] for r in x["person"]["roles"]] for x in got.json()["sides"]}
    assert by_side == {job: ["peer consultant"], biz: ["beta reader", "beta tester"]}


# Named dates on a friend's or family member's profile (S-1007): held on the personal side's membership only.


def _birthday(month: int = 3, day: int = 14) -> dict[str, Any]:
    return {"name": "Birthday", "month": month, "day": day}


def test_a_named_date_is_added_edited_and_removed_on_the_personal_side_each_with_undo(four):
    from engine.applier import apply_as_person, undo

    personal, job = four.ids["personal"], four.ids["job"]
    person = _person(four)
    _set(four, person, sides=[personal, job], memberships=[{"side": personal}, {"side": job}])

    def dates() -> list[dict[str, Any]]:
        seen = person_facts.on_side(dict(four.store.read().get("person", person).data), personal)["dates"]
        return [{k: v for k, v in d.items() if v is not None} for d in seen]

    def put(value: list[dict[str, Any]], label: str) -> str:
        op = {"op": "person.membership", "id": person, "side": personal, "fields": {"dates": value}}
        return apply_as_person(four.store, four.cfg, [op], label)

    added = put([_birthday()], "Added a date")
    assert dates() == [_birthday()]
    edited = put([_birthday(3, 15), {"name": "Anniversary", "month": 6, "day": 2, "year": 2019}], "Changed a date")
    assert [d["name"] for d in dates()] == ["Birthday", "Anniversary"] and dates()[0]["day"] == 15
    removed = put([], "Removed a date")
    assert dates() == []
    assert undo(four.store, removed).restored and len(dates()) == 2
    assert undo(four.store, edited).restored and dates() == [_birthday()]
    assert undo(four.store, added).restored and dates() == []


def test_a_named_date_is_refused_on_a_work_side_and_a_day_that_does_not_exist_is_refused(four):
    from engine.applier import apply_as_person
    from engine.storage import StoreError

    personal, job, biz = four.ids["personal"], four.ids["job"], four.ids["biza"]
    person = _person(four)
    _set(four, person, sides=[personal, job], memberships=[{"side": personal}, {"side": job}])
    for op in (
        {"op": "person.membership", "id": person, "side": job, "fields": {"dates": [_birthday()]}},
        {"op": "person.join", "id": person, "side": biz, "fields": {"dates": [_birthday()]}},
        {"op": "person.membership", "id": person, "side": personal, "fields": {"dates": [_birthday(4, 31)]}},
    ):
        with pytest.raises(StoreError):
            apply_as_person(four.store, four.cfg, [op], "Refused")
    data = dict(four.store.read().get("person", person).data)
    assert all(not m.get("dates") for m in person_facts.memberships(data))
    assert biz not in data["sides"]


def test_a_personal_date_never_reaches_a_work_side_its_people_list_or_a_draft(four):
    from engine import people_memory

    personal, job = four.ids["personal"], four.ids["job"]
    person = _person(four)
    _set(four, person, sides=[personal, job], memberships=[{"side": personal, "dates": [_birthday()]}, {"side": job}])
    data = dict(four.store.read().get("person", person).data)
    assert person_facts.on_side(data, job)["dates"] == []
    assert person_facts.on_side(data, None)["dates"] == []
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    page = people_memory.memory(four.store, four.cfg, person, now)
    assert page is not None and [d.text for d in page.dates if d.fact.startswith("date:")] == ["Birthday"]
    draft = people_memory.memory(four.store, four.cfg, person, now, hide=lambda _d: False)
    assert draft is not None and not [d for d in draft.dates if d.fact.startswith("date:")], "a draft never reads them"


def test_the_personal_sides_people_list_shows_each_date_with_the_next_day_it_falls_on_and_a_work_side_none(four):
    from fastapi.testclient import TestClient

    from api.app import create_app

    personal, job = four.ids["personal"], four.ids["job"]
    person = _person(four)
    _set(four, person, sides=[personal, job], memberships=[{"side": personal, "dates": [_birthday()]}, {"side": job}])
    four.store.close()
    client = TestClient(create_app(four.ws, four.cfg, "tok", start_worker=False))
    client.headers["Authorization"] = "Bearer tok"
    api = four.cfg.server.base_path.rstrip("/") + "/api"

    def row(side: str) -> dict[str, Any]:
        answer = client.get(f"{api}/sides/{side}/people")
        assert answer.status_code == 200, answer.text
        return next(p for p in answer.json()["people"] if p["id"] == person)

    listed = client.get(f"{api}/sides/{personal}/people").json()
    assert listed["personal"] is True and client.get(f"{api}/sides/{job}/people").json()["personal"] is False
    (shown,) = row(personal)["dates"]
    assert shown["name"] == "Birthday" and shown["next_on"] and shown["next_on"][5:] == "03-14"
    assert row(job)["dates"] == []
    refused = client.post(f"{api}/sides/{job}/people/{person}", json={"dates": [_birthday()]})
    assert refused.status_code in (400, 409, 422), refused.text


def test_a_29_february_falls_on_the_last_day_of_february_in_a_year_without_one():
    from datetime import date

    from engine.people_memory import next_on

    assert next_on(2, 29, date(2027, 1, 10)) == date(2027, 2, 28)
    assert next_on(2, 29, date(2027, 3, 1)) == date(2028, 2, 29)
    assert next_on(3, 14, date(2027, 3, 15)) == date(2028, 3, 14)


def test_a_persons_own_page_lists_the_personal_side_with_its_dates_and_a_work_side_shows_none(four):
    from fastapi.testclient import TestClient

    from api.app import create_app

    personal, job = four.ids["personal"], four.ids["job"]
    person = _person(four)
    _set(four, person, sides=[personal, job], memberships=[{"side": personal, "dates": [_birthday()]}, {"side": job}])
    four.store.close()
    client = TestClient(create_app(four.ws, four.cfg, "tok", start_worker=False))
    client.headers["Authorization"] = "Bearer tok"
    api = four.cfg.server.base_path.rstrip("/") + "/api"
    got = client.get(f"{api}/people/{person}/memberships")
    assert got.status_code == 200, got.text
    sides = got.json()["sides"]
    assert [x["side"] for x in sides] == [personal, job], "Personal first, then the work side"
    by_side = {x["side"]: x["person"]["dates"] for x in sides}
    assert [d["name"] for d in by_side[personal]] == ["Birthday"]
    assert by_side[job] == [], "a personal date never shows in a work view"


def test_how_someone_relates_is_saved_from_the_personal_side_with_a_date_in_one_change_and_never_from_a_work_side(four):
    """S-1272: the personal side's form writes the person's relation and their dates as one change with one Undo; a work
    side's list never carries the relation and refuses to set it."""
    from fastapi.testclient import TestClient

    from api.app import create_app

    personal, job = four.ids["personal"], four.ids["job"]
    person = _person(four)
    _set(four, person, sides=[personal, job], memberships=[{"side": personal}, {"side": job}])
    four.store.close()
    client = TestClient(create_app(four.ws, four.cfg, "tok", start_worker=False))
    client.headers["Authorization"] = "Bearer tok"
    api = four.cfg.server.base_path.rstrip("/") + "/api"

    def row(side: str) -> dict[str, Any]:
        return next(p for p in client.get(f"{api}/sides/{side}/people").json()["people"] if p["id"] == person)

    assert row(personal)["relation"] is None
    saved = client.post(
        f"{api}/sides/{personal}/people/{person}", json={"relation": "my  daughter", "dates": [_birthday()]}
    )
    assert saved.status_code == 200, saved.text
    assert row(personal)["relation"] == "my daughter" and [d["name"] for d in row(personal)["dates"]] == ["Birthday"]
    assert row(job)["relation"] is None and row(job)["dates"] == []
    refused = client.post(f"{api}/sides/{job}/people/{person}", json={"relation": "my daughter"})
    assert refused.status_code == 409, refused.text
    undone = client.post(f"{api}/changesets/{saved.json()['changeset']}/undo", json={})
    assert undone.status_code == 200, undone.text
    assert row(personal)["relation"] is None and row(personal)["dates"] == []
    cleared = client.post(f"{api}/sides/{personal}/people/{person}", json={"relation": "my friend"})
    assert cleared.status_code == 200
    again = client.post(f"{api}/sides/{personal}/people/{person}", json={"relation": None})
    assert again.status_code == 200 and row(personal)["relation"] is None


# A role and an organization typed in a person's form while the sides are ticked (S-2151).


@pytest.fixture
def form(four):
    """The four-sided workspace behind the screens: `client` and `api` say what a form sends, `store` is the app's."""
    four.client, four.api = _client(four)
    four.store = four.client.app.state.store
    yield four
    four.store.close()


def _on_each(f: Any, person: str) -> dict[str, tuple[Any, Any]]:
    """The role and the organization a person has on each side they are on, by the side's name in the fixture."""
    data = dict(f.store.read().get("person", person).data)
    named = {side: name for name, side in f.ids.items()}
    assert data.get("role") is None and data.get("org") is None and not person_facts.undecided(data)
    return {named[s]: tuple(person_facts.on_side(data, s)[k] for k in ("role", "org")) for s in data["sides"]}


def _save(f: Any, person: str, **fields: Any) -> Any:
    return f.client.post(f"{f.api}/people/{person}", json=fields)


@pytest.mark.parametrize("kept", ["memberships", "flat values"])
def test_a_role_typed_while_a_work_side_is_ticked_goes_on_that_side_and_never_on_personal(form, kept):
    ids, person = form.ids, _person(form)
    org = shared.make(form.store, "organization", name="Gig Press")
    members = [{"side": ids["personal"]}] if kept == "memberships" else []
    _set(form, person, sides=[ids["personal"]], memberships=members)
    done = _save(form, person, sides=[ids["personal"], ids["biza"]], role="beta reader", org=org)
    assert done.status_code == 200, done.text
    assert _on_each(form, person) == {"personal": (None, None), "biza": ("beta reader", org)}
    assert form.client.post(f"{form.api}/changesets/{done.json()['changeset']}/undo", json={}).status_code == 200
    assert form.store.read().get("person", person).data["sides"] == [ids["personal"]]


@pytest.mark.parametrize("kept", ["memberships", "flat values"])
def test_a_role_typed_while_the_side_is_changed_goes_on_the_new_side(form, kept):
    ids, person = form.ids, _person(form)
    members = [{"side": ids["personal"]}] if kept == "memberships" else []
    _set(form, person, sides=[ids["personal"]], memberships=members)
    done = _save(form, person, sides=[ids["job"]], role="buyer")
    assert done.status_code == 200, done.text  # it was refused with "they aren't on that side"
    (row,) = [p for p in form.client.get(f"{form.api}/sides/{ids['job']}/people").json()["people"] if p["id"] == person]
    assert [r["name"] for r in row["roles"]] == ["buyer"]


def test_a_role_goes_on_the_one_work_side_someone_is_kept_on(form):
    ids, person = form.ids, _person(form)
    both = [{"side": ids["personal"]}, {"side": ids["job"], "stance": "manage"}]
    _set(form, person, sides=[ids["personal"], ids["job"]], memberships=both)
    assert _save(form, person, role="buyer").status_code == 200
    assert _on_each(form, person) == {"personal": (None, None), "job": ("buyer", None)}
    assert stance_of(form.store.read(), form.cfg.steward, person, ids["job"]) == "manage"


@pytest.mark.parametrize("kept", ["memberships", "flat values"])
def test_with_two_work_sides_a_role_goes_on_the_one_the_form_named_and_the_other_keeps_its_own(form, kept):
    ids, person = form.ids, _person(form)
    if kept == "memberships":
        _set(form, person, sides=[ids["job"]], memberships=[{"side": ids["job"], "roles": [{"name": "buyer"}]}])
    else:
        _set(form, person, sides=[ids["job"]], role="buyer", memberships=[])
    two = [ids["job"], ids["biza"]]
    if kept == "memberships":
        unsaid = _save(form, person, sides=two, role="beta reader")
        assert unsaid.status_code == 409 and "which side" in unsaid.json()["detail"]
        assert form.store.read().get("person", person).data["sides"] == [ids["job"]], "nothing of it was saved"
    done = _save(form, person, sides=two, role="beta reader", part_side=ids["biza"])
    assert done.status_code == 200, done.text
    assert _on_each(form, person) == {"job": ("buyer", None), "biza": ("beta reader", None)}


def test_a_side_someone_is_not_on_is_never_given_their_role(form):
    ids, person = form.ids, _person(form)
    _set(form, person, sides=[ids["job"]], memberships=[{"side": ids["job"]}])
    before = form.store.read().get("person", person).data
    refused = _save(form, person, role="beta reader", part_side=ids["biza"])
    assert refused.status_code == 409 and form.store.read().get("person", person).data == before


def test_someone_added_with_an_organization_and_two_sides_has_it_on_the_work_side(form):
    """The form opened from an organization's page starts with that organization."""
    ids = form.ids
    org = shared.make(form.store, "organization", name="Gig Press")
    new = {"full_name": "Fay Person", "org": org, "sides": [ids["personal"], ids["biza"]]}
    made = form.client.post(f"{form.api}/people", json=new)
    assert made.status_code == 200, made.text
    assert _on_each(form, made.json()["id"]) == {"personal": (None, None), "biza": (None, org)}
    two = {**new, "full_name": "Gil Person", "sides": [ids["job"], ids["biza"]], "part_side": ids["job"]}
    made = form.client.post(f"{form.api}/people", json=two)
    assert _on_each(form, made.json()["id"]) == {"job": (None, org), "biza": (None, None)}


def test_what_was_typed_for_someone_on_file_puts_their_role_on_the_side_it_adds(form):
    ids, person = form.ids, _person(form)
    _set(form, person, sides=[ids["personal"]], memberships=[{"side": ids["personal"]}])
    name = form.store.read().get("person", person).data["full_name"]
    typed = {"full_name": name, "role": "beta reader", "sides": [ids["biza"]]}
    assert form.client.post(f"{form.api}/people/{person}/add-details", json=typed).status_code == 200
    assert _on_each(form, person) == {"personal": (None, None), "biza": ("beta reader", None)}
