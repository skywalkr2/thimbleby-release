"""The new-start walkthrough (design 7.8): the server keeps where it stands (the screen the person is on, closed,
finished). It opens by itself while the person is partway through it (never after Finish later, its last button, or once
every step is done or skipped: what is left waits on Today's setup line), and resumes at the kept screen. The setup
steps it is a view of are grouped by screen: an add-on that reads mail or a calendar has its sign-in and steps under
mail and calendar, and the optional extras never count toward finishing."""

from __future__ import annotations

import yaml
from fastapi.testclient import TestClient

from api.app import create_app
from engine import setup, sides
from engine.connectors import reads
from engine.names import People
from engine.packs import summary
from engine.storage import WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records
from tests.test_many_sides import THIRD_NAME, a_watched_source
from tests.test_sides import BUSINESS_NAME, OTHER_BUSINESS_NAME, new_op
from tests.test_sign_in import signing as signing  # noqa: F401 - the fixture
from tests.test_sign_in_sources import _app, _with_sources, sign_in

TOKEN = "t"
_PM = WriteContext(actor="pm", trust="trusted", op="test.walkthrough")
#: The steps that count, in the order a person meets them.
COUNTED = ("workspace", "work", "ai", "mail", "backup", "people")


def _fresh(tmp_path):
    """A workspace as `cockpit init` makes it with no template, and the app on it."""
    ws = init_workspace(tmp_path / "ws", git=False)
    return ws, _open(ws)


def _open(ws):
    """The app on a workspace, started again from its files as a restart does."""
    cfg = ws.config(env={})
    c = TestClient(create_app(ws, cfg, TOKEN, start_worker=False, ui_dist=ws.root / "no-ui"))
    c.headers["Authorization"] = f"Bearer {TOKEN}"
    return c


def _view(c):
    return c.get("/api/setup").json()


def _steps(c):
    return {s["id"]: s for s in _view(c)["steps"]}


def test_the_walkthrough_opens_by_itself_on_a_new_workspace_on_welcome(tmp_path):
    _, c = _fresh(tmp_path)
    walk = _view(c)["walkthrough"]
    assert walk == {"open": True, "step": "welcome", "closed": False, "finished": False}


def test_welcome_is_shown_once_pressing_start_keeps_the_next_screen_for_a_resume(tmp_path):
    ws, c = _fresh(tmp_path)
    assert c.post("/api/setup/walkthrough", json={"step": "welcome"}).json()["step"] == "welcome"
    assert c.post("/api/setup/walkthrough", json={"step": "you"}).json()["step"] == "you"
    assert _view(_open(ws))["walkthrough"]["step"] == "you"  # after a restart: not Welcome again


def test_the_screen_the_person_is_on_is_kept_and_is_where_it_resumes_after_a_restart(tmp_path):
    ws, c = _fresh(tmp_path)
    assert c.post("/api/setup/walkthrough", json={"step": "mail"}).json()["step"] == "mail"
    again = _open(ws)  # the app started again from the same workspace
    walk = _view(again)["walkthrough"]
    assert walk["open"] and walk["step"] == "mail" and not walk["closed"]


def test_finish_later_keeps_its_screen_and_it_stays_closed_on_every_later_visit_whatever_is_missing(tmp_path):
    ws, c = _fresh(tmp_path)
    c.post("/api/setup/walkthrough", json={"step": "ai"})
    closed = c.post("/api/setup/walkthrough", json={"closed": True}).json()
    assert closed["closed"] and closed["step"] == "ai"
    for _ in range(3):  # the next visits, after a restart each: neither the name nor an AI account is set
        again = _view(_open(ws))
        assert not again["walkthrough"]["open"] and again["walkthrough"]["closed"]
    assert not again["finished"]  # Today's setup line still has work to show


def _found(named=True):
    """Setup steps as the walkthrough sees them: You done or not, People not done."""
    return [setup.Step(i, d, False, group=i, counted=True) for i, d in {"workspace": named, "people": False}.items()]


def test_it_opens_by_itself_only_while_the_person_is_partway_through_it(tmp_path):
    """The person's path: a new start opens it; leaving it by closing the window resumes it; Finish later, the last
    button and having done or skipped every step each end it, with the name and an AI account still missing."""
    ws, c = _fresh(tmp_path)
    from types import SimpleNamespace

    cfg = SimpleNamespace(workspace=SimpleNamespace(demo=False))
    assert setup.walkthrough(ws, cfg, _found()).open  # a new start
    c.post("/api/setup/walkthrough", json={"step": "people"})  # it was shown, then the window was closed
    assert setup.walkthrough(ws, cfg, _found()).open  # the next visit resumes it
    assert setup.walkthrough(ws, cfg, _found(named=False)).open
    done = [setup.Step(i, True, False, group=i, counted=True) for i in ("workspace", "people")]
    assert not setup.walkthrough(ws, cfg, done).open  # every step that counts is done
    c.post("/api/setup/walkthrough", json={"closed": True})
    assert not setup.walkthrough(ws, cfg, _found()).open
    assert not setup.walkthrough(ws, cfg, _found(named=False)).open
    c.post("/api/setup/walkthrough", json={"closed": False, "finished": True})
    assert not setup.walkthrough(ws, cfg, _found(named=False)).open


