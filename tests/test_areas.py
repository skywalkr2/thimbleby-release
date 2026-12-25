"""Areas of life under the personal project (design 6.32, "Personal life", S4).

An area has no end day and what a draft about it draws on stops at it: a draft in one area gets no facts, lessons or
open items from a sibling area. Which accounts read an area, and whether anything leaves the computer, is said on its
page. A rule narrows the items filed under the personal project to those that share a word; whether they make an area
is the assistant's judgment (tests/test_area_offers.py), kept as an offer, and keeping the offer starts the area and
files the items as the person's own edits. Names and ids come from the fixtures."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from engine import action_work, areas, learn, today_queue
from engine import packet as packets
from engine.intake import hand_in
from engine.records import Project
from engine.storage import Store, StoreError, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, without_first_go

NOW = datetime(2026, 10, 19, 9, 0, tzinfo=UTC)
TODAY = date(2026, 10, 19)
_TEST = WriteContext(actor="pm", trust="trusted", op="test.areas")
ZONE_UTC = {"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC"}
HOSTED_HOST = "api.example.com"


def build(tmp_path, **env):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    without_first_go(ws.config_dir)
    cfg = ws.config(env={**ZONE_UTC, **env})
    return ws, cfg, Store(ws.db_path)


@pytest.fixture
def env(tmp_path):
    ws, cfg, store = build(tmp_path)
    yield ws, cfg, store
    store.close()


_ASSISTANT = WriteContext(actor="assistant", trust="untrusted", op="notes")


def make(store, kind, **data) -> str:
    with store.transaction() as tx:
        return tx.create(kind, data, _TEST).id


def made_by_the_assistant(store, kind, **data) -> str:
    with store.transaction() as tx:
        return tx.create(kind, data, _ASSISTANT).id


def personal_of(cfg) -> str:
    return cfg.workspace.project.personal


def tree(store, cfg) -> dict[str, str]:
    """Personal, two areas under it, a project inside the first area, and a project that is in no area."""
    personal = personal_of(cfg)
    health = make(store, "project", name="Health", area=True, parent=personal)
    home = make(store, "project", name="Garden", area=True, parent=personal)
    dental = make(store, "project", name="Dental plan", parent=health)
    trip = make(store, "project", name="Spring trip", parent=personal)
    return {"personal": personal, "health": health, "home": home, "dental": dental, "trip": trip}


def test_an_area_has_no_end_day_and_a_project_inside_it_may(env):
    _, cfg, store = env
    ids = tree(store, cfg)
    assert store.read().get("project", ids["health"]).data["area"] is True
    assert store.read().get("project", ids["dental"]).data["area"] is False
    with pytest.raises(ValueError, match="no target day"):
        Project.model_validate({"id": "PRJ-9", "name": "Health", "area": True, "target": "2027-01-01"})
    with store.transaction() as tx:
        cur = tx.get("project", ids["dental"])
        tx.update("project", ids["dental"], {"target": "2027-01-01"}, _TEST, read_version=cur.version)


def test_reach_is_the_area_what_is_inside_it_and_what_is_above_it(env):
    _, cfg, store = env
    ids = tree(store, cfg)
    view = store.read()
    assert areas.area_of(view, ids["dental"]) == ids["health"]
    assert areas.area_of(view, ids["health"]) == ids["health"]
    assert areas.area_of(view, ids["trip"]) is None and areas.area_of(view, ids["personal"]) is None
    assert areas.reach(view, [ids["dental"]]) == {ids["health"], ids["dental"], ids["personal"]}
    assert areas.reach(view, [ids["trip"]]) is None and areas.reach(view, [None]) is None
    out = areas.outside(areas.reach(view, [ids["health"]]))
    assert out({"project": ids["home"]}) and not out({"project": ids["dental"]}) and not out({"project": None})
    assert out({"projects": [ids["home"]]})  # a question names its projects in a list
    assert not areas.outside(None)({"project": ids["home"]})


def _fill(store, ids, me):
    """One of each kind of thing in each of two sibling areas and one above them, each with its own words."""
    for key in ("health", "home", "personal"):
        project = ids[key]
        make(store, "fact", text=f"The {key} fact", project=project, trust="trusted")
        make(store, "action", text=f"Do the {key} chore", owners=[{"person": me}], project=project)
        make(store, "question", to=me, title=f"Which {key} option?", projects=[project])
    for key in ("health", "home"):
        make(
            store,
            "lesson",
            text=f"The {key} lesson",
            origin="person",
            trust="trusted",
            status="active",
            learned_at=NOW.isoformat(),
            kept_by=me,
            kept_at=NOW.isoformat(),
            applies_to={"scope": "projects", "projects": [ids[key]]},
        )


def test_a_draft_in_one_area_gets_no_facts_lessons_or_records_from_a_sibling_area(env):
    ws, cfg, store = env
    me = cfg.workspace.user.person
    ids = tree(store, cfg)
    _fill(store, ids, me)

    def seen(packet) -> str:
        return "\n".join([packet.task.instructions, packet.task.stable, packet.task.request])

    # An input handed in for the health area: its own and what is above it are there, the home area's are not.
    handed = hand_in(ws, store, note="Look at this", pasted="Call about the visit.", project=ids["health"], cfg=cfg)
    text = seen(packets.build(ws, store, cfg, handed.request, TODAY))
    for kept in ("The health fact", "Do the health chore", "Which health option?", "The health lesson"):
        assert kept in text, kept
    assert "Do the personal chore" in text  # the personal project is above the area
    for left in ("The home fact", "Do the home chore", "Which home option?", "The home lesson", "| Garden"):
        assert left not in text, left

    # The same input about no project sees every area, as it did before.
    handed = hand_in(ws, store, note="Look at this", pasted="Call about the visit.", cfg=cfg)
    text = seen(packets.build(ws, store, cfg, handed.request, TODAY))
    assert "Do the home chore" in text and "Do the health chore" in text

    # The work an action in an area is handed to the assistant for follows the same reach.
    action = make(store, "action", text="Draft the note to the clinic", owners=[{"person": me}], project=ids["health"])
    request = action_work.hand_over(store, action)
    text = seen(packets.build(ws, store, cfg, request, TODAY))
    assert "The health lesson" in text and "The health fact" in text
    for left in ("The home fact", "The home lesson", "| Garden"):
        assert left not in text, left


def _with_accounts(tmp_path):
    """A workspace with a local server that takes only the private level, a hosted service that takes another, and the
    stand-in, which takes the other level too."""
    import yaml

    from engine.ai.adapters import GENERIC_ADAPTER

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    path = ws.config_dir / "ai.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    levels = ["open", "internal", "restricted"]
    data["content_levels"] = {"private": "Never leaves this computer", "other": "Everything else"}
    data["providers"]["stub"]["content_levels"] = ["other"]
    data["providers"]["localbox"] = {
        "adapter": GENERIC_ADAPTER,
        "base_url": "http://localhost:8080/v1",
        "models": {"default": "m"},
        "allowed_data": levels,
        "content_levels": ["private"],
    }
    data["providers"]["hosted"] = {
        "adapter": GENERIC_ADAPTER,
        "base_url": "https://" + HOSTED_HOST + "/v1",
        "models": {"default": "m"},
        "allowed_data": levels,
        "content_levels": ["other"],
    }
    data["tiers"] = {
        "routine": {"use": "localbox/default", "fallback": ["hosted/default"]},
        "deep": {"use": "stub/default"},
    }
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    cfg = ws.config(env=ZONE_UTC)
    return ws, cfg


def test_a_private_area_is_read_only_by_the_accounts_that_take_its_level_and_the_line_says_where_that_runs(tmp_path):
    ws, cfg = _with_accounts(tmp_path)
    store = Store(ws.db_path)
    try:
        personal = personal_of(cfg)
        private = make(store, "project", name="Health", area=True, parent=personal, content_levels=["private"])
        found = areas.reading(store.read(), cfg, private)
        assert found.levels == ("private",)
        assert [(r.account, r.leaves) for r in found.readers] == [("localbox", False)] and found.state == "local"
        # A project inside it carries the area's level, so it is read by the same accounts.
        inside = make(store, "project", name="Dental plan", parent=private)
        assert areas.reading(store.read(), cfg, inside).levels == ("private",)
        # The other level is taken by the hosted service and the stand-in, so reading it sends material away.
        other = make(store, "project", name="Money", area=True, parent=personal, content_levels=["other"])
        found = areas.reading(store.read(), cfg, other)
        assert [r.account for r in found.readers] == ["hosted", "stub"] and found.state == "away"
        assert [r.account for r in found.readers if r.leaves] == ["hosted", "stub"]
        # A level that no account takes is read by none, and the page says nothing leaves because nothing reads it.
        odd = make(store, "project", name="Papers", area=True, parent=personal)
        cfg.ai.content_levels["nobody"] = "Nobody takes this"
        with store.transaction() as tx:
            cur = tx.get("project", odd)
            tx.update("project", odd, {"content_levels": ["nobody"]}, _TEST, read_version=cur.version)
        none = areas.reading(store.read(), cfg, odd)
        assert none.readers == () and none.state == "none"
    finally:
        store.close()


def test_the_projects_knows_page_carries_the_reading_line(tmp_path):
    from engine import project_knows

    ws, cfg = _with_accounts(tmp_path)
    store = Store(ws.db_path)
    try:
        area = make(store, "project", name="Health", area=True, parent=personal_of(cfg), content_levels=["private"])
        found = project_knows.knows(store.read(), area, cfg)
        assert found["area"] is True
        assert found["reading"] == {
            "state": "local",
            "levels": ["private"],
            "readers": [{"account": "localbox", "name": "localbox", "leaves": False, "unknown": False}],
            "choices": [
                {
                    "account": "localbox",
                    "name": "localbox",
                    "reads": True,
                    "leaves": False,
                    "locked": None,
                    "unknown": False,
                },
                {
                    "account": "hosted",
                    "name": "hosted",
                    "reads": False,
                    "leaves": True,
                    "locked": None,
                    "unknown": False,
                },
                {
                    "account": "stub",
                    "name": "Stand-in account",
                    "reads": False,
                    "leaves": True,
                    "locked": None,
                    "unknown": True,
                },
            ],
        }
        assert all(u["field"] != "target" for u in found["unknown"] if u["kind"] == "field")
    finally:
        store.close()


# ---- offering an area ----------------------------------------------------------------------------------------------


def _item(store, cfg, kind, text, project=None):
    """An item the assistant filed, so the person's move of it is a correction."""
    project = project or personal_of(cfg)
    if kind == "action":
        return made_by_the_assistant(
            store, "action", text=text, owners=[{"person": cfg.workspace.user.person}], project=project
        )
    if kind == "question":
        return made_by_the_assistant(store, "question", to=cfg.workspace.user.person, title=text, projects=[project])
    return made_by_the_assistant(store, "fact", text=text, project=project, trust="trusted")


