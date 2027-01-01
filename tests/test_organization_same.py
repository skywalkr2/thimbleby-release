"""Two entries for one company become one (S-3271, design 6.11; `organization.same`): its people, its work and what
waits stand on the one that stays, mail from either address finds it, and one Undo brings both back. Everything is made
up."""

from __future__ import annotations

import json

import pytest

from engine import acts, companies, organization_same, organizations, person_memberships, person_same, sides
from engine.applier import Context, Inputs, apply_as_person, check, undo
from engine.names import People
from engine.ops import CHANGESET, PERSON_ONLY_OPS, TIERS
from engine.record_page import page
from engine.storage import Store, StoreError, WriteContext
from engine.storage.export import export_data, import_data
from tests.test_companies import (  # noqa: F401
    FERN,
    ORDERS,
    SALES,
    add,
    listed,
    org_of,
    page_of,
    screen,
    somebody,
    two_sides,
    wrote,
    wrote_on,
)
from tests.test_corrections import pm_of
from tests.test_note_beside_outside import NOW, env, run, statuses, why  # noqa: F401
from tests.test_project_news import made
from tests.test_who_owes_whom import ME, WANTED, arrives, contact, follow_ups, mail, post  # noqa: F401

PM = WriteContext(actor="pm", trust="trusted", op="test.make")
PAPER = "Fern Paper"
SHOP = "hello@fernpaper.example"
WHEN = "Could you tell me when the blue paper is back?"
LATER = "Say when the blue paper is back"


@pytest.fixture
def two(screen):  # noqa: F811
    """One company met under two names at two sites, each with somebody there and something open."""
    env, known, client = screen  # noqa: F811
    _, cfg, store = env
    known += [contact(ORDERS, FERN), contact(SHOP, PAPER)]
    ana = somebody(store, "Ana Orrin", "ana.orrin@fernhouse.example")
    gideon = somebody(store, "Gideon Pell", "gideon.pell@fernpaper.example")
    first = wrote(env)
    second = wrote(env, SHOP, PAPER, LATER, WHEN)
    while companies.settle(store, cfg):
        pass
    rows = listed(client)
    return env, client, rows[FERN]["id"], rows[PAPER]["id"], ana, gideon, (first, second)


def version(store, org: str) -> int:
    return store.read().get("organization", org).version


def joined(client, stays: str, goes: str) -> str:
    """Join them as the dialog does: the preview first, then its versions."""
    seen = client.get(f"/api/organizations/{stays}/same/{goes}").json()
    assert seen["problem"] is None, seen
    body = {k: seen[k] for k in ("stays", "goes", "stays_version", "goes_version")}
    done = client.post("/api/same-organization/join", json=body)
    assert done.status_code == 200, done.text
    return done.json()["changeset"]


def live(store) -> dict[tuple[str, str], dict]:
    """Every live record that says something of its own."""
    view = store.read()
    return {
        (kind, r.id): r.data
        for kind in ("organization", "person", "action", "question", "project", "source", "fact", "note", "copy")
        for r in view.list(kind)
    }


def said(env) -> dict[str, list]:  # noqa: F811
    """What Follow-ups shows, without the count of changes behind a line."""
    return {
        name: [{k: v for k, v in r.items() if k != "version"} for r in rows] for name, rows in follow_ups(env).items()
    }


def entry_of(store, org: str):
    (entry,) = [p for p in store.read().list("person") if p.data.get("stands_for") == org]
    return entry


# ---- the join and its Undo -------------------------------------------------------------------------------------------


def test_its_people_work_and_history_stand_on_the_one_that_stays_and_one_undo_brings_both_back(two):
    (_, cfg, store), client, fern, paper, ana, gideon, _ = two
    before, lines = live(store), said(two[0])
    assert listed(client)[FERN]["can_join"] and listed(client)[PAPER]["can_join"]
    change = joined(client, fern, paper)

    rows = listed(client)
    assert PAPER not in rows
    row = rows[FERN]
    assert (row["people"], row["open_items"], row["addresses"]) == (2, 2, [ORDERS, SHOP])
    assert row["aliases"] == [PAPER]
    assert org_of(store, ana) == org_of(store, gideon) == {fern}
    shown = page(store, "organization", fern, pm=pm_of(cfg), cfg=cfg, today=NOW.date())
    assert {a["text"] for a in shown["open_actions"]} == {WANTED, LATER}
    assert PAPER in {e["name"] for e in shown["activity"] if e["made"]}, "what happened to the other is there too"
    assert {r["text"] for r in follow_ups(two[0])[FERN]} >= {WANTED, LATER} and PAPER not in follow_ups(two[0])

    assert undo(store, change).skipped == []
    assert live(store) == before and said(two[0]) == lines
    assert {FERN, PAPER} <= set(listed(client))


