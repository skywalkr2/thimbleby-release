"""One name rule everywhere (S-0924): a project's name is taken only within its side, people are never refused by name,
and an organization's name never settles identity on its own. Every entry point (the project form, setup, the person's
own edit, rename and move, the assistant's steps) answers by the same rule; ids stay as they were."""

from __future__ import annotations

import pytest

from engine import organizations, person_facts, sides
from engine.applier import Context, Inputs, apply_as_person, apply_changeset, check, release
from engine.names import People
from engine.ops import CHANGESET
from engine.set_aside import shipped_public_domains
from engine.storage import Store, WriteContext
from tests import trust_fixture as shared
from tests.test_context_integrity_5a import ORG_NAME, an_org, reached_at, request_of
from tests.test_walkthrough import FIRST_BUSINESS, JOB_NAME, _add_side, _fresh
from tests.trust_fixture import make

base, env, four = shared.base, shared.env, shared.four

_PM = WriteContext(actor="pm", trust="trusted", op="test.names")
NAME = "Quarterly review"


def _two_sides(tmp_path):
    ws, c = _fresh(tmp_path)
    return ws, c, _add_side(c, JOB_NAME, "job"), _add_side(c, FIRST_BUSINESS, "business")


def _add(c, name, parent):
    return c.post("/api/projects", json={"name": name, "parent": parent})


# ---- projects: the route --------------------------------------------------------------------------------------------


def test_the_same_project_name_under_two_sides_is_saved_both_times(tmp_path):
    _, c, job, first = _two_sides(tmp_path)
    one, two = _add(c, NAME, job), _add(c, NAME, first)
    assert one.status_code == 200, one.text
    assert two.status_code == 200, two.text
    assert one.json()["id"] != two.json()["id"]


def test_the_same_project_name_inside_one_side_is_refused_and_nothing_is_made(tmp_path):
    _, c, job, _ = _two_sides(tmp_path)
    assert _add(c, NAME, job).status_code == 200
    before = len(c.app.state.store.read().list("project"))
    again = _add(c, f"  {NAME.upper()} ", job)
    assert again.status_code == 409
    assert NAME.upper() in again.json()["detail"]
    assert len(c.app.state.store.read().list("project")) == before


def test_a_rename_into_a_name_the_side_holds_is_refused_and_into_another_sides_name_is_not(tmp_path):
    _, c, job, first = _two_sides(tmp_path)
    mine = _add(c, "Draft", job).json()["id"]
    _add(c, NAME, job)
    _add(c, "Elsewhere", first)
    assert c.post(f"/api/projects/{mine}", json={"name": NAME}).status_code == 409
    assert c.post(f"/api/projects/{mine}", json={"name": "Elsewhere"}).status_code == 200
    assert c.app.state.store.read().get("project", mine).data["name"] == "Elsewhere"


def test_a_move_into_a_side_that_holds_the_name_is_refused(tmp_path):
    _, c, job, first = _two_sides(tmp_path)
    _add(c, NAME, job)
    other = _add(c, NAME, first).json()["id"]
    refused = c.post(f"/api/projects/{other}", json={"parent": job})
    assert refused.status_code == 409
    assert c.app.state.store.read().get("project", other).data["parent"] == first
    free = _add(c, "Only here", first).json()["id"]
    assert c.post(f"/api/projects/{free}", json={"parent": job}).status_code == 200


def test_a_legacy_pair_of_one_name_in_one_side_stays_editable_with_its_id(tmp_path):
    ws, c, job, _ = _two_sides(tmp_path)
    store, cfg = c.app.state.store, ws.config(env={})
    # Made before the rule held (written straight to the store): two of one name in one side.
    with store.transaction() as tx:
        a = tx.create("project", {"name": NAME, "parent": job}, _PM).id
        b = tx.create("project", {"name": NAME, "parent": job}, _PM).id
    edit = c.post(f"/api/projects/{a}", json={"name": NAME, "summary": "Still the same project"})
    assert edit.status_code == 200, edit.text
    assert store.read().get("project", a).data["summary"] == "Still the same project"
    assert {p.id for p in store.read().list("project") if p.data["name"] == NAME} == {a, b}
    assert cfg is not None


