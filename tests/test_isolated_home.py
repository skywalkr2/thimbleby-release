"""S-1131: no test can reach the developer's own workspace or settings. The suite runs with its own home and app-data
places and none of the deployment's overrides; discovery of the workspace started last is tested here on its own, with a
fake marker, and a guard fails when a test resolves a place under the real home."""

import os
from pathlib import Path

from engine import cli
from tests.conftest import REAL_HOME
from tests.platforms import WINDOWS


def test_the_home_a_test_sees_is_its_own_and_not_the_developers(_isolated_home):
    assert Path.home() == _isolated_home != REAL_HOME
    assert Path(os.path.expanduser("~")) == _isolated_home
    assert os.environ["HOME"] == os.environ["USERPROFILE"] == str(_isolated_home)


def test_no_place_a_test_resolves_by_default_is_under_the_real_home(_isolated_home):
    """The guard: the places the product asks the system for (the home, the app-data places, the last workspace, the
    add-ons folder) are all inside the test's own home or a temporary folder, never the real home."""
    from engine import addons
    from engine.app_dirs import app_dirs

    for system in ("Windows",) if WINDOWS else ("Linux", "Darwin"):
        place = Path(app_dirs(system, os.environ, Path.home(), "thimbleby").data)
        assert place.is_relative_to(_isolated_home)
    # A temporary folder can itself be under the real home, as it is on Windows.
    temporary = _isolated_home.parent
    for found in (Path(addons.default_folder()), cli.last_workspace()):
        assert found is None or found.is_relative_to(temporary) or not found.is_relative_to(REAL_HOME)


def test_the_deployments_overrides_do_not_reach_a_test():
    leaked = [n for n in os.environ if n.startswith(("THIMBLEBY__", "COCKPIT__"))]
    assert leaked == []
    assert not os.environ.get("THIMBLEBY_WORKSPACE") and not os.environ.get("COCKPIT_WORKSPACE")


def test_update_with_no_workspace_named_finds_none_here_not_the_developers_last_one():
    assert cli.update_workspaces(None) == []


def test_discovery_of_the_workspace_started_last_reads_a_fake_marker(tmp_path, _isolated_home):
    from engine.workspace import init_workspace

    ws = init_workspace(tmp_path / "ws", git=False)
    assert cli.last_workspace() is None
    marker = _isolated_home / ".thimbleby" / "last-workspace"
    marker.parent.mkdir(parents=True)
    marker.write_text(str(ws.root) + "\n", encoding="utf-8")
    # A workspace in a temporary folder is never the one `thimbleby` reopens (the product's own rule, which the
    # temporary-folder fixture of the suite switches off for the other tests), so the marker is found through the
    # function that reads it with that notice off.
    assert cli.last_workspace() == ws.root
    assert cli.update_workspaces(None)[0].root == ws.root


def test_the_guard_notices_a_marker_that_was_written(tmp_path):
    """What the fixture's check after each test compares: a marker that appears or is rewritten changes its stamp."""
    from tests import conftest

    marker = tmp_path / "last-workspace"
    before = conftest._stamp(marker)
    marker.write_text("x", encoding="utf-8")
    assert conftest._stamp(marker) != before
