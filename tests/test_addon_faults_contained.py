"""A fault in one add-on stays with that add-on (design 3, "Failures stay contained"): a Today line that breaks the line
rules is shortened or left out, a read that keeps failing turns off only that part, the host counts separate failures
rather than every refresh, an add-on the app turned off is a Today line the person can start again, and an add-on whose
declarations can't be used is turned off with its reason while the workspace opens."""

from datetime import date, timedelta

import yaml
from fastapi.testclient import TestClient

from engine.config import load_config
from engine.storage import Store
from tests.conftest import apart
from tests.test_kit import a_request
from tests.test_kit import workspace as kit_workspace


def api_client(ws, cfg):
    from api.app import create_app

    c = TestClient(create_app(ws, cfg, "t", start_worker=False))
    c.headers["Authorization"] = "Bearer t"
    return c, cfg.server.base_path.rstrip("/") + "/api"


# ---- Today lines and failure counting (S-1747) ---------------------------------------------------------------------


def test_three_today_reads_with_a_line_over_300_characters_leave_the_kit_on_and_show_it_shortened(tmp_path):
    """An item whose title came from a long mail subject: every read of Today shows its line, shortened to fit, and the
    kit stays on with its other lines."""
    ws, cfg, store = kit_workspace(tmp_path)
    try:
        soon = (date.today() + timedelta(days=2)).isoformat()
        a_request(cfg, store, "Due soon", due=soon)
        a_request(cfg, store, "Re: " + "the harbor brochure proofs " * 14, due=soon)
        for _ in range(3):
            texts = [line.text for plugin, line in store.plugins.today() if plugin == "kit"]
            assert f"Due soon is due {soon}" in texts
            long = [t for t in texts if t.startswith("Re: ")]
            assert len(long) == 1 and len(long[0]) <= 300 and long[0].endswith("\u2026")
        assert store.plugins.active("kit") and store.plugins.failures == {}
        assert store.plugins.feature_on("kit", "Today lines kit/request")
        assert any("shortened" in note for note in store.plugins.status["kit"].notes)
    finally:
        store.close()


def broken_today(store):
    """Make the kit's Today contributor raise each time it is read."""
    from dataclasses import replace

    registrar = store.plugins.registrars["kit"]
    name = next(iter(registrar.today_lines))

    def fails(view, settings):
        raise RuntimeError("a fault in the add-on's own code")

    registrar.today_lines[name] = replace(registrar.today_lines[name], lines=fails)
    return f"Today lines {name}"


def test_a_fault_seen_on_every_refresh_counts_once_within_its_back_off(tmp_path):
    ws, cfg, store = kit_workspace(tmp_path)
    try:
        where = broken_today(store)
        for _ in range(cfg.workspace.plugins.failures_before_off + 2):
            store.plugins.today()
        assert store.plugins.failures[("kit", where)] == 1
        assert store.plugins.active("kit") and store.plugins.feature_on("kit", where)
    finally:
        store.close()


def test_a_read_that_keeps_failing_turns_off_only_that_part_and_today_says_so_with_start_again(tmp_path):
    """Separate failures of the Today lines turn off the Today lines, not the kit: its ops and stage checks still
    work, Today says what stopped, and Start again brings the lines back."""
    from engine.today_queue import queue

    ws, cfg, store = kit_workspace(tmp_path)
    try:
        where = broken_today(store)
        apart(store.plugins)
        for _ in range(cfg.workspace.plugins.failures_before_off):
            store.plugins.today()
        assert store.plugins.active("kit") and not store.plugins.feature_on("kit", where)
        a_request(cfg, store, "Still works")  # its ops still run
        from datetime import UTC, datetime

        lines = [line for line in queue(ws, store, cfg, datetime.now(UTC)) if line.kind == "addon_off"]
        assert [(line.subject, line.group) for line in lines] == [("kit", "risk")]
        assert "failed" in lines[0].text
        assert store.plugins.start_again("kit") and store.plugins.feature_on("kit", where)
        assert not [line for line in queue(ws, store, cfg, datetime.now(UTC)) if line.kind == "addon_off"]
    finally:
        store.close()