def test_a_legacy_pair_across_two_sides_made_by_the_applier_stays_editable_with_its_id(tmp_path):
    ws, c, job, first = _two_sides(tmp_path)
    store, cfg = c.app.state.store, ws.config(env={})
    for side in (job, first):
        apply_as_person(store, cfg, [{"op": "project.add", "name": NAME, "parent": side}], "Added")
    pair = [p.id for p in store.read().list("project") if p.data["name"] == NAME]
    assert len(pair) == 2
    edit = c.post(f"/api/projects/{pair[0]}", json={"name": NAME, "summary": "Edited"})
    assert edit.status_code == 200, edit.text
    assert {p.id for p in store.read().list("project") if p.data["name"] == NAME} == set(pair)


# ---- projects: the applier ------------------------------------------------------------------------------------------


def _launch(f, side: str, name: str = "Launch") -> str:
    apply_as_person(f.store, f.cfg, [{"op": "project.add", "name": name, "parent": f.ids[side]}], "Added")
    return next(
        p.id for p in f.store.read().list("project") if p.data["name"] == name and p.data["parent"] == f.ids[side]
    )


def test_the_assistants_project_add_applies_under_two_sides_and_a_repeat_in_one_is_refused(four):
    one, two = _launch(four, "job"), _launch(four, "biza")
    assert one != two
    with pytest.raises(Exception, match="already a project called"):
        _launch(four, "job")


def test_a_rename_or_a_move_by_record_edit_or_record_set_into_a_taken_name_is_refused(four):
    job, biza = _launch(four, "job"), _launch(four, "biza")
    spare = _launch(four, "job", "Spare")
    store, cfg = four.store, four.cfg

    def edit(project, **fields):
        read = store.read().get("project", project).version
        op = {"op": "record.edit", "record": {"kind": "project", "id": project}, "fields": fields, "read_version": read}
        return apply_as_person(store, cfg, [op], "Changed")

    def put(project, field, value):
        return apply_as_person(
            store,
            cfg,
            [{"op": "record.set", "kind": "project", "id": project, "field": field, "value": value}],
            "Changed",
        )

    with pytest.raises(Exception, match="already a project called"):
        edit(spare, name="launch")
    with pytest.raises(Exception, match="can't be changed this way"):
        put(spare, "name", "Launch")  # a name changes only through record.edit, which holds the rule above
    with pytest.raises(Exception, match="already a project called"):
        edit(biza, parent=four.ids["job"])
    with pytest.raises(Exception, match="already a project called"):
        put(biza, "parent", four.ids["job"])
    assert store.read().get("project", biza).data["parent"] == four.ids["biza"]
    edit(job, summary="Unrelated")  # the name and the place are untouched
    put(job, "parent", four.ids["job"])  # the place it already has
    assert store.read().get("project", job).data["summary"] == "Unrelated"


def test_an_unrelated_edit_of_a_legacy_pair_in_one_side_applies_and_keeps_the_id(four):
    store = four.store
    with store.transaction() as tx:
        a = tx.create("project", {"name": "Twin", "parent": four.ids["job"]}, _PM).id
        tx.create("project", {"name": "Twin", "parent": four.ids["job"]}, _PM)
    op = {
        "op": "record.edit",
        "record": {"kind": "project", "id": a},
        "fields": {"name": "Twin", "summary": "Edited"},
        "read_version": store.read().get("project", a).version,
    }
    apply_as_person(store, four.cfg, [op], "Changed")
    assert store.read().get("project", a).data["summary"] == "Edited"


# ---- people: a name on file is asked about ---------------------------------------------------------------------------