@pytest.mark.parametrize(
    ("address", "shown"),
    [
        (ORDERS, FERN),
        (SHOP, PAPER),
        (SALES, FERN),
        ("returns@fernpaper.example", PAPER),
    ],
)
def test_mail_from_either_site_finds_the_one_that_stays_and_a_restart_makes_no_second_one(two, address, shown):
    env, client, fern, paper, *_ = two  # noqa: F811
    _, cfg, store = env
    joined(client, fern, paper)
    rows = set(listed(client))
    wrote(env, address, shown, "Send the blue samples", "Could you send the blue samples?")
    later = somebody(store, "Wren Harrow", f"wren.harrow@{address.partition('@')[2]}")
    for _ in range(2):  # the app's own look, and what each start of it does
        person_memberships.move_stored(store)
        assert companies.move_stored(store, cfg) == 0
        companies.settle(store, cfg)
    assert set(listed(client)) == rows and org_of(store, later) == {fern}
    row = listed(client)[FERN]
    assert row["open_items"] == 3 and address in row["addresses"]
    assert entry_of(store, fern), "one entry keeps all its mail"


def test_somebody_who_writes_from_either_site_is_read_as_from_the_one_that_stays(two):
    env, client, fern, paper, _, gideon, _ = two  # noqa: F811
    _, _, store = env
    joined(client, fern, paper)
    request = arrives(env, mail(f"{PAPER} <{SHOP}>", ME, "I'll send you the measurements on Monday."), proved=True)
    step = {
        "op": "action.add",
        "text": "Send you the measurements",
        "owners": [SHOP],
        "promised_to": [pm_of(env[1])],
        "basis": "said",
        "evidence": {"quote": "I'll send you the measurements on Monday."},
    }
    outcomes = run(env, request, [step])
    assert statuses(outcomes) == ["applied"], why(outcomes)
    assert listed(client)[FERN]["open_items"] == 3 and PAPER not in listed(client)


def test_undo_says_so_and_puts_nothing_back_when_something_it_would_change_was_changed_since(two):
    (_, cfg, store), client, fern, paper, _, gideon, _ = two
    change = joined(client, fern, paper)
    other = add(store, "organization", name="Corner Paper")
    held = store.read().get("person", gideon)
    step = {"op": "record.edit", "record": {"kind": "person", "id": gideon}, "fields": {"org": other}}
    moved = apply_as_person(store, cfg, [{**step, "read_version": held.version}], "Gideon moved on")
    before = live(store)
    report = undo(store, change)
    assert report.restored == [] and report.skipped and live(store) == before
    undo(store, moved)
    assert undo(store, change).skipped == [] and org_of(store, gideon) == {paper}


def test_undo_still_works_after_a_restart_and_keeps_whoever_came_under_it_since(two):
    (_, cfg, store), client, fern, paper, ana, gideon, _ = two
    change = joined(client, fern, paper)
    wren = somebody(store, "Wren Harrow", "wren.harrow@fernpaper.example")
    person_memberships.move_stored(store)
    assert companies.settle(store, cfg) == 1
    assert undo(store, change).skipped == []
    assert (org_of(store, ana), org_of(store, gideon), org_of(store, wren)) == ({fern}, {paper}, {fern})
    assert entry_of(store, paper).data["full_name"] == PAPER and entry_of(store, fern).data["full_name"] == FERN


def test_where_somebody_works_moving_to_their_side_at_a_start_is_no_change_since(two):
    (_, cfg, store), client, fern, paper, _, gideon, _ = two
    side = cfg.workspace.project.personal or store.read().list("project")[0].id
    with store.transaction() as tx:
        held = tx.get("person", gideon)
        flat = {"org": paper, "sides": [side], "memberships": []}
        tx.update("person", gideon, flat, PM, read_version=held.version)
    change = joined(client, fern, paper)
    person_memberships.move_stored(store)
    assert org_of(store, gideon) == {fern}
    assert undo(store, change).skipped == [] and org_of(store, gideon) == {paper}