def _four_dentist_items(store, cfg):
    return [
        _item(store, cfg, "action", "Book the dentist for a cleaning"),
        _item(store, cfg, "action", "Ask the dentist about the crown"),
        _item(store, cfg, "fact", "The dentist is closed on Fridays"),
        _item(store, cfg, "question", "Which dentist takes the new plan?"),
    ]


def offer_for(store, items, name="Dentist", why="Four items about the one dentist."):
    """An area the assistant offered for items (kind, id), as the `area.offer` op keeps it."""
    kinds = {"ACT": "action", "Q": "question", "FACT": "fact", "EVT": "event"}
    with store.transaction() as tx:
        return tx.create(
            "area_offer",
            {
                "name": name,
                "why": why,
                "items": [{"kind": kinds[i.rpartition("-")[0]], "id": i} for i in items],
                "status": "offered",
                "offered_at": NOW.isoformat(),
            },
            _TEST,
        ).id


def test_the_rule_narrows_to_items_that_share_a_word_and_never_for_everyday_words(env):
    _, cfg, store = env
    dentist = _four_dentist_items(store, cfg)
    for text in ("Pick up the grocery order", "Return the library book", "Call about the order"):
        _item(store, cfg, "action", text)
    found = areas.narrowed(store.read(), cfg)
    assert sorted(c.id for c in found) == sorted(dentist)
    assert all("dentist" in c.shared for c in found)
    # Narrowing offers nothing by itself: no line on Today until the assistant has read the items and offered an area.
    assert [x for x in today_queue.queue(env[0], store, cfg, NOW) if x.kind == "area"] == []