def test_a_screen_not_reached_is_known_only_partway_through_it(tmp_path):
    ws, c = _fresh(tmp_path)
    assert not setup.not_reached(ws, "backup")  # never shown
    c.post("/api/setup/walkthrough", json={"step": "ai"})
    assert setup.not_reached(ws, "backup") and setup.not_reached(ws, "mail") and not setup.not_reached(ws, "ai")
    c.post("/api/setup/walkthrough", json={"step": "backup"})
    assert not setup.not_reached(ws, "backup")
    c.post("/api/setup/walkthrough", json={"step": "you"})
    c.post("/api/setup/walkthrough", json={"closed": True})
    assert not setup.not_reached(ws, "backup")


def test_an_unknown_screen_is_refused_and_nothing_is_kept(tmp_path):
    _, c = _fresh(tmp_path)
    assert c.post("/api/setup/walkthrough", json={"step": "nowhere"}).status_code == 422
    assert _view(c)["walkthrough"]["step"] == "welcome"


def test_the_sandbox_workspaces_do_not_open_it_by_themselves(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    assert not _view(_open(ws))["walkthrough"]["open"]


def test_the_first_screen_waits_for_setup_only_while_the_walkthrough_may_open(tmp_path):
    """The runtime config says whether the walkthrough may still open, so a new workspace's first screen waits for setup
    and is the welcome, and a workspace whose walkthrough was closed or finished, or a sandbox, draws Today at once."""
    ws, c = _fresh(tmp_path)
    assert c.get("/api/runtime-config").json()["walkthrough_may_open"] is True
    c.post("/api/setup/walkthrough", json={"closed": True})
    assert _open(ws).get("/api/runtime-config").json()["walkthrough_may_open"] is False
    c.post("/api/setup/walkthrough", json={"closed": False})
    assert c.get("/api/runtime-config").json()["walkthrough_may_open"] is True
    c.post("/api/setup/walkthrough", json={"finished": True})
    assert c.get("/api/runtime-config").json()["walkthrough_may_open"] is False
    sandbox = init_workspace(tmp_path / "sandbox", template=DEMO_B, git=False)
    assert _open(sandbox).get("/api/runtime-config").json()["walkthrough_may_open"] is False


def test_skipping_every_step_and_going_to_today_stays_on_today_across_reloads(tmp_path):
    """The person's path: they skip everything (the name and the AI account too), press Go to Today, and the app is
    loaded again three times. Setup never reopens by itself; Today's setup line is where it waits."""
    ws, c = _fresh(tmp_path)
    for step in COUNTED:
        c.post(f"/api/setup/{step}/skip")
    assert _view(c)["finished"] and not _view(c)["walkthrough"]["open"]  # every step is settled
    c.post("/api/setup/walkthrough", json={"finished": True})
    for _ in range(3):
        view = _view(_open(ws))
        assert not view["walkthrough"]["open"] and view["walkthrough"]["finished"]


def test_the_screen_to_open_at_is_the_first_with_something_left_when_none_was_kept(tmp_path):
    ws, c = _fresh(tmp_path)
    for step in ("workspace", "work", "ai"):
        c.post(f"/api/setup/{step}/skip")
    assert _view(c)["walkthrough"]["step"] == "mail"


def test_a_kept_screen_that_is_no_longer_listed_is_skipped_and_the_workspace_opens_cleanly(tmp_path):
    """A workspace set up before the first-result screen was removed has its id kept: it is read as no screen kept,
    so the walkthrough opens at the first screen with something left, and the old id leaves no step behind."""
    ws, c = _fresh(tmp_path)
    for step in ("workspace", "work", "ai", "mail"):
        c.post(f"/api/setup/{step}/skip")
    state = setup._state(ws)
    state["walkthrough"] = {"step": "promises", "started": True, "promises_done": True}
    state["skipped"] = [*state["skipped"], "promises"]
    setup._save_state(ws, state)
    view = _view(_open(ws))
    assert view["walkthrough"]["step"] == "backup" and view["walkthrough"]["open"]
    assert "promises" not in {s["id"] for s in view["steps"]}
    assert c.post("/api/setup/walkthrough", json={"step": "promises"}).status_code in (400, 404, 409, 422)


def test_steps_belong_to_a_screen_and_six_of_them_count_in_the_order_the_person_meets_them(tmp_path):
    _, c = _fresh(tmp_path)
    steps = _steps(c)
    on = {s: (steps[s]["group"], steps[s]["counted"]) for s in setup.CORE_STEPS}
    assert on == {
        "workspace": ("you", True),
        "work": ("work", True),
        "ai": ("ai", True),
        "mail": ("mail", True),
        "backup": ("backup", True),
        "people": ("people", True),
        "template": ("done", False),
        "first_note": ("done", False),
        "addons": ("done", False),
    }


def test_finishing_does_not_need_the_optional_extras(tmp_path):
    _, c = _fresh(tmp_path)
    assert not _view(c)["finished"]
    for step in COUNTED:
        c.post(f"/api/setup/{step}/skip")
    view = _view(c)
    # The extras stay undone, the add-ons one too: with nothing installed it isn't offered, and never reads as done.
    extras = [s for s in view["steps"] if s["group"] == "done"]
    assert view["finished"] and extras and not any(s["done"] or s["skipped"] for s in extras)


def test_mail_counts_as_set_up_when_a_mail_or_calendar_source_is_read(tmp_path):
    ws, c = _fresh(tmp_path)
    assert not _steps(c)["mail"]["done"]
    path = ws.config_dir / "watch.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    config["sources"] = [
        {
            "id": "mine",
            "label": "My mail",
            "connector": "mailbox",
            "settings": {"host": "mail.example.com", "user": "me@example.com", "password": "env:MAIL_PASSWORD"},
        }
    ]
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    assert _steps(_open(ws))["mail"]["done"]