def test_what_waits_for_me_names_the_one_that_stays_and_an_answer_given_since_stays_given(two):
    (_, _, store), client, fern, paper, ana, _, _ = two
    step = {"op": "record.set", "kind": "person", "id": ana, "field": "org", "value": paper}
    request = add(store, "request", task="notes", origin="pm", state="done", created_at=NOW.isoformat())
    ops = [{"index": i, "op": step, "status": s, "group": f"op{i}"} for i, s in enumerate(("held", "applied", "held"))]
    data = {"request": request, "ops": ops, "status": "applied", "trust": "trusted", "created_at": NOW.isoformat()}
    waits = add(store, "changeset", **data)
    change = joined(client, fern, paper)

    def values() -> list[str]:
        return [o["op"]["value"] for o in store.read().get("changeset", waits).data["ops"]]

    assert values() == [fern, paper, fern], "what was done stays as it was"
    with store.transaction() as tx:
        held = tx.get("changeset", waits)
        answered = [{**o, "status": "refused"} if o["index"] == 0 else o for o in held.data["ops"]]
        tx.update("changeset", waits, {"ops": answered}, PM, read_version=held.version)
    assert undo(store, change).skipped == []
    assert values() == [fern, paper, paper]


def test_an_answer_begun_before_the_join_lands_on_the_one_that_stays(two):
    (_, cfg, store), client, fern, paper, _, _, _ = two
    desk = entry_of(store, paper).id
    dana = somebody(store, "Dana Lark", "dana.lark@post.example")
    joined(client, fern, paper)
    ops = [
        {"op": "record.set", "kind": "person", "id": dana, "field": "org", "value": paper},
        {"op": "action.add", "text": "Send the forms", "owners": [desk], "evidence": {"quote": "send the forms"}},
    ]
    apply_as_person(store, cfg, ops, "Two steps", note="send the forms")
    assert org_of(store, dana) == {fern}
    (sent,) = [a for a in store.read().list("action") if a.data["text"] == "Send the forms"]
    assert [o["person"] for o in sent.data["owners"]] == [entry_of(store, fern).id]


def test_undo_of_the_to_do_either_one_came_with_still_works_after_the_join(two):
    (_, _, store), client, fern, paper, _, _, (first, second) = two
    joined(client, fern, paper)
    for request, text in ((second, LATER), (first, WANTED)):
        answer = client.post(f"/api/changesets/{made(store, request)}/undo", json={}).json()
        assert answer["restored"] and not answer["skipped"], answer
        assert {"kind": "organization", "id": fern, "field": "name"} in answer["left"]
        assert not any(a.data["text"] == text for a in store.read().list("action"))
    assert listed(client)[FERN]["people"] == 2


def test_an_earlier_change_of_where_somebody_works_can_still_be_undone(two):
    (_, cfg, store), client, fern, paper, _, gideon, _ = two
    other = add(store, "organization", name="Corner Paper")
    held = store.read().get("person", gideon)
    step = {"op": "record.edit", "record": {"kind": "person", "id": gideon}, "fields": {"org": other}}
    earlier = apply_as_person(store, cfg, [{**step, "read_version": held.version}], "Gideon moved on")
    joined(client, fern, paper)
    assert undo(store, earlier).skipped == [] and org_of(store, gideon) == {fern}


def test_one_the_app_filled_by_itself_can_still_be_taken_off_the_list_after_the_join(two):
    (_, _, store), client, fern, paper, ana, gideon, _ = two
    joined(client, fern, paper)
    assert listed(client)[FERN]["can_go"]
    assert client.post(f"/api/organizations/{fern}/remove").status_code == 200
    assert org_of(store, ana) == org_of(store, gideon) == set()
    assert client.post(f"/api/organizations/{fern}/restore").status_code == 200
    assert org_of(store, ana) == org_of(store, gideon) == {fern}


def test_a_second_join_follows_the_first_and_the_first_is_undone_last(two):
    (_, _, store), client, fern, paper, _, gideon, _ = two
    third = add(store, "organization", name="Corner Paper")
    one = joined(client, fern, paper)
    then = joined(client, third, fern)
    assert person_same.follow(store.read(), paper, "organization") == third and org_of(store, gideon) == {third}
    assert listed(client)["Corner Paper"]["aliases"] == [FERN, PAPER]
    refused = undo(store, one)
    assert refused.restored == [] and FERN in refused.skipped[0]["reason"]
    assert undo(store, then).skipped == [] and undo(store, one).skipped == []
    assert org_of(store, gideon) == {paper}