def test_items_waiting_for_an_owner_never_narrow_to_a_word_from_the_apps_own_line_title(env):
    _, cfg, store = env
    me = cfg.workspace.user.person
    for text in ("Reserve the venue list", "Confirm the headcount", "Print the programs", "Order the badges"):
        action = made_by_the_assistant(store, "action", text=text, owners=[], status="held", project=personal_of(cfg))
        with store.transaction() as tx:
            tx.create(
                "question",
                {
                    "to": me,
                    "title": f"Pick an owner: {text}",
                    "kind": "routing",
                    "options": [],
                    "resolves": {"kind": "owner", "action": action},
                    "projects": [personal_of(cfg)],
                },
                _ASSISTANT,
            )
    assert areas.narrowed(store.read(), cfg) == []


def test_three_items_are_too_few_and_the_setting_turns_the_narrowing_off(tmp_path):
    ws, cfg, store = build(tmp_path, COCKPIT__STEWARD__AREAS__PROPOSE_AFTER="4")
    try:
        for text in ("Book the dentist", "Ask the dentist about the crown", "The dentist is closed on Fridays"):
            _item(store, cfg, "action", text)
        assert areas.narrowed(store.read(), cfg) == []
        _item(store, cfg, "action", "Pay the dentist")
        assert len(areas.narrowed(store.read(), cfg)) == 4
        off = ws.config(env={**ZONE_UTC, "COCKPIT__STEWARD__AREAS__PROPOSE_AFTER": "0"})
        assert areas.narrowed(store.read(), off) == []
    finally:
        store.close()