def test_what_a_connector_reads_comes_from_its_name():
    assert reads("mailbox") == ["mail"] and reads("calendar") == ["calendar"]
    assert reads("p18/inbox") == ["mail"] and reads("google/mail") == ["mail"] and reads("x/calendar") == ["calendar"]
    assert reads("folder") == [] and reads("feed") == [] and reads("p18/goals") == []
    provides = {"connectors": ["p18/mail", "p18/calendar", "p18/files"], "sign_ins": ["p18/account"]}
    assert summary(provides, {})["reads"] == ["mail", "calendar"]
    assert summary({"connectors": ["p18/files"]}, {})["reads"] == []


def test_a_sign_in_of_an_add_on_that_reads_mail_is_under_mail_and_calendar_and_is_not_counted(signing):  # noqa: F811
    ws, cfg, store, _ = signing
    store.close()
    _with_sources(ws)
    c, api = _app(ws, cfg)
    found = next(s for s in c.get(f"{api}/setup").json()["steps"] if s["sign_in"] == "p18/service")
    assert found["group"] == "mail" and not found["counted"] and not found["done"]
    assert not {s["id"]: s for s in c.get(f"{api}/setup").json()["steps"]}["mail"]["done"]
    sign_in(c, api)
    steps = {s["id"]: s for s in c.get(f"{api}/setup").json()["steps"]}
    assert steps["p18/service"]["done"] and steps["mail"]["done"]


def test_a_sign_in_of_an_add_on_that_reads_no_mail_is_an_optional_extra(signing):  # noqa: F811
    ws, cfg, store, _ = signing
    found = next(s for s in setup.steps(ws, cfg, store) if s.sign_in == "p18/service")
    assert found.group == "done" and not found.counted
    assert not {s.id: s for s in setup.steps(ws, cfg, store)}["mail"].done


def test_the_add_ons_that_come_with_the_app_are_not_listed_to_turn_on_and_not_on_the_add_ons_screen_while_off(tmp_path):
    """The person's path: a new workspace never asks about the app's own samples and kits, and the Add-ons screen only
    shows them once turned on, or in a sandbox workspace."""
    from engine.plugin_manifest import shipped_plugins

    ws, c = _fresh(tmp_path)
    shipped = shipped_plugins()
    assert shipped and not shipped & set(setup.addons_off(ws, ws.config(env={})))
    listed = {p["name"] for p in c.get("/api/packs").json()["installed"]}
    assert not shipped & listed
    sandbox = init_workspace(tmp_path / "sandbox", template=DEMO_B, git=False)
    assert shipped <= {p["name"] for p in _open(sandbox).get("/api/packs").json()["installed"]}


# ---- the work question: Just me, or Me and my work ---------------------------------------------------------------


def test_the_screens_run_in_the_one_order_the_design_gives():
    assert setup.WALKTHROUGH_STEPS == ("welcome", "you", "work", "ai", "mail", "reading", "people", "backup", "done")


def test_the_work_question_is_a_counted_step_that_reads_as_skipped_when_left_for_later(tmp_path):
    _, c = _fresh(tmp_path)
    assert _steps(c)["work"]["done"] is False and _steps(c)["work"]["counted"] is True
    assert c.get("/api/setup/business").json()["chosen"] is None
    for step in COUNTED:
        c.post(f"/api/setup/{step}/skip")
    work = _steps(c)["work"]
    assert work["skipped"] and not work["done"], "I'll do this later is Skipped, never Done"
    assert _view(c)["finished"]


def test_just_me_is_an_answer_that_keeps_no_work_side(tmp_path):
    ws, c = _fresh(tmp_path)
    answered = c.post("/api/setup/work", json={"choice": "me"})
    assert answered.status_code == 200 and answered.json()["chosen"] == "me"
    assert answered.json()["business"] is False and answered.json()["name"] is None and answered.json()["sides"] == []
    assert _steps(c)["work"]["done"] is True
    assert ws.config(env={}).workspace.project.sides == []
    assert _steps(_open(ws))["work"]["done"] is True  # kept on this computer, so it survives a restart


def test_me_and_my_work_names_the_work_side_and_it_stays(tmp_path):
    ws, c = _fresh(tmp_path)
    assert c.post("/api/setup/work", json={"choice": "work"}).status_code == 422  # a name is needed
    assert c.post("/api/setup/work", json={"choice": "work", "name": "  "}).status_code == 422
    named = c.post("/api/setup/work", json={"choice": "work", "name": "Harbor  Goods"})
    assert named.status_code == 200 and named.json()["chosen"] == "work" and named.json()["name"] == "Harbor Goods"
    cfg = ws.config(env={})
    assert len(cfg.workspace.project.sides) == 1
    assert _steps(c)["work"]["done"] is True
    # Saying another name adds a second side beside the first.
    again = c.post("/api/setup/work", json={"choice": "work", "name": "Harbor Supply"}).json()
    assert [s["name"] for s in again["sides"]] == ["Harbor Goods", "Harbor Supply"] and again["name"] == "Harbor Goods"
    assert len(ws.config(env={}).workspace.project.sides) == 2
    # Once a work side exists, Just me can't quietly pretend there is none.
    refused = c.post("/api/setup/work", json={"choice": "me"})
    assert refused.status_code == 409 and "stays" in refused.json()["detail"]
    assert c.get("/api/setup/business").json()["chosen"] == "work"


def test_the_business_route_is_also_an_answer_to_the_work_question(tmp_path):
    _, c = _fresh(tmp_path)
    c.post("/api/setup/business", json={"name": "Harbor Goods"})
    assert c.get("/api/setup/business").json()["chosen"] == "work" and _steps(c)["work"]["done"]