def test_one_that_was_joined_comes_back_only_by_undoing_the_join(two):
    (_, _, store), client, fern, paper, *_ = two
    joined(client, fern, paper)
    answer = client.post(f"/api/organizations/{paper}/restore")
    assert answer.status_code == 409 and "Undo" in answer.json()["detail"]
    assert store.read().get("organization", paper) is None


# ---- what the one that stays gets ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ours", "theirs", "kept", "lost"),
    [
        (None, "Paper by post", "Paper by post", None),
        ("Opens at nine", "Paper by post", "Opens at nine", "Paper by post"),
    ],
)
def test_it_keeps_its_own_name_and_notes_and_gets_what_it_has_none_of(screen, ours, theirs, kept, lost):  # noqa: F811
    (_, cfg, store), _, client = screen
    first = add(store, "organization", name=FERN, aliases=["The Fern"], **({"notes": ours} if ours else {}))
    second = add(store, "organization", name=PAPER, aliases=["the fern", "Blue Paper"], notes=theirs)
    seen = organization_same.preview(store, cfg, first, second)
    assert (seen.lost_notes, seen.names) == (lost, [PAPER, "Blue Paper"])
    joined(client, first, second)
    data = store.read().get("organization", first).data
    assert (data["name"], data["notes"], data["aliases"]) == (FERN, kept, ["The Fern", PAPER, "Blue Paper"])


def test_the_preview_counts_what_moves_as_the_list_does_and_changes_nothing(two):
    (_, _, store), client, fern, paper, *_ = two
    at = store.read().ledger_position()
    seen = client.get(f"/api/organizations/{fern}/same/{paper}").json()
    row = listed(client)[PAPER]
    assert (seen["people"], seen["todos"], seen["questions"]) == (row["people"], row["open_items"], 0) == (1, 1, 0)
    assert seen["names"] == [PAPER] and seen["lost_notes"] is None and seen["problem"] is None
    (choice,) = [c for c in client.get(f"/api/organizations/{fern}/same").json() if c["id"] == paper]
    assert choice["name"] == PAPER and choice["addresses"] == [SHOP]
    assert store.read().ledger_position() == at


def test_a_message_i_said_yes_to_is_counted_and_the_yes_no_longer_covers_it(two):
    (_, _, store), client, fern, paper, *_ = two
    target = {"kind": "message", "recipients": [{"role": "to", "person": entry_of(store, paper).id, "address": SHOP}]}
    with store.transaction() as tx:
        sent = tx.create("act", {"channel": "copy", "target": target, "status": "approved"}, PM)
    before = acts.fingerprint(store.read(), sent.data)
    assert client.get(f"/api/organizations/{fern}/same/{paper}").json()["approved"] == 1
    change = joined(client, fern, paper)
    now = store.read().get("act", sent.id).data
    assert now["target"]["recipients"][0]["person"] == entry_of(store, fern).id
    assert acts.fingerprint(store.read(), now) != before
    undo(store, change)
    assert acts.fingerprint(store.read(), store.read().get("act", sent.id).data) == before


# ---- which two, and who may ------------------------------------------------------------------------------------------


def test_each_side_keeps_its_own_entry_and_one_on_no_side_goes_to_the_side_of_the_other(two_sides):  # noqa: F811
    env, _, client, first, second = two_sides  # noqa: F811
    _, cfg, store = env
    wrote_on(env, first, ORDERS, "Send the paper")
    wrote_on(env, second, SALES, "Mend my own chair", "Could you mend my own chair, please?")
    by = {o["addresses"][0]: o for o in client.get("/api/organizations").json() if o["addresses"]}
    one, two = by[ORDERS]["id"], by[SALES]["id"]
    refused = client.post(
        "/api/same-organization/join",
        json={"stays": one, "goes": two, "stays_version": version(store, one), "goes_version": version(store, two)},
    )
    assert refused.status_code == 409 and "different sides" in refused.json()["detail"]
    assert two not in {c["id"] for c in client.get(f"/api/organizations/{one}/same").json()}

    loose = add(store, "organization", name=PAPER)
    assert {loose} <= {c["id"] for c in client.get(f"/api/organizations/{one}/same").json()}
    joined(client, loose, one)
    assert organizations.sides_of(store.read(), cfg, store.read().get("organization", loose)) == {first}
    assert page_of(store, cfg, loose) == ["Send the paper"] and page_of(store, cfg, two) == ["Mend my own chair"]