def test_an_item_already_in_an_area_or_finished_is_no_part_of_the_pattern(env):
    _, cfg, store = env
    ids = tree(store, cfg)
    for text in ("Book the dentist", "Ask the dentist about the crown", "The dentist is closed on Fridays"):
        _item(store, cfg, "action", text, project=ids["health"])
    done = _item(store, cfg, "action", "Pay the dentist")
    with store.transaction() as tx:
        cur = tx.get("action", done)
        tx.update("action", done, {"status": "done"}, _TEST, read_version=cur.version)
    assert areas.narrowed(store.read(), cfg) == []


def test_items_an_offer_already_holds_are_not_narrowed_to_again(env):
    _, cfg, store = env
    items = _four_dentist_items(store, cfg)
    offer_for(store, items)
    assert areas.narrowed(store.read(), cfg) == []


def test_an_offer_is_a_line_on_today_with_its_reason_and_every_item_as_a_name(env):
    ws, cfg, store = env
    items = _four_dentist_items(store, cfg)
    offer = offer_for(store, items, why="All four are about looking after your teeth.")
    (line,) = [x for x in today_queue.queue(ws, store, cfg, NOW) if x.kind == "area"]
    assert (line.text, line.subject, line.count, line.key) == ("Dentist", offer, 4, f"area:{offer}")
    assert line.reason == "All four are about looking after your teeth."
    assert len(line.names) == 4  # one for every item, so the screen shows them as rows


def test_the_person_may_name_the_area_and_a_name_already_a_project_is_refused(env):
    _, cfg, store = env
    offer = offer_for(store, _four_dentist_items(store, cfg))
    taken = store.read().get("project", personal_of(cfg)).data["name"]
    with pytest.raises(StoreError, match="already have something called"):
        areas.keep(store, cfg, offer, f"  {taken.upper()} ")
    kept = areas.keep(store, cfg, offer, "Teeth  and health")
    assert store.read().get("project", kept.project).data["name"] == "Teeth and health"