def test_two_people_of_one_name_on_one_side_are_both_added(tmp_path):
    """The second is told whose name it is, and is added once the person says it is someone else."""
    _, c, job, _ = _two_sides(tmp_path)
    first = c.post("/api/people", json={"full_name": "Pat Example", "side": "personal"})
    asked = c.post("/api/people", json={"full_name": "pat example", "side": "personal"})
    assert asked.status_code == 409 and "Pat Example is saved already" in asked.json()["detail"]
    second = c.post("/api/people", json={"full_name": "pat example", "side": "personal", "distinct": True})
    assert first.status_code == 200 and second.status_code == 200, second.text
    assert first.json()["id"] != second.json()["id"]
    renamed = c.post(f"/api/people/{second.json()['id']}", json={"full_name": "Pat Example"})
    assert renamed.status_code == 200


def test_an_address_someone_already_holds_is_still_refused_with_their_name(tmp_path):
    _, c, *_ = _two_sides(tmp_path)
    c.post("/api/people", json={"full_name": "June Alder", "how_to_reach": {"email": "june@example.com"}})
    clash = c.post("/api/people", json={"full_name": "Kit Alder", "how_to_reach": {"email": "JUNE@example.com"}})
    assert clash.status_code == 409 and "June Alder" in clash.json()["detail"]


# ---- organizations: the person's own path ---------------------------------------------------------------------------


def test_two_organizations_of_one_name_on_two_sides_are_both_made(four):
    store, cfg = four.store, four.cfg
    with store.transaction() as tx:
        job = organizations.resolve(tx, ORG_NAME, _PM, side=four.ids["job"], cfg=cfg, same=False)
    with store.transaction() as tx:
        biza = organizations.resolve(tx, ORG_NAME, _PM, side=four.ids["biza"], cfg=cfg, same=False)
    assert job != biza


def test_the_form_asks_first_and_a_different_one_answer_makes_a_second_organization_with_both_ids_kept(tmp_path):
    _, c, job, _ = _two_sides(tmp_path)
    store = c.app.state.store
    one = c.post("/api/organizations", json={"name": ORG_NAME, "side": job})
    assert one.status_code == 200, one.text
    asked = c.post("/api/organizations", json={"name": f"{ORG_NAME.lower()} ", "side": job})
    assert asked.status_code == 409
    assert asked.headers["X-Cockpit-Needs"] == "same-name"
    assert ORG_NAME.lower() in asked.json()["detail"].lower()
    assert len([o for o in store.read().list("organization") if o.data["name"].lower() == ORG_NAME.lower()]) == 1
    two = c.post("/api/organizations", json={"name": ORG_NAME, "side": job, "distinct": True})
    assert two.status_code == 200, two.text
    named = [o.id for o in store.read().list("organization") if o.data["name"].lower() == ORG_NAME.lower()]
    assert sorted(named) == sorted([one.json()["id"], two.json()["id"]])


def test_the_same_organization_name_on_another_side_needs_no_question(tmp_path):
    _, c, job, first = _two_sides(tmp_path)
    assert c.post("/api/organizations", json={"name": ORG_NAME, "side": job}).status_code == 200
    assert c.post("/api/organizations", json={"name": ORG_NAME, "side": first}).status_code == 200


def test_a_rename_into_a_name_the_side_holds_asks_and_an_unchanged_name_always_passes(tmp_path):
    _, c, job, _ = _two_sides(tmp_path)
    store = c.app.state.store
    keep = c.post("/api/organizations", json={"name": ORG_NAME, "side": job}).json()["id"]
    other = c.post("/api/organizations", json={"name": "Other Works", "side": job}).json()["id"]
    asked = c.post(f"/api/organizations/{other}", json={"name": ORG_NAME})
    assert asked.status_code == 409 and asked.headers["X-Cockpit-Needs"] == "same-name"
    assert c.post(f"/api/organizations/{other}", json={"name": ORG_NAME, "distinct": True}).status_code == 200
    # Now a legacy pair on one side: an edit that leaves the name alone applies, and the id stays.
    assert (
        c.post(f"/api/organizations/{other}", json={"name": ORG_NAME, "notes": "Seen at the fair"}).status_code == 200
    )
    assert store.read().get("organization", other).data["notes"] == "Seen at the fair"
    assert store.read().get("organization", keep).data["name"] == ORG_NAME