def test_one_on_no_side_whose_people_are_on_another_side_is_not_joined(two_sides):  # noqa: F811
    env, _, client, first, second = two_sides  # noqa: F811
    _, cfg, store = env
    here = add(store, "organization", name=FERN, side=first)
    there = add(store, "organization", name=PAPER)
    somebody(
        store, "Osric Pell", "osric.pell@post.example", sides=[second], memberships=[{"side": second, "org": there}]
    )
    assert organization_same.problem(store.read(), cfg, here, there)
    assert there not in {o.id for o in organization_same.choices(store.read(), cfg, here)}


def test_my_own_work_stays_and_never_becomes_part_of_another(two_sides):  # noqa: F811
    env, _, client, *_ = two_sides  # noqa: F811
    _, cfg, store = env
    first, mine = next((s.project, s.organization) for s in sides.side_list(store.read(), cfg) if s.organization)
    other = add(store, "organization", name=PAPER, side=first)
    assert "your own work" in organization_same.problem(store.read(), cfg, other, mine)
    joined(client, mine, other)
    assert store.read().get("project", first).data["name"] == store.read().get("organization", mine).data["name"]


def test_only_the_person_joins_two(two):
    (_, cfg, store), _, fern, paper, *_ = two
    versions = {"stays_version": version(store, fern), "goes_version": version(store, paper)}
    op = {"op": "organization.same", "stays": fern, "goes": paper, **versions}
    cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})

    def refused(actor: str) -> list[str]:
        inputs = Inputs("REQ-1", None, "", "", "trusted")
        ctx = Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), inputs, actor=actor)
        return [p.check for p in check(cs, ctx) if p.severity == "refuse"]

    from engine.actions import ACTION_CORE_OPS

    assert refused("assistant") == ["person-only"] and refused("pm") == []
    assert "organization.same" in PERSON_ONLY_OPS and TIERS["organization.same"] == "system"
    assert "organization.same" not in ACTION_CORE_OPS, "an add-on's action never offers it either"


def test_one_that_changed_since_it_was_read_or_is_gone_is_not_joined(two):
    (_, cfg, store), client, fern, paper, *_ = two
    versions = {"stays_version": version(store, fern), "goes_version": version(store, paper)}
    with store.transaction() as tx:
        tx.update("organization", paper, {"notes": "By post"}, PM, read_version=versions["goes_version"])
    with pytest.raises(StoreError, match="changed while"):
        organization_same.join(store, cfg, fern, paper, **versions)
    with pytest.raises(StoreError, match="same entry"):
        organization_same.join(store, cfg, fern, fern, stays_version=1, goes_version=1)
    joined(client, fern, paper)
    pressed_twice = {"stays": fern, "goes": paper, "stays_version": 1, "goes_version": 1}
    assert client.post("/api/same-organization/join", json=pressed_twice).status_code == 409


def test_the_export_and_import_hold_the_join_and_its_undo(two, tmp_path):
    (_, cfg, store), client, fern, paper, _, gideon, _ = two
    change = joined(client, fern, paper)
    export_data(store, tmp_path / "out")
    fresh = Store(tmp_path / "fresh.db", cfg=cfg)
    try:
        import_data(fresh, tmp_path / "out")
        assert person_same.follow(fresh.read(), paper, "organization") == fern
        assert undo(fresh, change).skipped == [] and org_of(fresh, gideon) == {paper}
    finally:
        fresh.close()


def test_every_live_record_that_can_name_an_organization_names_the_one_that_stays(two):
    (_, _, store), client, fern, paper, *_ = two
    at = NOW.isoformat()
    known = {"origin": "person", "learned_at": at, "status": "active"}
    scope = {"records": ["person"], "filter": {"org": paper}}
    rule = add(store, "rule", name="Short", text="Keep it short", **known, applies_to=scope)
    fact = add(store, "fact", text="Closed in May", about=paper, evidence={"source": "note", "quote": "closed in May"})
    change = joined(client, fern, paper)
    texts = [
        (kind, r.id)
        for kind in store.plugins.records
        if kind not in person_same.HISTORY and kind != "changeset"
        for r in store.read().list(kind)
        if f'"{paper}"' in json.dumps(r.data)
    ]
    assert texts == []
    assert store.read().get("rule", rule).data["applies_to"]["filter"]["org"] == fern
    undo(store, change)
    assert store.read().get("fact", fact).data["about"] == paper