def test_keeping_the_offer_starts_the_area_and_files_the_items_and_taking_the_offer_corrects_nothing(env):
    _, cfg, store = env
    items = _four_dentist_items(store, cfg)
    offer = offer_for(store, items)
    kept = areas.keep(store, cfg, offer)
    view = store.read()
    area = view.get("project", kept.project)
    assert area.data["name"] == "Dentist" and area.data["area"] is True and area.data["parent"] == personal_of(cfg)
    for kind, record_id in zip(("action", "action", "fact", "question"), items, strict=True):
        data = view.get(kind, record_id).data
        assert (data.get("projects") or [data.get("project")]) == [kept.project]
    assert areas.offers(view, cfg) == []  # the offer is gone: the area exists
    assert view.get("area_offer", offer).data["status"] == "kept"
    # Taking the assistant's own offer as it stands corrects nothing: no correction, so no learning run for any item.
    assert [s for s in view.list("signal") if s.data["kind"] == "edited"] == []
    assert not [r for r in view.list("request") if learn.is_learning(r.data["task"])]


def test_an_offer_that_no_longer_stands_is_refused_in_plain_words(env):
    _, cfg, store = env
    with pytest.raises(StoreError, match="no longer stands"):
        areas.keep(store, cfg, "AREA-99")
    offer = offer_for(store, _four_dentist_items(store, cfg))
    areas.keep(store, cfg, offer)
    with pytest.raises(StoreError, match="no longer stands"):
        areas.keep(store, cfg, offer)


def test_an_offer_with_fewer_than_two_items_left_is_not_shown(env):
    _, cfg, store = env
    items = _four_dentist_items(store, cfg)
    offer_for(store, items)
    health = tree(store, cfg)["health"]
    for gone in items[:3]:
        kind = "action" if gone.startswith("ACT") else "fact"
        with store.transaction() as tx:
            cur = tx.get(kind, gone)
            tx.update(kind, gone, {"project": health}, _TEST, read_version=cur.version)
    assert areas.offers(store.read(), cfg) == []


def test_turning_an_offer_down_removes_its_line_for_good_never_offers_its_items_or_name_again_and_undo_restores_it(env):
    from engine import area_offers
    from engine.applier import undo

    ws, cfg, store = env
    items = _four_dentist_items(store, cfg)
    offer = offer_for(store, items)
    assert [x for x in today_queue.queue(ws, store, cfg, NOW) if x.kind == "area"]
    change = areas.dismiss(store, cfg, offer)
    assert store.read().get("area_offer", offer).data["status"] == "dismissed"
    said = [s for s in store.read().list("signal") if offer in s.data.get("refs", [])]
    assert [s.data["kind"] for s in said] == ["dismissed"], "the person's no is recorded once, and teaches nothing more"
    assert not [x for x in today_queue.queue(ws, store, cfg, NOW) if x.kind == "area"]
    # The items are never narrowed to again, and the name stays taken for any later reading.
    assert areas.narrowed(store.read(), cfg) == []
    assert "dentist" in area_offers._taken_names(store.read(), cfg)
    with pytest.raises(StoreError):
        areas.keep(store, cfg, offer)
    with pytest.raises(StoreError):
        areas.dismiss(store, cfg, offer)
    undo(store, change)
    assert store.read().get("area_offer", offer).data["status"] == "offered"
    assert [x for x in today_queue.queue(ws, store, cfg, NOW) if x.kind == "area"]


def test_undoing_both_changes_puts_everything_back(env):
    from engine.dispatcher import undo_changeset

    _, cfg, store = env
    items = _four_dentist_items(store, cfg)
    offer = offer_for(store, items)
    kept = areas.keep(store, cfg, offer)
    undo_changeset(store, kept.filed)
    undo_changeset(store, kept.started)
    view = store.read()
    assert view.get("project", kept.project) is None or view.get("project", kept.project).deleted
    assert view.get("action", items[0]).data["project"] == personal_of(cfg)
    assert view.get("area_offer", offer).data["status"] == "offered"


def test_a_word_is_matched_by_its_stem_but_shown_as_the_whole_word_the_items_wrote(env):
    """A word is matched by its stem ("swatches" and "swatch" meet at "swatche"), but the words shown are ones the items
    wrote, so Today never reads "swatche" (S-0347)."""
    _, cfg, store = env
    for text in (
        "Order the swatches for the curtains",
        "Compare the swatches by daylight",
        "Return the swatches to the shop",
        "Photograph the swatches",
    ):
        _item(store, cfg, "action", text)
    found = areas.narrowed(store.read(), cfg)
    assert {w for c in found for w in c.shared} == {"swatches"}
    # The same for a word whose plural changes its ending.
    for text in ("File the copies", "Check the copies", "Send the copies", "Count the copies"):
        _item(store, cfg, "action", text)
    assert {w for c in areas.narrowed(store.read(), cfg) for w in c.shared} == {"copies", "swatches"}


