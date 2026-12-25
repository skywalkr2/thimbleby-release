"""Which AI accounts may read an area (design 6.32, S4): the picker on an area's page is content levels seen from the
accounts. Ticking an account makes it take the area's own level and unticking one makes it stop; an area everyone reads
needs no level, and a level the project above carries is never changed. A level made for an area is closed to every
account that wasn't ticked, and each choice is one account and one change with its own Undo (S-2415).
Built on the areas tests' workspace: a local
server that takes the private level, a hosted service and a stand-in that take the other."""

from __future__ import annotations

import threading

import pytest
import yaml
from fastapi.testclient import TestClient

from api.app import create_app
from engine import area_readers, areas
from engine.ai.router import accounts
from engine.config import load_config
from engine.storage import Store
from tests.test_areas import _with_accounts, make, personal_of

TOKEN = "readers-token"


@pytest.fixture
def world(tmp_path):
    ws, cfg = _with_accounts(tmp_path)
    store = Store(ws.db_path)
    yield ws, cfg, store
    store.close()


def new_area(store, cfg, name="Health", **more) -> str:
    return make(store, "project", name=name, area=True, parent=personal_of(cfg), **more)


def refs_for(cfg, area_id, store) -> list[str]:
    """What routing offers a request about the area: the accounts that take its levels."""
    return [r.partition("/")[0] for r in accounts(cfg, "internal", frozenset(areas.levels_of(store.read(), area_id)))]


def without_a_list(ws, name="stub"):
    """An account as setup saves one: it names no levels, so it takes every one but those made for an area."""
    path = ws.config_dir / "ai.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["providers"][name].pop("content_levels", None)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return ws.config(env={})


def test_an_area_with_no_level_of_its_own_is_read_by_every_account_and_each_can_be_ticked(world):
    _, cfg, store = world
    area = new_area(store, cfg)
    found = area_readers.choices(store.read(), cfg, area)
    assert [(c.account, c.reads, c.locked) for c in found] == [
        ("localbox", True, None),
        ("hosted", True, None),
        ("stub", True, None),
    ]
    assert area_readers.plan(store.read(), cfg, area, "hosted", True).changes is False


def test_leaving_an_account_out_gives_the_area_a_level_of_its_own_that_the_others_keep_taking(world):
    _, cfg, store = world
    area = new_area(store, cfg, name="Health & fitness")
    made = area_readers.plan(store.read(), cfg, area, "hosted", False)
    assert made.new_level == ("area-health-fitness", "Health & fitness")
    assert made.project_levels == ["area-health-fitness"]
    # everyone who read it and wasn't unticked takes the level; the one left out lists its own, so it already doesn't
    assert made.provider_levels == {
        "stub": ["other", "area-health-fitness"],
        "localbox": ["private", "area-health-fitness"],
    }


def test_an_account_with_no_list_is_written_a_list_only_when_it_goes_on_reading(world):
    ws, _, store = world
    cfg = without_a_list(ws)
    area = new_area(store, cfg)
    # Left out: a level made for an area is closed to it with no list, so nothing about it changes.
    assert "stub" not in area_readers.plan(store.read(), cfg, area, "stub", False).provider_levels
    # Still reading: its list says every level it took and this one.
    made = area_readers.plan(store.read(), cfg, area, "hosted", False)
    assert sorted(made.provider_levels["stub"]) == [made.level, "other", "private"]


def test_an_account_a_level_above_the_area_keeps_out_is_locked_and_cannot_be_ticked(world):
    _, cfg, store = world
    personal = personal_of(cfg)
    with store.transaction() as tx:
        cur = tx.get("project", personal)
        from tests.test_areas import _TEST

        tx.update("project", personal, {"content_levels": ["private"]}, _TEST, read_version=cur.version)
    area = new_area(store, cfg)
    found = {c.account: (c.reads, c.locked) for c in area_readers.choices(store.read(), cfg, area)}
    assert found == {"stub": (False, "parent"), "localbox": (True, None), "hosted": (False, "parent")}
    with pytest.raises(ValueError, match="keeps it out"):
        area_readers.plan(store.read(), cfg, area, "hosted", True)
    with pytest.raises(ValueError, match="isn't an account"):
        area_readers.plan(store.read(), cfg, area, "nobody", True)