def test_a_legacy_pair_made_in_the_store_stays_editable(four):
    store = four.store
    first = an_org(four, "job")
    second = an_org(four, "job")
    assert first != second
    apply_as_person(
        store,
        four.cfg,
        [
            {
                "op": "record.edit",
                "record": {"kind": "organization", "id": second},
                "fields": {"notes": "Edited"},
                "read_version": store.read().get("organization", second).version,
            }
        ],
        "Changed",
    )
    assert store.read().get("organization", second).data["notes"] == "Edited"


# ---- organizations: the assistant's path ----------------------------------------------------------------------------

SUMMIT = "summit.example.org"
ELSEWHERE = "elsewhere.example.net"


def _summit(f):
    """An organization on the job side with a person known at its domain."""
    org = an_org(f, "job")
    make(
        f.store,
        "person",
        full_name="Ada Summit",
        sides=[f.ids["job"]],
        name_verified=True,
        org=org,
        how_to_reach={"email": [f"ada@{SUMMIT}"]},
    )
    return org


def _set_org(f, person: str, *, own_words: bool = False, note: str | None = None):
    """The assistant sets a person's organization by name, from an outside input; with `own_words`, from the person's
    own typed note (`note`, by default one that names the organization)."""
    store, cfg = f.store, f.cfg
    note = note or f"{ORG_NAME} is where they work"
    op = {
        "op": "record.set",
        "kind": "person",
        "id": person,
        "field": "org",
        "value": ORG_NAME,
        "evidence": {"quote": note},
    }
    cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})
    if own_words:
        request = request_of(f, "pm", project=f.ids["job"], note=note)
        inputs = Inputs(request, None, "", note, "trusted")
    else:
        request = request_of(f, "input", source=f.held["job"].source)
        inputs = Inputs(request, f.held["job"].source, note, "", "untrusted")
    ctx = Context(store, cfg, People(store, cfg), ("record.set",), inputs, actor="assistant")
    return apply_changeset(cs, check(cs, ctx), ctx, run=None)


def _orgs(f):
    return [o.id for o in f.store.read().list("organization") if o.data["name"] == ORG_NAME]


def test_evidence_that_conflicts_holds_the_step_with_a_question_and_makes_and_merges_nothing(four):
    org = _summit(four)
    who = reached_at(four, "job", "Pat Lee", f"pat@{ELSEWHERE}")
    changeset = _set_org(four, who)
    held = four.store.read().get("changeset", changeset).data["ops"][0]
    assert held["status"] == "held"
    assert "same organization" in held["reason"] and ORG_NAME in held["reason"]
    assert four.store.read().get("person", who).data.get("org") is None
    assert _orgs(four) == [org]


def test_a_different_one_answer_creates_the_organization_on_the_side_with_both_ids_kept(four):
    org = _summit(four)
    who = reached_at(four, "job", "Pat Lee", f"pat@{ELSEWHERE}")
    changeset = _set_org(four, who)
    release(four.store, four.cfg, changeset, 0)
    made = four.store.read().get("person", who).data["org"]
    assert made != org and sorted(_orgs(four)) == sorted([org, made])
    assert four.store.read().get("organization", made).data["side"] == four.ids["job"]
    assert four.store.read().get("organization", org).data["name"] == ORG_NAME


def test_the_same_one_answer_links_the_existing_organization_and_makes_none(four):
    org = _summit(four)
    who = reached_at(four, "job", "Pat Lee", f"pat@{ELSEWHERE}")
    changeset = _set_org(four, who)
    release(four.store, four.cfg, changeset, 0, organization=org)
    assert four.store.read().get("person", who).data["org"] == org
    assert _orgs(four) == [org]