def test_a_private_network_account_and_an_unknown_program_both_count_as_leaving(tmp_path):
    from engine.config.schema import ProviderSettings

    ws, cfg = _with_accounts(tmp_path)
    store = Store(ws.db_path)
    try:
        cfg.ai.providers["lan"] = ProviderSettings(
            adapter=cfg.ai.providers["localbox"].adapter,
            base_url="http://192.168.1.20:8000/v1",
            models={"default": "m"},
            allowed_data=["open", "internal", "restricted"],
            content_levels=["private"],
        )
        cfg.ai.providers["prog"] = ProviderSettings(
            adapter=cfg.ai.providers["stub"].adapter,
            models={"default": "m"},
            allowed_data=["open", "internal", "restricted"],
            content_levels=["private"],
        )
        cfg.ai.tiers["routine"].fallback = ["lan/default", "prog/default"]
        private = make(store, "project", name="Health", area=True, parent=personal_of(cfg), content_levels=["private"])
        found = areas.reading(store.read(), cfg, private)
        by = {r.account: r.leaves for r in found.readers}
        assert by["localbox"] is False
        assert by["lan"] is True and by["prog"] is True
        assert found.state == "away"
    finally:
        store.close()


def test_an_account_whose_path_is_unknown_still_counts_as_leaving_and_is_marked_may_send(tmp_path):
    """Where the path is unknown the words say "may send", and the privacy guard is kept: such an account still counts
    as leaving for every check."""
    from engine import area_readers
    from engine.config.schema import ProviderSettings

    ws, cfg = _with_accounts(tmp_path)
    store = Store(ws.db_path)
    try:
        cfg.ai.providers["prog"] = ProviderSettings(
            adapter=cfg.ai.providers["stub"].adapter,
            models={"default": "m"},
            allowed_data=["open", "internal", "restricted"],
            content_levels=["private"],
        )
        cfg.ai.tiers["routine"].fallback = ["prog/default"]
        private = make(store, "project", name="Health", area=True, parent=personal_of(cfg), content_levels=["private"])
        readers = {r.account: r for r in areas.reading(store.read(), cfg, private).readers}
        assert readers["prog"].leaves is True and readers["prog"].unknown is True
        assert readers["localbox"].leaves is False and readers["localbox"].unknown is False
        choices = {c.account: c for c in area_readers.choices(store.read(), cfg, private)}
        assert choices["prog"].leaves is True and choices["prog"].unknown is True
    finally:
        store.close()


def _offers_one_by_one(view, cfg):
    """`areas.offers` as it was before it worked out the person's own items once: anew for every offer."""
    from engine import sides

    personal = sides.personal_project(view, cfg)
    names = {str(p.data["name"]).strip().lower() for p in view.list("project")}
    out = []
    for record in sorted(view.list("area_offer"), key=lambda r: r.id):
        d = record.data
        if d["status"] != "offered" or d["name"].strip().lower() in names:
            continue
        here = {i[1]: i for i in areas._own_items(view, cfg, personal)}
        standing = tuple(here[i["id"]] for i in d["items"] if i["id"] in here and here[i["id"]][0] == i["kind"])
        if len(standing) >= 2:
            out.append(areas.Offer(record.id, d["name"], d["why"], standing))
    return out