def test_the_workspace_and_the_assistant_names_are_basic_settings_where_they_are_changed(tmp_path):
    _, c = _fresh(tmp_path)
    items = {i["key"]: i for i in c.get("/api/settings").json()["items"]}
    assert items["workspace.name"]["basic"] and items["workspace.assistant_name"]["basic"]
    assert items["workspace.assistant_name"]["value"] == "Reginald"
    assert items["workspace.name"]["editable"] and items["workspace.assistant_name"]["editable"]


# ---- one list of six counted steps, and ticks that are true ----------------------------------------------------


def test_the_list_has_six_counted_steps_in_order_each_with_its_place_and_the_total_is_served(tmp_path):
    _, c = _fresh(tmp_path)
    view = _view(c)
    counted = [s for s in view["steps"] if s["counted"]]
    assert [s["id"] for s in counted] == list(COUNTED)
    assert [s["place"] for s in counted] == [1, 2, 3, 4, 5, 6]
    assert view["total"] == 6 and view["settled"] == 0
    assert all(s["place"] is None for s in view["steps"] if not s["counted"])


def test_a_folder_chosen_is_not_a_backup_made_and_a_backup_made_is(tmp_path):
    from engine.backup import run_backup

    ws, c = _fresh(tmp_path)
    drive = tmp_path / "drive"
    drive.mkdir()
    fingerprint = c.get("/api/settings").json()["fingerprint"]
    chosen = {"storage.backups.targets": [{"path": str(drive), "label": "drive"}]}
    added = c.post("/api/settings", json={"changes": chosen, "reset": [], "fingerprint": fingerprint})
    assert added.status_code == 200, added.text
    assert _steps(c)["backup"]["done"] is False, "choosing where is not a backup"
    run_backup(ws, ws.config(env={}))
    assert _steps(c)["backup"]["done"] is True


def test_todays_setup_count_equals_the_walkthroughs(tmp_path):
    _, c = _fresh(tmp_path)
    c.post("/api/setup/mail/skip")
    c.post("/api/setup/work/skip")
    view = _view(c)
    counted = [s for s in view["steps"] if s["counted"]]
    assert view["settled"] == sum(1 for s in counted if s["done"] or s["skipped"]) == 2
    assert view["total"] == len(counted) == 6


def test_saving_the_persons_name_names_a_default_named_workspace_after_them_and_leaves_a_renamed_one_alone(tmp_path):
    ws, c = _fresh(tmp_path)
    assert ws.config(env={}).workspace.name == "Workspace"
    saved = c.post("/api/me", json={"full_name": "Avery Stone", "workspace_name": "Avery's"})
    assert saved.status_code == 200
    assert ws.config(env={}).workspace.name == "Avery's"
    # The person renamed it themselves: a later name save never overwrites that.
    fingerprint = c.get("/api/settings").json()["fingerprint"]
    assert (
        c.post(
            "/api/settings",
            json={"changes": {"workspace.name": "Harbor Goods"}, "reset": [], "fingerprint": fingerprint},
        ).status_code
        == 200
    )
    c.post("/api/me", json={"full_name": "Avery Stone-Hale", "workspace_name": "Avery's"})
    assert ws.config(env={}).workspace.name == "Harbor Goods"


def test_a_name_saved_without_a_workspace_name_leaves_the_default_alone(tmp_path):
    ws, c = _fresh(tmp_path)
    c.post("/api/me", json={"full_name": "Avery Stone"})
    assert ws.config(env={}).workspace.name == "Workspace"


# ---- the Work step with several sides: a job and any number of businesses ----------------------------

JOB_NAME = BUSINESS_NAME
FIRST_BUSINESS = OTHER_BUSINESS_NAME
SECOND_BUSINESS = THIRD_NAME
WORKS_ON = [p["name"] for p in fixture_records(DEMO_B, "project")[:3]]


def _add_side(c, name, kind):
    made = c.post("/api/setup/business", json={"name": name, "kind": kind})
    assert made.status_code == 200, made.text
    return made.json()["project"]


def test_a_job_and_two_businesses_make_three_sides_in_order_with_their_kinds(tmp_path):
    ws, c = _fresh(tmp_path)
    job = _add_side(c, JOB_NAME, "job")
    first = _add_side(c, FIRST_BUSINESS, "business")
    second = _add_side(c, SECOND_BUSINESS, "business")
    state = c.get("/api/setup/business").json()
    assert [(s["project"], s["kind"], s["name"]) for s in state["sides"]] == [
        (job, "job", JOB_NAME),
        (first, "business", FIRST_BUSINESS),
        (second, "business", SECOND_BUSINESS),
    ]
    assert state["chosen"] == "work" and _steps(c)["work"]["done"] is True
    cfg = ws.config(env={})
    assert [(e.project, e.kind) for e in cfg.workspace.project.sides] == [
        (job, "job"),
        (first, "business"),
        (second, "business"),
    ]
    # The workspace keeps the person's name: no business renames it.
    assert cfg.workspace.name == "Workspace"


def test_what_a_business_works_on_becomes_projects_under_it_through_the_project_route(tmp_path):
    ws, c = _fresh(tmp_path)
    business = _add_side(c, FIRST_BUSINESS, "business")
    ids = []
    for line in WORKS_ON:
        made = c.post("/api/projects", json={"name": line, "parent": business})
        assert made.status_code == 200, made.text
        ids.append(made.json()["id"])
    app_store = c.app.state.store
    view, cfg = app_store.read(), ws.config(env={})
    assert [view.get("project", i).data["parent"] for i in ids] == [business] * len(ids)
    assert all(sides.side_of_project(view, cfg, i) == business for i in ids)
    # A name another project has is refused in words, and nothing is made.
    again = c.post("/api/projects", json={"name": WORKS_ON[0], "parent": business})
    assert again.status_code == 409
    assert len(app_store.read().list("project")) == 2 + len(WORKS_ON)  # Personal, the business and its projects