@pytest.fixture
def api(world):
    ws, cfg, store = world
    store.close()
    app = create_app(ws, cfg, TOKEN, ui_dist=ws.root / "no-ui")
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        client.ws, client.cfg, client.store = ws, cfg, app.state.store
        yield client


def knows(client, area):
    return client.get(f"/api/projects/{area}/knows").json()["reading"]


def pick(client, area, account, may_read):
    return client.post(f"/api/projects/{area}/readers", json={"account": account, "may_read": may_read})


def reads(client, area) -> dict[str, bool]:
    return {c["account"]: c["reads"] for c in knows(client, area)["choices"]}


def changes_about_readers(client) -> list:
    return [cs for cs in client.store.read().list("changeset") if area_readers.is_choice(cs)]


def undo(client, changeset):
    return client.post(f"/api/changesets/{changeset}/undo", json={})


def add_account(client, name="added"):
    """A second hosted service, as setup saves one: no list of levels, and a backup for the everyday work."""
    path = client.ws.config_dir / "ai.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["providers"][name] = {k: v for k, v in data["providers"]["hosted"].items() if k != "content_levels"}
    model = next(iter(data["providers"]["hosted"].get("models") or {"any": "any"}))
    for tier in data["tiers"].values():
        tier["fallback"] = [*(tier.get("fallback") or []), f"{name}/{model}"]
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def test_the_page_picks_an_account_and_the_choice_is_saved_as_content_levels_with_the_area_edited(api):
    area = new_area(api.store, api.cfg, name="Health")
    assert reads(api, area) == {"stub": True, "localbox": True, "hosted": True}
    pick(api, area, "stub", False)
    picked = pick(api, area, "hosted", False)
    assert picked.status_code == 200, picked.text
    reading = picked.json()
    assert reading["state"] == "local" and [r["account"] for r in reading["readers"]] == ["localbox"]
    assert {c["account"]: c["reads"] for c in reading["choices"]} == {"stub": False, "localbox": True, "hosted": False}
    assert reading["levels"] == ["area-health"]
    # the settings files and the area's record say it, and routing offers only that account
    saved = load_config(api.ws.config_dir, env={})
    assert saved.ai.content_levels["area-health"] == "Health"
    assert saved.ai.providers["localbox"].content_levels == ["private", "area-health"]
    assert api.store.read().get("project", area).data["content_levels"] == ["area-health"]
    assert refs_for(saved, area, api.store) == ["localbox"]
    # the page reads the same afterwards
    assert knows(api, area) == reading


def test_an_account_added_later_reads_no_area_until_it_is_ticked(api):
    area = new_area(api.store, api.cfg, name="Health")
    pick(api, area, "stub", False)
    pick(api, area, "hosted", False)
    add_account(api)
    assert reads(api, area) == {"stub": False, "localbox": True, "hosted": False, "added": False}
    assert refs_for(load_config(api.ws.config_dir, env={}), area, api.store) == ["localbox"]
    pick(api, area, "added", True)
    assert reads(api, area)["added"] is True
    # what no area's level is on is taken as before
    taken = accounts(load_config(api.ws.config_dir, env={}), "internal", frozenset({"other"}))
    assert "added" in [r.partition("/")[0] for r in taken]


def test_what_is_in_a_project_inside_the_area_goes_only_to_the_accounts_the_area_has(api):
    from engine.dispatcher import content_levels

    area = new_area(api.store, api.cfg, name="Health")
    inside = make(api.store, "project", name="Spring checkup", parent=area)
    todo = make(
        api.store, "action", text="Book the checkup", project=inside, owners=[{"person": api.cfg.workspace.user.person}]
    )
    pick(api, area, "hosted", False)
    for about in ({"kind": "action", "id": todo}, {"kind": "project", "id": inside}):
        assert content_levels(api.store, {"about": about}) == {"area-health"}