def test_a_new_project_or_person_whose_organization_is_not_sure_is_made_and_one_question_asks_about_it(
    four, monkeypatch
):
    """The part nobody can settle is left open; it never keeps the project or the person from being there."""
    from engine import contact_tally

    org, store, cfg = _summit(four), four.store, four.cfg
    pat = contact_tally.Contact(f"pat@{ELSEWHERE}", "Pat Lee", "Pat Lee", 3, 2, None, None)
    monkeypatch.setattr(contact_tally, "tally", lambda store, cfg: [pat])
    person = {"op": "person.add", "full_name": "Pat Lee", "org": ORG_NAME}
    note = "They are a client of mine now, and Pat Lee works there"
    project = {"op": "project.add", "name": ORG_NAME, "parent": four.ids["job"], "organization": ORG_NAME}
    for op, own_words in ((person, False), (project, True)):
        cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})
        if own_words:
            inputs = Inputs(request_of(four, "pm", project=four.ids["job"], note=note), None, "", note, "trusted")
        else:
            source = four.held["job"].source
            inputs = Inputs(request_of(four, "input", source=source), source, note, "", "untrusted")
        ctx = Context(store, cfg, People(store, cfg), (op["op"],), inputs, actor="assistant")
        changeset = apply_changeset(cs, check(cs, ctx), ctx, run=None)
        made, asked = store.read().get("changeset", changeset).data["ops"]
        assert (made["status"], asked["status"]) == ("applied", "held"), (made["reason"], asked["reason"])
        ((kind, record),) = [(r["kind"], r["id"]) for r in made["records"]]
        field = {"person": "org", "project": "organization"}[kind]
        assert store.read().get(kind, record).data.get(field) is None
        assert asked["op"]["field"] == field and asked["asks"]["candidates"] == [org]
        release(store, cfg, changeset, 1, organization=org)
        assert store.read().get(kind, record).data[field] == org
    assert _orgs(four) == [org]


def test_a_new_project_that_is_only_work_for_an_organization_asks_nothing_and_is_not_linked(four):
    """A project and the organization it is linked to are one thing with one name, so work done for a client is
    neither linked to them nor asked about."""
    org, store, cfg = _summit(four), four.store, four.cfg
    note = "The Autumn Fair is work for them"
    op = {"op": "project.add", "name": "Autumn Fair", "parent": four.ids["job"], "organization": ORG_NAME}
    cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})
    inputs = Inputs(request_of(four, "pm", project=four.ids["job"], note=note), None, "", note, "trusted")
    ctx = Context(store, cfg, People(store, cfg), ("project.add",), inputs, actor="assistant")
    (made,) = store.read().get("changeset", apply_changeset(cs, check(cs, ctx), ctx, run=None)).data["ops"]
    assert made["status"] == "applied", made["reason"]
    assert store.read().get("project", made["records"][0]["id"]).data.get("organization") is None
    assert _orgs(four) == [org] and store.read().get("organization", org).data["name"] == ORG_NAME


def test_a_known_domain_links_to_its_organization(four):
    org = _summit(four)
    who = reached_at(four, "job", "Pat Lee", f"pat@{SUMMIT}")
    changeset = _set_org(four, who)
    assert four.store.read().get("changeset", changeset).data["ops"][0]["status"] == "applied"
    assert four.store.read().get("person", who).data["org"] == org
    assert _orgs(four) == [org]


def _held_as_candidate(f, changeset: str, org: str, who: str) -> None:
    held = f.store.read().get("changeset", changeset).data["ops"][0]
    assert held["status"] == "held" and held["asks"]["candidates"] == [org]
    assert f.store.read().get("person", who).data.get("org") is None and _orgs(f) == [org]