def test_renaming_a_side_edits_its_project_and_keeps_its_id_and_its_place_in_the_sides(tmp_path):
    ws, c = _fresh(tmp_path)
    job = _add_side(c, JOB_NAME, "job")
    first = _add_side(c, FIRST_BUSINESS, "business")
    second = _add_side(c, SECOND_BUSINESS, "business")
    renamed = c.post(f"/api/projects/{first}", json={"name": f"{FIRST_BUSINESS} Renamed"})
    assert renamed.status_code == 200, renamed.text
    state = c.get("/api/setup/business").json()
    assert [(s["project"], s["name"]) for s in state["sides"]] == [
        (job, JOB_NAME),
        (first, f"{FIRST_BUSINESS} Renamed"),
        (second, SECOND_BUSINESS),
    ]
    assert [e.project for e in ws.config(env={}).workspace.project.sides] == [job, first, second]
    assert len(c.app.state.store.read().list("project")) == 4  # nothing was added by the rename


def test_a_side_made_in_setup_is_removable_until_something_is_filed_under_it_or_setup_ends(tmp_path):
    ws, c = _fresh(tmp_path)
    keep = _add_side(c, FIRST_BUSINESS, "business")
    drop = _add_side(c, SECOND_BUSINESS, "business")
    child = c.post("/api/projects", json={"name": WORKS_ON[0], "parent": drop}).json()["id"]
    state = c.get("/api/setup/business").json()
    assert [s["removable"] for s in state["sides"]] == [True, True]
    store = c.app.state.store
    with store.transaction() as tx:
        owner = tx.create("person", {"full_name": "Casey Example"}, _PM).id
        tx.create("action", {"text": "Order the thread", "project": keep, "owners": [{"person": owner}]}, _PM)
    state = c.get("/api/setup/business").json()
    assert [(s["project"], s["removable"]) for s in state["sides"]] == [(keep, False), (drop, True)]
    # What is filed under a side is counted, so the screen never says there is nothing under it while there is: the
    # to-do is one, the project inside the other side is not (it is part of that side).
    assert [(s["project"], s["filed"]) for s in state["sides"]] == [(keep, 1), (drop, 0)]
    refused = c.post(f"/api/setup/sides/{keep}/remove")
    assert refused.status_code == 409 and "filed" in refused.json()["detail"]
    gone = c.post(f"/api/setup/sides/{drop}/remove")
    assert gone.status_code == 200, gone.text
    assert [s["project"] for s in gone.json()["sides"]] == [keep]
    view = store.read()
    assert view.get("project", drop) is None and view.get("project", child) is None
    assert [e.project for e in ws.config(env={}).workspace.project.sides] == [keep]
    assert c.post(f"/api/setup/sides/{drop}/remove").status_code == 409  # no longer a side
    # Once setup is finished nothing is offered or accepted.
    c.post("/api/setup/walkthrough", json={"finished": True})
    assert [s["removable"] for s in c.get("/api/setup/business").json()["sides"]] == [False]
    assert c.post(f"/api/setup/sides/{keep}/remove").status_code == 409


def test_taking_back_the_last_side_leaves_the_work_question_unanswered(tmp_path):
    _, c = _fresh(tmp_path)
    only = _add_side(c, JOB_NAME, "job")
    assert c.get("/api/setup/business").json()["chosen"] == "work"
    state = c.post(f"/api/setup/sides/{only}/remove").json()
    assert state["sides"] == [] and state["business"] is False and state["chosen"] is None
    assert _steps(c)["work"]["done"] is False