def _many_offers(store, cfg):
    """Offers of every sort: several that stand, one named like a project, one kept, one whose items moved away until
    one is left, and one with an item finished and another replaced by a newer fact."""
    health = tree(store, cfg)["health"]
    items = _four_dentist_items(store, cfg)
    for n in range(12):
        offer_for(store, items, name=f"Dentist {n}")
    offer_for(store, items, name="Garden")  # already a project's name: not shown
    kept = offer_for(store, items, name="Kept one")
    with store.transaction() as tx:
        cur = tx.get("area_offer", kept)
        tx.update("area_offer", kept, {"status": "kept"}, _TEST, read_version=cur.version)
    few = [_item(store, cfg, "action", f"Call the plumber, part {n}") for n in range(3)]
    offer_for(store, few, name="Plumbing")
    for gone in few[:2]:
        with store.transaction() as tx:
            cur = tx.get("action", gone)
            tx.update("action", gone, {"project": health}, _TEST, read_version=cur.version)
    mixed = [_item(store, cfg, "action", f"Renew the passport, step {n}") for n in range(3)]
    old_fact = _item(store, cfg, "fact", "The passport office opens at nine")
    offer_for(store, [*mixed, old_fact], name="Passport")
    with store.transaction() as tx:
        cur = tx.get("action", mixed[0])
        tx.update("action", mixed[0], {"status": "done"}, _TEST, read_version=cur.version)
    made_by_the_assistant(
        store, "fact", text="The passport office opens at ten", project=personal_of(cfg), supersedes=old_fact
    )


def test_offers_work_out_the_persons_own_items_once_however_many_offers_wait_and_show_the_same(env, monkeypatch):
    _, cfg, store = env
    built = []
    real = areas._own_items
    monkeypatch.setattr(areas, "_own_items", lambda *a: built.append(1) or real(*a))
    # No offer waits: the items are never worked out.
    offer_for(store, _four_dentist_items(store, cfg), name="Garden")
    tree(store, cfg)
    assert areas.offers(store.read(), cfg) == []
    assert built == []
    _many_offers(store, cfg)
    view = store.read()
    expected = _offers_one_by_one(view, cfg)
    built.clear()
    shown = areas.offers(view, cfg)
    assert len(built) == 1
    assert shown == expected  # every offer, in order, with the same items standing and the same left out
    names = [o.name for o in shown]
    assert sorted(n for n in names if n.startswith("Dentist")) == sorted(f"Dentist {n}" for n in range(12))
    assert "Garden" not in names and "Kept one" not in names and "Plumbing" not in names
    passport = next(o for o in shown if o.name == "Passport")
    assert [i[3] for i in passport.items] == [f"Renew the passport, step {n}" for n in (1, 2)]


def test_each_fact_is_parsed_once_however_many_offers_wait(env, monkeypatch):
    _, cfg, store = env
    import engine.storage.store as store_module

    items = _four_dentist_items(store, cfg)
    offer_for(store, items, name="Dentist")
    parsed = []
    real = store_module._stored
    monkeypatch.setattr(store_module, "_stored", lambda row: parsed.append(row["kind"]) or real(row))
    areas.offers(store.read(), cfg)
    with_one = parsed.count("fact")
    for n in range(10):
        offer_for(store, items, name=f"Dentist {n}")
    parsed.clear()
    areas.offers(store.read(), cfg)
    with_eleven = parsed.count("fact")
    with store.transaction() as tx:
        facts = len(tx.list("fact", include_deleted=True))
    assert with_eleven == with_one == facts


def test_a_filing_that_fails_leaves_no_empty_area_and_the_offer_stands_to_be_tried_again(env, monkeypatch):
    from engine import applier

    _, cfg, store = env
    items = _four_dentist_items(store, cfg)
    offer = offer_for(store, items)
    real = applier.apply_as_person
    calls: list[str] = []

    def second_fails(*args, **kwargs):
        calls.append(args[3])
        if len(calls) == 2:
            raise StoreError("Something changed while you were choosing.")
        return real(*args, **kwargs)

    monkeypatch.setattr(applier, "apply_as_person", second_fails)
    with pytest.raises(StoreError, match="Something changed"):
        areas.keep(store, cfg, offer)
    monkeypatch.undo()
    view = store.read()
    assert not [p for p in view.list("project") if p.data["name"] == "Dentist" and not p.deleted]
    assert areas.find(view, cfg, offer) is not None
    assert view.get("area_offer", offer).data["status"] == "offered"
    assert view.get("action", items[0]).data["project"] == personal_of(cfg)
    kept = areas.keep(store, cfg, offer)  # and it can be tried again
    assert store.read().get("project", kept.project).data["name"] == "Dentist"