def test_a_lone_name_with_no_evidence_is_a_candidate_and_the_step_asks(four):
    """A lone name match is a candidate: linking needs independent evidence or the person's confirmation. A public mail
    service is no evidence."""
    org = _summit(four)
    who = reached_at(four, "job", "Pat Lee", f"pat@{sorted(shipped_public_domains())[0]}")
    _held_as_candidate(four, _set_org(four, who), org, who)


def test_a_lone_name_whose_organization_shows_no_domain_yet_is_still_a_candidate(four):
    org = an_org(four, "job")  # nobody known there: nothing to check the domain against
    who = reached_at(four, "job", "Pat Lee", f"pat@{SUMMIT}")
    _held_as_candidate(four, _set_org(four, who), org, who)


def test_the_persons_own_words_naming_the_one_organization_link_it(four):
    org = _summit(four)
    who = reached_at(four, "job", "Pat Lee", f"pat@{sorted(shipped_public_domains())[0]}")
    changeset = _set_org(four, who, own_words=True)
    outcome = four.store.read().get("changeset", changeset).data["ops"][0]
    assert outcome["status"] == "applied", outcome.get("reason")
    assert four.store.read().get("person", who).data["org"] == org and _orgs(four) == [org]


# ---- a shared person stays one record -------------------------------------------------------------------------------


def test_a_person_on_two_sides_keeps_their_id_through_a_rename_and_a_move_of_their_project(four):
    store, cfg = four.store, four.cfg
    shared_person = make(
        store, "person", full_name="Sam Shared", sides=[four.ids["job"], four.ids["biza"]], name_verified=True
    )
    mine = _launch(four, "job")
    with store.transaction() as tx:
        tx.update("project", mine, {"owner": shared_person}, _PM, read_version=tx.get("project", mine).version)
    people_before = [p.id for p in store.read().list("person")]

    def edit(**fields):
        op = {
            "op": "record.edit",
            "record": {"kind": "project", "id": mine},
            "fields": fields,
            "read_version": store.read().get("project", mine).version,
        }
        apply_as_person(store, cfg, [op], "Changed")

    edit(name="Launch, renamed")
    edit(parent=four.ids["biza"])
    person = store.read().get("person", shared_person)
    assert person.data["sides"] == [four.ids["job"], four.ids["biza"]] and person.data["name_verified"] is True
    assert store.read().get("project", mine).data["owner"] == shared_person
    assert [p.id for p in store.read().list("person")] == people_before


# ---- the question on Today: "the same one" and "another one" --------------------------------------------------------


def _held_organization(f):
    """An assistant's naming of an organization the evidence doesn't settle, held, with its candidate."""
    org = _summit(f)
    who = reached_at(f, "job", "Pat Lee", f"pat@{ELSEWHERE}")
    return org, who, _set_org(f, who)


def test_a_held_organization_names_its_candidates_and_nothing_is_made_or_linked(four):
    from engine import held_ask

    org, who, changeset = _held_organization(four)
    held = four.store.read().get("changeset", changeset).data["ops"][0]
    assert held["status"] == "held" and held["asks"]["candidates"] == [org]
    shown = held_ask.describe(
        four.store.read(), People(four.store, four.cfg), held["op"], cfg=four.cfg, organization=held["asks"]
    )
    assert shown["ask"] == "organization" and shown["item"] == ORG_NAME
    (choice,) = shown["choices"]
    assert choice["id"] == org and choice["name"] == ORG_NAME
    assert (
        SUMMIT in choice["detail"]
        and sides.side_names(four.store.read(), four.cfg)[four.ids["job"]] in choice["detail"]
    )
    assert four.store.read().get("person", who).data.get("org") is None and _orgs(four) == [org]


def _app_on(four, tmp_path):
    from fastapi.testclient import TestClient

    from api.app import create_app

    ws, cfg = four.ws, four.cfg
    c = TestClient(create_app(ws, cfg, "test-token-value", start_worker=False, ui_dist=tmp_path / "no-ui"))
    c.headers["Authorization"] = "Bearer test-token-value"
    return c