def test_the_sides_a_mailbox_serves_are_saved_through_settings_and_file_what_nothing_else_places(tmp_path):
    ws = init_workspace(tmp_path / "ws", git=False, you="Pat Example")
    cfg = ws.config(env={}, flags={"server.base_path": "/", "storage.backups.automatic": False})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui")
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as c:
        first = _add_side(c, FIRST_BUSINESS, "business")
        second = _add_side(c, SECOND_BUSINESS, "business")
        folder = tmp_path / "inbox"
        folder.mkdir()
        fingerprint = c.get("/api/settings").json()["fingerprint"]
        added = c.post(
            "/api/watch/sources",
            json={
                "connector": "folder",
                "label": "Shared inbox",
                "settings": {"path": str(folder)},
                "fingerprint": fingerprint,
            },
        )
        assert added.status_code == 200, added.text
        shown = c.get("/api/settings").json()
        stored = next(i["value"] for i in shown["items"] if i["key"] == "watch.sources")
        assert [s["id"] for s in stored] == ["shared-inbox"] and not stored[0].get("sides")
        # The mail step ticks the second side for this source, as the settings save does for any list of sources.
        changed = [{**stored[0], "sides": [second]}]
        saved = c.post(
            "/api/settings",
            json={"changes": {"watch.sources": changed}, "reset": [], "fingerprint": shown["fingerprint"]},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["changes"][0]["key"] == "watch.sources"
        assert [s.sides for s in ws.config(env={}).watch.sources] == [[second]]
        store, now = app.state.store, ws.config(env={})
        env = (ws, now, store)
        source = a_watched_source(env, "shared-inbox")
        placed = sides.file_by_people(
            [new_op(text="Call about it")], store.read(), now, People(store, now), None, None, source=source
        )
        assert placed[0].project == second and placed[0].filed_by.by == "source"
        # Two sides ticked narrow the choice to them and decide nothing alone; nothing ticked is "not said". A source
        # that serves sides and not Personal never files to Personal for want of a signal: what none places stays
        # unfiled for the person's question (section 308, X81).
        both = [{**stored[0], "sides": [first, second]}]
        fingerprint = c.get("/api/settings").json()["fingerprint"]
        assert (
            c.post(
                "/api/settings", json={"changes": {"watch.sources": both}, "reset": [], "fingerprint": fingerprint}
            ).status_code
            == 200
        )
        now = ws.config(env={})
        placed = sides.file_by_people(
            [new_op(text="Call about it")], store.read(), now, People(store, now), None, None, source=source
        )
        assert placed[0].filed_by is None and placed[0].project is None
        none = [{**stored[0], "sides": []}]
        fingerprint = c.get("/api/settings").json()["fingerprint"]
        assert (
            c.post(
                "/api/settings", json={"changes": {"watch.sources": none}, "reset": [], "fingerprint": fingerprint}
            ).status_code
            == 200
        )
        assert [s.sides for s in ws.config(env={}).watch.sources] == [[]]


def test_removing_a_side_and_undoing_it_gives_back_the_same_projects_order_kind_and_answer(tmp_path):
    ws, c = _fresh(tmp_path)
    job = _add_side(c, JOB_NAME, "job")
    middle = _add_side(c, FIRST_BUSINESS, "business")
    last = _add_side(c, SECOND_BUSINESS, "business")
    children = [c.post("/api/projects", json={"name": n, "parent": middle}).json()["id"] for n in WORKS_ON[:2]]
    before = [(e.project, e.kind) for e in ws.config(env={}).workspace.project.sides]
    removed = c.post(f"/api/setup/sides/{middle}/remove")
    assert removed.status_code == 200, removed.text
    assert [s["project"] for s in removed.json()["sides"]] == [job, last]
    # What Undo needs is what the screen read before: the side's kind and its place in the list.
    restored = c.post(f"/api/setup/sides/{middle}/restore", json={"kind": "business", "position": 1})
    assert restored.status_code == 200, restored.text
    assert [(s["project"], s["kind"], s["name"]) for s in restored.json()["sides"]] == [
        (job, "job", JOB_NAME),
        (middle, "business", FIRST_BUSINESS),
        (last, "business", SECOND_BUSINESS),
    ]
    assert [(e.project, e.kind) for e in ws.config(env={}).workspace.project.sides] == before
    view = c.app.state.store.read()
    assert [view.get("project", i).data["parent"] for i in children] == [middle, middle]
    # A project that isn't a removed side is refused in words, and so is a kind that isn't one.
    assert c.post(f"/api/setup/sides/{middle}/restore", json={"kind": "business", "position": 0}).status_code == 409
    assert (
        c.post(f"/api/setup/sides/{children[0]}/restore", json={"kind": "business", "position": 0}).status_code == 409
    )
    assert c.post(f"/api/setup/sides/{middle}/restore", json={"kind": "hobby", "position": 0}).status_code == 422


def test_undoing_a_sides_removal_gives_it_back_the_hours_set_on_it(tmp_path):
    ws, c = _fresh(tmp_path)
    _add_side(c, JOB_NAME, "job")
    middle = _add_side(c, FIRST_BUSINESS, "business")
    assert c.post(f"/api/sides/{middle}/hours", json={"hours": "any"}).status_code == 200
    seen = {s["project"]: s for s in c.get("/api/setup/business").json()["sides"]}[middle]
    assert seen["hours"] == "any"
    assert c.post(f"/api/setup/sides/{middle}/remove").status_code == 200
    body = {"kind": seen["kind"], "position": 1, "hours": seen["hours"]}
    assert c.post(f"/api/setup/sides/{middle}/restore", json=body).status_code == 200
    kept = {e.project: e.hours for e in ws.config(env={}).workspace.project.sides}
    assert kept[middle] == "any"
    back = {s["project"]: s for s in c.get("/api/setup/business").json()["sides"]}
    assert back[middle]["hours"] == "any"


def test_undoing_the_removal_of_the_last_side_brings_back_the_work_answer(tmp_path):
    _, c = _fresh(tmp_path)
    only = _add_side(c, JOB_NAME, "job")
    assert c.post(f"/api/setup/sides/{only}/remove").json()["chosen"] is None
    state = c.post(f"/api/setup/sides/{only}/restore", json={"kind": "job", "position": 0}).json()
    assert state["chosen"] == "work" and [s["kind"] for s in state["sides"]] == ["job"]
    assert _steps(c)["work"]["done"] is True


# ---- ticks come from records (the reviewer's G8, check U16) ---------------------------------------------------------


def _screen_request(c) -> None:
    """What any change the person makes on a screen leaves behind: a request of theirs that holds no hand-in."""
    with c.app.state.store.transaction() as tx:
        tx.create(
            "request",
            {
                "task": "notes",
                "origin": "pm",
                "state": "done",
                "note": "Changed a to-do",
                "created_at": "2026-10-20T09:00:00",
            },
            _PM,
        )


def test_a_first_note_is_ticked_only_when_something_was_handed_in_not_for_any_change_made_on_a_screen(tmp_path):
    _, c = _fresh(tmp_path)
    _screen_request(c)
    assert not _steps(c)["first_note"]["done"]
    assert c.post("/api/handin", json={"note": "Remember to call the plumber on Friday"}).status_code == 200
    assert _steps(c)["first_note"]["done"]


def test_a_question_typed_to_the_assistant_is_no_first_note_and_ticks_nothing(tmp_path):
    """The person's path: they only asked the assistant something (Ask). That is not a note handed in, so neither the
    first note nor the first result is ticked, and the last screen has no Done for them."""
    _, c = _fresh(tmp_path)
    assert c.post("/api/ask", json={"question": "What can you do for me?"}).status_code == 200
    steps = _steps(c)
    assert not steps["first_note"]["done"]


def test_the_add_ons_step_is_dropped_once_mail_is_connected_and_offered_only_while_something_is_off(
    tmp_path, monkeypatch
):
    ws, c = _fresh(tmp_path)
    monkeypatch.setattr(setup, "addons_off", lambda ws_, cfg: ["some-addon"])
    assert _steps(c)["addons"]["applies"] is True
    path = ws.config_dir / "watch.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    config["sources"] = [
        {
            "id": "mine",
            "label": "My mail",
            "connector": "mailbox",
            "settings": {"host": "mail.example.com", "user": "me@example.com", "password": "env:MAIL_PASSWORD"},
        }
    ]
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    assert _steps(_open(ws))["mail"]["done"]
    assert _steps(_open(ws))["addons"]["applies"] is False