def test_two_presses_from_a_page_drawn_before_either_was_saved_both_hold(api):
    """Each says one account, so the second never lets the first back in, whatever its page showed."""
    area = new_area(api.store, api.cfg, name="Health")
    done = []
    threads = [
        threading.Thread(target=lambda a=account: done.append(pick(api, area, a, False).status_code))
        for account in ("hosted", "stub")
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert done == [200, 200]
    assert reads(api, area) == {"stub": False, "localbox": True, "hosted": False}
    assert len(changes_about_readers(api)) == 2


def test_each_choice_is_a_change_of_its_own_whose_undo_gives_back_only_its_account(api):
    area = new_area(api.store, api.cfg, name="Health")
    pick(api, area, "hosted", False)
    pick(api, area, "stub", False)
    first, second = changes_about_readers(api)
    assert "Health" in first.data["summary"] and "Health" in second.data["summary"]

    undone = undo(api, first.id).json()
    assert undone["restored"] == [0] and undone["skipped"] == []
    assert reads(api, area) == {"stub": False, "localbox": True, "hosted": True}, "the later choice holds"
    assert api.store.read().get("project", area).data["content_levels"] == ["area-health"]
    undo(api, second.id)
    assert reads(api, area) == {"stub": True, "localbox": True, "hosted": True}


def test_undo_of_a_choice_changed_since_is_left_with_why(api):
    area = new_area(api.store, api.cfg, name="Health")
    pick(api, area, "hosted", False)
    pick(api, area, "hosted", True)
    first, _ = changes_about_readers(api)
    report = undo(api, first.id).json()
    assert report["restored"] == [] and "changed since" in report["skipped"][0]["reason"]
    assert reads(api, area)["hosted"] is True


@pytest.mark.parametrize("restarted", [False, True])
def test_undo_of_an_older_choice_changes_nothing_while_a_later_one_about_the_account_stands(api, restarted):
    """Unticked, ticked, unticked again: the account reads nothing, as after the first choice, but the latest choice is
    what the person said, so taking back the first one never opens the area."""
    area = new_area(api.store, api.cfg, name="Health")
    for may_read in (False, True, False):
        pick(api, area, "hosted", may_read)
    pick(api, area, "stub", False)
    first, second, third, _ = changes_about_readers(api)
    if restarted:
        app = create_app(api.ws, api.ws.config(env={}), TOKEN, ui_dist=api.ws.root / "no-ui")
        with TestClient(app, headers=api.headers) as again:
            again.ws, again.store = api.ws, app.state.worker.store
            report, now = undo(again, first.id).json(), reads(again, area)
    else:
        report, now = undo(api, first.id).json(), reads(api, area)
    assert report["restored"] == [] and "changed since" in report["skipped"][0]["reason"]
    assert now["hosted"] is False
    # Taken back from the latest, each choice gives back what stood before it.
    assert undo(api, third.id).json()["restored"] == [0] and reads(api, area)["hosted"] is True
    assert undo(api, second.id).json()["restored"] == [0] and reads(api, area)["hosted"] is False
    assert undo(api, first.id).json()["restored"] == [0] and reads(api, area)["hosted"] is True


def levels_named(api, account) -> list[str] | None:
    return load_config(api.ws.config_dir, env={}).ai.providers[account].content_levels


def test_unticking_an_account_leaves_the_levels_the_person_listed_by_hand(api):
    """The person's list names every level there is today: a level defined later is still not one of them."""
    path = api.ws.config_dir / "ai.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["providers"]["stub"]["content_levels"] = ["private", "other"]
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    area = new_area(api.store, api.cfg, name="Health")
    pick(api, area, "hosted", False)
    assert levels_named(api, "stub") == ["private", "other", "area-health"]
    pick(api, area, "stub", False)
    assert levels_named(api, "stub") == ["private", "other"]


def test_an_account_that_had_no_list_goes_back_to_none_and_one_changed_by_hand_since_does_not(api):
    without_a_list(api.ws)
    area = new_area(api.store, api.cfg, name="Health")
    pick(api, area, "hosted", False)
    assert "area-health" in levels_named(api, "stub")
    pick(api, area, "stub", False)
    assert levels_named(api, "stub") is None
    pick(api, area, "stub", True)
    path = api.ws.config_dir / "ai.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["providers"]["stub"]["content_levels"] = ["area-health", "other", "private"]  # written again by hand
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    pick(api, area, "stub", False)
    assert levels_named(api, "stub") == ["other", "private"]


def test_undo_of_the_change_an_earlier_version_made_never_takes_the_areas_level_away(api):
    """That version recorded only the first choice, as an edit of the area's levels: undoing it opened the area to
    every account, those left out later among them."""
    from engine.applier import apply_as_person

    area = new_area(api.store, api.cfg, name="Health")
    pick(api, area, "hosted", False)
    levels = api.store.read().get("project", area)
    with api.store.transaction() as tx:
        from tests.test_areas import _TEST

        bare = tx.update("project", area, {"content_levels": []}, _TEST, read_version=levels.version)
    op = {
        "op": "record.edit",
        "record": {"kind": "project", "id": area},
        "fields": {"content_levels": ["area-health"]},
        "read_version": bare.version,
    }
    old = apply_as_person(api.store, api.cfg, [op], "Chose who may read an area")
    report = undo(api, old).json()
    assert report["restored"] == [] and "area's own page" in report["skipped"][0]["reason"]
    assert reads(api, area)["hosted"] is False


def test_an_area_that_shares_its_level_gets_its_own_before_its_accounts_change(api):
    health = new_area(api.store, api.cfg, name="Health")
    pick(api, health, "hosted", False)
    pick(api, health, "stub", False)
    money = new_area(api.store, api.cfg, name="Money", content_levels=["area-health"])
    assert reads(api, money) == {"stub": False, "localbox": True, "hosted": False}

    pick(api, health, "hosted", True)
    assert reads(api, health) == {"stub": False, "localbox": True, "hosted": True}
    assert reads(api, money) == {"stub": False, "localbox": True, "hosted": False}, "Money was never ticked"
    assert api.store.read().get("project", health).data["content_levels"] == ["area-health-2"]


def test_ticking_an_account_never_gives_it_a_level_the_person_defined_for_other_things(api):
    area = new_area(api.store, api.cfg, name="Health", content_levels=["private"])
    other = make(api.store, "project", name="Spring trip", content_levels=["private"], parent=personal_of(api.cfg))
    assert reads(api, area) == {"stub": False, "localbox": True, "hosted": False}
    pick(api, area, "hosted", True)
    assert reads(api, area) == {"stub": False, "localbox": True, "hosted": True}
    saved = load_config(api.ws.config_dir, env={})
    assert refs_for(saved, other, api.store) == ["localbox"]


def test_ticking_an_account_back_leaves_the_area_its_level_and_asking_for_what_is_so_changes_nothing(api):
    area = new_area(api.store, api.cfg, name="Health")
    pick(api, area, "hosted", False)
    back = pick(api, area, "hosted", True).json()
    assert {c["account"]: c["reads"] for c in back["choices"]} == {"stub": True, "localbox": True, "hosted": True}
    assert back["state"] == "away"
    before = len(api.store.read().list("setting_change")), len(changes_about_readers(api))
    assert pick(api, area, "hosted", True).status_code == 200
    assert (len(api.store.read().list("setting_change")), len(changes_about_readers(api))) == before


def test_a_choice_that_cannot_be_recorded_leaves_the_settings_as_they_were(api, monkeypatch):
    from engine.storage import StoreError

    area = new_area(api.store, api.cfg, name="Health")

    def refuse(*_, **__):
        raise StoreError("the change couldn't be saved")

    monkeypatch.setattr(area_readers, "apply_as_person", refuse)
    assert pick(api, area, "hosted", False).status_code == 409
    assert reads(api, area) == {"stub": True, "localbox": True, "hosted": True}
    saved = load_config(api.ws.config_dir, env={})
    assert saved.ai.providers["localbox"].content_levels == ["private"]


def test_the_choice_is_refused_for_what_is_not_an_area_an_unknown_account_or_one_kept_out_above(api):
    plain = make(api.store, "project", name="Spring trip", parent=personal_of(api.cfg))
    refused = pick(api, plain, "localbox", False)
    assert refused.status_code == 409 and "area" in refused.json()["detail"]
    assert pick(api, "PRJ-999", "localbox", False).status_code == 404
    area = new_area(api.store, api.cfg)
    assert pick(api, area, "nobody", True).status_code == 409
    old = api.post(f"/api/projects/{area}/readers", json={"accounts": ["localbox"]})
    assert old.status_code == 422, "a page from before sends the whole list: it is refused, never half read"
    # nobody may read it: the page says so
    for account in ("stub", "localbox", "hosted"):
        none = pick(api, area, account, False).json()
    assert none["state"] == "none" and none["readers"] == []


# ---- choices an earlier version saved --------------------------------------------------------------------------


def earlier(world, *, added_before):
    """An area limited by an earlier version while `stub`, with no list, was left ticked, and when `stub` was added."""
    ws, _, store = world
    cfg = without_a_list(ws)
    area = new_area(store, cfg, name="Health", content_levels=["area-health"])
    path = ws.config_dir / "ai.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    was = dict(data["content_levels"])
    data["content_levels"]["area-health"] = "Health"
    data["providers"]["localbox"]["content_levels"] = ["private", "area-health"]
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    from tests.test_areas import _TEST

    with store.transaction() as tx:
        rows = [
            ("ai.content_levels", was, data["content_levels"], "2026-11-10T09:00:00+00:00"),
            (
                "ai.providers.stub",
                None,
                {"adapter": "stub"},
                "2026-11-01T09:00:00+00:00" if added_before else "2026-11-20T09:00:00+00:00",
            ),
        ]
        for key, before, after, at in rows:
            tx.create("setting_change", {"key": key, "before": before, "after": after, "at": at}, _TEST)
    return ws, store, area, lambda: ws.config(env={})


def test_an_account_never_ticked_is_closed_once_and_what_changed_says_so_with_an_undo_that_ticks_it(world):
    ws, store, area, current = earlier(world, added_before=False)
    change = area_readers.settle_earlier(ws, store, current, env={})
    found = store.read().get("changeset", change)
    assert "Health" in found.data["summary"] and "never ticked" in found.data["summary"]
    assert [(o["op"]["account"], o["op"]["may_read"], o["status"]) for o in found.data["ops"]] == [
        ("stub", False, "applied")
    ]
    assert refs_for(current(), area, store) == ["localbox"]
    assert area_readers.settle_earlier(ws, store, current, env={}) is None, "said once"

    assert area_readers.take_back(ws, store, current, change, env={}).restored == [0]
    assert refs_for(current(), area, store) == ["localbox", "stub"]


def test_an_account_left_ticked_when_the_level_was_made_goes_on_reading_the_area(world):
    ws, store, area, current = earlier(world, added_before=True)
    assert area_readers.settle_earlier(ws, store, current, env={}) is None
    assert refs_for(current(), area, store) == ["localbox", "stub"]
    assert "area-health" in current().ai.providers["stub"].content_levels


def test_a_project_that_is_not_an_area_has_no_picker(api):
    plain = make(api.store, "project", name="Spring trip", parent=personal_of(api.cfg))
    assert knows(api, plain)["choices"] == []