def test_an_add_on_the_host_turned_off_has_a_today_line_and_start_again_runs_it(tmp_path):
    """A call that isn't read-only (a handler) keeps failing: the add-on is turned off, Today has one line with the
    reason, and the person's Start again runs it again through the route."""
    ws, cfg, store = kit_workspace(tmp_path)
    store.close()
    c, api = api_client(ws, cfg)
    host = c.app.state.store.plugins
    apart(host)
    for _ in range(cfg.workspace.plugins.failures_before_off):
        host.failed("kit", "event record.changed", RuntimeError("a fault in the add-on's own code"))
    assert not host.active("kit")
    today = c.get(f"{api}/today/queue")
    assert today.status_code == 200, today.text
    off = [line for line in today.json() if line["kind"] == "addon_off"]
    assert len(off) == 1 and off[0]["subject"] == "kit" and "a fault in the add-on's own code" in off[0]["text"]
    started = c.post(f"{api}/packs/kit/start-again")
    assert started.status_code == 200, started.text
    assert started.json()["running"] is True and started.json()["needs_restart"] is False
    assert host.active("kit") and host.failures == {}
    assert not [line for line in c.get(f"{api}/today/queue").json() if line["kind"] == "addon_off"]
    assert c.post(f"{api}/packs/nothing-here/start-again").status_code == 409
    c.close()


# ---- declarations that can't be used (S-1748) ----------------------------------------------------------------------


def test_a_kit_stage_without_checks_under_moves_by_rule_turns_the_kit_off_and_the_workspace_opens(tmp_path):
    """The workspace moves items by rule, and the kit's stages after the first have no entry check: the stages are the
    kit's, so the kit is turned off with the reason and the workspace opens."""
    ws, cfg, store = kit_workspace(tmp_path)
    store.close()
    path = ws.config_dir / "plugins" / "kit.yaml"
    settings = yaml.safe_load(path.read_text(encoding="utf-8"))
    for kind in settings["types"]:
        for stage in kind.get("stages", []):
            stage["checks"] = []
    path.write_text(yaml.safe_dump(settings), encoding="utf-8")
    stages = ws.config_dir / "stages.yaml"
    data = yaml.safe_load(stages.read_text(encoding="utf-8")) if stages.exists() else {}
    stages.write_text(yaml.safe_dump({**(data or {}), "moves": "rule"}), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    store = Store(ws.db_path, cfg=cfg)
    try:
        assert not store.plugins.active("kit")
        assert "entry check" in store.plugins.status["kit"].reason
        assert not store.plugins.start_again("kit")  # only building the app again retries it
    finally:
        store.close()
    c, api = api_client(ws, cfg)
    kit = next(i for i in c.get(f"{api}/packs").json()["installed"] if i["name"] == "kit")
    assert kit["state"] == "disabled" and "entry check" in kit["reason"]
    c.close()


def broken_manifest(ws, enabled):
    folder = ws.root / "plugins" / "brokenpack"
    folder.mkdir(parents=True)
    (folder / "plugin.yaml").write_text("name: brokenpack\nversion: [0.1\n", encoding="utf-8")
    if enabled:
        path = ws.config_dir / "workspace.yaml"
        settings = yaml.safe_load(path.read_text(encoding="utf-8"))
        settings["plugins"]["enabled"] = [*settings["plugins"]["enabled"], "brokenpack"]
        path.write_text(yaml.safe_dump(settings), encoding="utf-8")


def test_an_enabled_add_on_whose_plugin_yaml_isnt_yaml_is_turned_off_and_the_workspace_opens(tmp_path):
    from tests.test_setup import make

    ws, _, store = make(tmp_path)
    store.close()
    broken_manifest(ws, enabled=True)
    cfg = load_config(ws.config_dir, env={})
    store = Store(ws.db_path, cfg=cfg)
    try:
        assert not store.plugins.active("brokenpack")
        assert "can't be read (a mistake on line" in store.plugins.status["brokenpack"].reason
    finally:
        store.close()
    c, api = api_client(ws, cfg)
    listed = c.get(f"{api}/packs")
    assert listed.status_code == 200, listed.text
    broken = next(i for i in listed.json()["installed"] if i["name"] == "brokenpack")
    assert broken["enabled"] is True and broken["state"] == "disabled" and "can't be read" in broken["reason"]
    c.close()


def test_an_installed_add_on_whose_plugin_yaml_isnt_yaml_is_listed_with_why_and_the_others_still_show(tmp_path):
    from tests.test_setup import make

    ws, cfg, store = make(tmp_path)
    store.close()
    broken_manifest(ws, enabled=False)
    c, api = api_client(ws, load_config(ws.config_dir, env={}))
    listed = c.get(f"{api}/packs")
    assert listed.status_code == 200, listed.text
    installed = {i["name"]: i for i in listed.json()["installed"]}
    assert installed["brokenpack"]["enabled"] is False and "can't be read" in installed["brokenpack"]["reason"]
    assert len(installed) > 1
    c.close()