def test_the_work_templates_are_offered_only_when_no_jobs_were_given_in_setup(tmp_path):
    _, c = _fresh(tmp_path)
    business = _add_side(c, FIRST_BUSINESS, "business")
    assert _steps(c)["template"]["applies"] is True, "a business with nothing under it has given no jobs"
    assert c.post("/api/projects", json={"name": WORKS_ON[0], "parent": business}).status_code == 200
    assert _steps(c)["template"]["applies"] is False


def test_every_counted_tick_is_computed_from_its_own_record_and_no_screen_state_ticks_one(tmp_path):
    """Moving through the screens, skipping or finishing the walkthrough ticks nothing: each step's `done` follows a
    record of its own thing (a name, an account, a connection, a hand-in or the first result, a backup, people)."""
    ws, c = _fresh(tmp_path)
    for screen in setup.WALKTHROUGH_STEPS:
        c.post("/api/setup/walkthrough", json={"step": screen})
    c.post("/api/setup/walkthrough", json={"finished": True})
    _screen_request(c)
    ticked = [s for s, v in _steps(c).items() if v["counted"] and v["done"]]
    assert ticked == [], f"ticked with no record behind it: {ticked}"
    assert not _steps(c)["first_note"]["done"]


def test_people_is_left_out_only_by_a_confirmed_skip_never_by_reaching_a_later_screen_and_says_so(tmp_path):
    _, c = _fresh(tmp_path)
    c.post("/api/setup/walkthrough", json={"step": "done"})
    assert not _steps(c)["people"]["skipped"], "reaching a later screen leaves nothing out"
    c.post("/api/setup/people/skip")
    people = _steps(c)["people"]
    assert people["skipped"] and not people["done"] and people["reason"] == "none_added"
    c.post("/api/setup/walkthrough", json={"step": "people"})
    assert _steps(c)["people"]["skipped"], "going back to look does not make it a to-do again"


def test_offers_never_change_where_the_walkthrough_stands_and_a_skipped_screen_is_not_where_it_resumes(tmp_path):
    """H5-78: a passed or skipped step never brings the walkthrough back by itself, and people arriving for it change
    neither whether it opens nor the screen it opens on."""
    ws, c = _fresh(tmp_path)
    for step in COUNTED:
        assert c.post(f"/api/setup/{step}/skip").status_code == 200
    shut = _view(c)["walkthrough"]
    assert shut["open"] is False
    with c.app.state.store.transaction() as tx:
        tx.create(
            "person_offer",
            {
                "name": "Someone Found",
                "address": "found@example.com",
                "why": "Writes to you.",
                "from_them": 3,
                "to_them": 1,
                "status": "offered",
                "offered_at": "2026-11-02T09:00:00+00:00",
            },
            _PM,
        )
    assert _view(c)["walkthrough"] == shut
    assert _steps(c)["people"]["skipped"] and not _steps(c)["people"]["done"]
    # Kept on People, which is skipped, with Backups still to do: People skipped after the person was on it is passed
    # by, and it resumes after it; People opened by the person after it was skipped is where it resumes (S-1798).
    assert c.post("/api/setup/backup/reopen").status_code == 200
    assert c.post("/api/setup/people/reopen").status_code == 200
    c.post("/api/setup/walkthrough", json={"step": "people"})
    assert c.post("/api/setup/people/skip").status_code == 200
    walk = _view(c)["walkthrough"]
    assert walk["open"] is True and walk["step"] == "backup"
    c.post("/api/setup/walkthrough", json={"step": "people"})
    assert _view(c)["walkthrough"]["step"] == "people"