@pytest.mark.parametrize("same", [True, False])
def test_the_held_line_offers_both_answers_and_each_release_and_undo_is_as_said(four, tmp_path, same):
    org, who, changeset = _held_organization(four)
    request = next(r.id for r in four.store.read().list("request") if r.data.get("source") == four.held["job"].source)
    with four.store.transaction() as tx:  # as the pipeline links the request to the answer it made
        tx.update(
            "request",
            request,
            {"changeset": changeset, "state": "done"},
            _PM,
            read_version=tx.get("request", request).version,
        )
    c = _app_on(four, tmp_path)
    (line,) = [x for x in c.get("/api/today/queue").json() if x["kind"] == "held" and x["changeset"] == changeset]
    assert line["held"]["ask"] == "organization" and [x["id"] for x in line["held"]["choices"]] == [org]
    url = f"/api/changesets/{changeset}/ops/0"
    body = {"organization": org} if same else {}
    assert c.post(f"{url}/release", json=body).status_code == 200
    # The organization is kept on the person's membership of the side the message came from.
    linked = person_facts.value(four.store.read().get("person", who).data, "org", four.ids["job"])
    assert (linked == org) is same and sorted(_orgs(four)) == sorted([org] if same else [org, linked])
    assert c.post(f"/api/changesets/{changeset}/ops/0/unrelease").json()["restored"] == [0]
    undone = four.store.read().get("person", who).data
    assert person_facts.value(undone, "org", four.ids["job"]) is None and org in _orgs(four)
    assert four.store.read().get("organization", org).data["name"] == ORG_NAME
    assert four.store.read().get("changeset", changeset).data["ops"][0]["status"] == "held"
    again = [x for x in c.get("/api/today/queue").json() if x["kind"] == "held" and x["changeset"] == changeset]
    assert [x["held"]["ask"] for x in again] == ["organization"]


def test_the_persons_own_note_that_does_not_name_the_organization_does_not_confirm_the_link(four):
    """A trusted note of the person's own that says nothing of the organization is no confirmation: the assistant's
    link to the one organization of that name waits with the question, and nothing is linked or made."""
    org = _summit(four)
    who = reached_at(four, "job", "Pat Lee", f"pat@{sorted(shipped_public_domains())[0]}")
    changeset = _set_org(four, who, own_words=True, note="Pat works with us on the launch now")
    _held_as_candidate(four, changeset, org, who)


# ---- a project the assistant proposes: the side it would go on ------------------------------------------------------


def _asked_side(f, **more):
    from engine import held_ask

    op = {"op": "project.add", "name": "Harvest Fair", **more}
    return held_ask.describe(f.store.read(), People(f.store, f.cfg), op, cfg=f.cfg)


def test_a_proposed_project_is_asked_with_the_side_it_would_go_on(four):
    """The side of the project it would be inside is the one named, however deep that is; with none it says so."""
    names = sides.side_names(four.store.read(), four.cfg)
    inside = _launch(four, "job")
    for parent in (four.ids["job"], inside):
        asked = _asked_side(four, parent=parent)
        assert (asked["step"], asked["item"], asked["side_name"]) == (
            "project_add",
            "Harvest Fair",
            names[four.ids["job"]],
        )
    assert _asked_side(four)["side_name"] == "", "on none of them is said, never left to be guessed"
    assert _asked_side(four, parent="PRJ-gone")["side_name"] == ""


def test_a_person_with_one_side_is_asked_of_no_side(tmp_path):
    _ws, c = _fresh(tmp_path)
    store, cfg = Store(_ws.db_path), _ws.config(env={})
    if len(sides.side_names(store.read(), cfg)) > 1:
        pytest.skip("a fresh workspace has one side")
    from engine import held_ask

    assert held_ask.project_side(store.read(), cfg, {"op": "project.add", "name": "Harvest Fair"}) is None