def test_setup_finishes_and_today_opens_while_one_read_waits_for_the_go_and_another_for_a_paused_account(tmp_path):
    from datetime import UTC, datetime, timedelta

    from engine import acquisition
    from engine.storage import Store

    ws = init_workspace(tmp_path / "ws", git=False)
    mailbox = {"host": "mail.example.com", "user": "me@example.com", "password": "env:MAIL_PASSWORD"}
    sources = [
        {"id": s, "label": label, "connector": "mailbox", "settings": mailbox}
        for s, label in (("work", "Work inbox"), ("home", "Home inbox"))
    ]
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump({"version": 1, "sources": sources}), encoding="utf-8")
    now = datetime.now(UTC)
    until = (now + timedelta(hours=2)).isoformat()
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    with store.transaction() as tx:
        for source in ("work", "home"):
            auth = {"reach": {"days": 30, "max_items": 500, "granted_at": now.isoformat(), "by": "pm"}}
            tx.create(
                "watch_run",
                {"source": source, "started_at": now.isoformat(), "outcome": "baseline", "authorization": auth},
                _PM,
            )
        held = {"task": "notes", "origin": "input", "state": "queued", "created_at": now.isoformat(), "scope": "reach"}
        tx.create("request", {**held, "intake": "work", "approval": "required"}, _PM)
        tx.create(
            "request", {**held, "intake": "home", "cause": {"kind": "paused", "account": "main", "until": until}}, _PM
        )
    whys = {p.source: (p.phase, p.why) for p in acquisition.snapshot(store, cfg, now).sources}
    assert whys == {"work": ("held", "go"), "home": ("held", "pause")}

    c = _open(ws)
    for step in COUNTED:
        c.post(f"/api/setup/{step}/skip")
    view = _view(c)
    assert view["finished"] and view["walkthrough"]["finished"] is not None
    assert c.get("/api/today/queue").status_code == 200
    # Finishing setup gave no go and changed neither wait: both reads are still held for the person.
    whys = {p.source: (p.phase, p.why) for p in acquisition.snapshot(store, cfg, now).sources}
    assert whys == {"work": ("held", "go"), "home": ("held", "pause")}
    store.close()


def test_a_skipped_step_opened_again_is_where_it_resumes_never_an_empty_wait_for_a_reading_s1798(tmp_path):
    """The reviewer's path: AI and mail skipped on day one; the next day the person opens the AI step to add a key and
    the page reloads. It comes back on the AI step, never on the wait for a first reading of mail nobody connected."""
    ws, c = _fresh(tmp_path)
    c.post("/api/setup/walkthrough", json={"step": "ai"})
    c.post("/api/setup/ai/skip")
    c.post("/api/setup/walkthrough", json={"step": "mail"})
    c.post("/api/setup/mail/skip")
    c.post("/api/setup/walkthrough", json={"step": "people"})
    assert _view(c)["reading"]["state"] == "none"
    # Opened by the person, after it was left out: a reload (and a restart) comes back to it.
    assert c.post("/api/setup/walkthrough", json={"step": "ai"}).json()["step"] == "ai"
    assert _view(c)["walkthrough"]["step"] == "ai"
    assert _view(_open(ws))["walkthrough"]["step"] == "ai"
    # Kept on the wait for the reading with nothing being read: it resumes on the screen after it.
    assert c.post("/api/setup/walkthrough", json={"step": "reading"}).json()["step"] == "people"
    assert _view(c)["walkthrough"]["step"] == "people"


def test_a_step_left_out_after_the_person_was_on_it_is_still_passed_by(tmp_path):
    """A screen skipped after it was kept (from Today, say) is not where it resumes: the app does not bring it back."""
    ws, c = _fresh(tmp_path)
    c.post("/api/setup/walkthrough", json={"step": "ai"})
    c.post("/api/setup/ai/skip")
    assert _view(c)["walkthrough"]["step"] == "mail"


def test_going_back_or_opening_a_step_again_never_hides_a_later_screens_lines_s1799(tmp_path):
    """Today showed the backup reminder once the person had got to Backups; looking at the AI step again keeps it."""
    ws, c = _fresh(tmp_path)
    c.post("/api/setup/walkthrough", json={"step": "backup"})
    assert not setup.not_reached(ws, "backup")
    c.post("/api/setup/walkthrough", json={"step": "ai"})
    assert not setup.not_reached(ws, "backup") and not setup.not_reached(ws, "people")
    assert setup.not_reached(ws, "done")
    # Opening it again after it was finished keeps it finished: what Today shows of setup is unchanged.
    c.post("/api/setup/walkthrough", json={"finished": True})
    c.post("/api/setup/walkthrough", json={"step": "ai"})
    assert _view(c)["walkthrough"]["finished"] and not setup.not_reached(ws, "done")


def test_what_is_handed_in_with_no_ai_account_is_listed_with_its_first_words_and_can_be_removed_s1803(tmp_path):
    """A person trying the app before getting a key hands in a note and pastes a message: both wait, are listed newest
    first with their first words, and Remove (with Undo) takes one off the list so it is never read."""
    ws, c = _fresh(tmp_path)
    assert c.get("/api/handin/waiting").json() == []
    note = c.post("/api/handin", json={"note": "Ring the " + "very " * 30 + "long way round"}).json()["request"]
    pasted = c.post("/api/handin", json={"pasted": "Hello there,\n\nThe meeting moved to Thursday."}).json()["request"]
    waiting = c.get("/api/handin/waiting").json()
    assert {w["request"] for w in waiting} == {note, pasted}
    by = {w["request"]: w for w in waiting}
    assert by[pasted]["words"] == "Hello there, The meeting moved to Thursday."
    assert (
        by[note]["words"].startswith("Ring the very")
        and len(by[note]["words"]) <= 80
        and by[note]["words"].endswith("\u2026")
    )
    assert all(w["at"] for w in waiting)
    gone = c.post(f"/api/requests/{note}/dismiss", json={"read_version": by[note]["version"]}).json()
    assert [w["request"] for w in c.get("/api/handin/waiting").json()] == [pasted]
    c.post(f"/api/requests/{note}/undismiss", json={"read_version": gone["version"]})
    assert {w["request"] for w in c.get("/api/handin/waiting").json()} == {note, pasted}
