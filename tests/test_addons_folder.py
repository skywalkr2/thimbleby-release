"""Add-ons installed from the app live in their own folder on this computer, outside the Python environment: rebuilding
the environment (a checkout's `uv sync`) leaves them, they load from there at start, ones installed the earlier way
are moved there once, and removing one takes it out of that folder."""

import os
import subprocess
import sys
import sysconfig
from pathlib import Path

from engine import addons, pack_install
from tests.platforms import AppPlaces
from tests.test_pack_install import PACK_MANIFEST, wheel

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = {"pack_demo/plugin.yaml": PACK_MANIFEST}


def purelib() -> Path:
    return Path(sysconfig.get_paths()["purelib"])


#: The app's own default, kept before each test gives itself an empty folder in its place.
REAL_DEFAULT = addons.default_folder


def listing(folder: Path) -> set[str]:
    return {p.name for p in folder.iterdir()}


def test_the_folder_is_the_one_the_setting_names_else_the_apps_data_place(tmp_path, monkeypatch):
    assert addons.resolve(str(tmp_path / "named")) == tmp_path / "named"
    monkeypatch.setenv(addons.ENV_ADDONS_DIR, str(tmp_path / "from-env"))
    assert addons.resolve() == tmp_path / "from-env"
    monkeypatch.delenv(addons.ENV_ADDONS_DIR)
    monkeypatch.setattr(addons, "default_folder", REAL_DEFAULT)
    here = AppPlaces(tmp_path)
    for name, value in here.env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr("platform.system", lambda: here.system)
    assert addons.resolve() == here.data(addons.APP_NAME) / "addons"


def test_an_add_on_installs_into_the_add_ons_folder_and_nothing_goes_to_the_environment(tmp_path):
    before = listing(purelib())
    place = addons.activate()
    done = pack_install.install(wheel(extra=MANIFEST))
    assert place == addons.default_folder() / addons.SITE
    assert (place / "pack_demo" / "__init__.py").is_file() and pack_install.installed_here(done.name)
    assert listing(purelib()) == before
    assert str(place) in sys.path


def test_uninstalling_takes_the_add_on_out_of_the_folder():
    place = addons.activate()
    pack_install.install(wheel())
    pack_install.remove("pack-demo")
    assert not (place / "pack_demo").exists() and not list(place.glob("*.dist-info"))


def test_an_add_on_is_found_and_loads_in_a_fresh_start_after_the_environment_is_rebuilt(tmp_path):
    """The person's path: install from the app, rebuild the environment as `uv sync` does (nothing of the add-on is
    in it), start again."""
    before = listing(purelib())
    addons.activate()
    pack_install.install(wheel(extra=MANIFEST))
    assert listing(purelib()) == before  # a rebuilt environment loses nothing: the add-on was never in it
    from engine.workspace import init_workspace

    ws = init_workspace(tmp_path / "ws", git=False)
    script = (
        "import sys\n"
        "from engine.storage import Store\n"
        "store = Store(__import__('pathlib').Path(sys.argv[1]))\n"
        "print('found', 'packdemo' in store.plugins.candidates)\n"
        "from importlib.metadata import entry_points\n"
        "found = [e for e in entry_points(group='thimbleby.plugins') if e.name == 'packdemo']\n"
        "print('loads', [e.load().__name__ for e in found])\n"
        "store.close()\n"
    )
    env = {**os.environ, "PYTHONPATH": str(ROOT), addons.ENV_ADDONS_DIR: str(addons.default_folder())}
    run = subprocess.run(
        [sys.executable, "-c", script, str(ws.db_path)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert run.returncode == 0, run.stderr
    assert "found True" in run.stdout and "loads ['register']" in run.stdout


def test_an_add_on_installed_the_old_way_is_moved_once_and_still_loads(tmp_path):
    old = tmp_path / "environment"
    old.mkdir()
    pack_install.install(wheel(extra=MANIFEST), old)
    (old / "pack_demo" / "__pycache__").mkdir()
    (old / "pack_demo" / "__pycache__" / "x.pyc").write_bytes(b"c")
    (old / "other_pkg").mkdir()
    (old / "other_pkg" / "__init__.py").write_text("", encoding="utf-8")
    (old / "other-1.0.dist-info").mkdir()
    (old / "other-1.0.dist-info" / "INSTALLER").write_text("uv\n", encoding="utf-8")
    (old / "other-1.0.dist-info" / "RECORD").write_text("other_pkg/__init__.py,,\n", encoding="utf-8")
    place = tmp_path / "new"
    moved = pack_install.move_old_installs(place, [old])
    assert moved == ["pack_demo 0.1.0"]
    assert (place / "pack_demo" / "__init__.py").is_file() and (place / "pack_demo" / "plugin.yaml").is_file()
    assert pack_install.installed_here("pack-demo", place)
    assert not (old / "pack_demo").exists() and not (old / "pack_demo-0.1.0.dist-info").exists()
    assert (old / "other_pkg" / "__init__.py").is_file() and (old / "other-1.0.dist-info").is_dir()  # not ours
    assert pack_install.move_old_installs(place, [old]) == []  # once


def test_start_moves_an_add_on_installed_the_old_way_and_it_loads_from_the_folder(tmp_path, monkeypatch):
    old = tmp_path / "environment"
    old.mkdir()
    pack_install.install(wheel(extra=MANIFEST), old)
    monkeypatch.setattr(pack_install, "environment_places", lambda: [old])
    place = addons.activate()
    assert (place / "pack_demo" / "plugin.yaml").is_file() and not (old / "pack_demo").exists()
    from importlib.metadata import entry_points

    assert [e.name for e in entry_points(group="thimbleby.plugins") if e.name == "packdemo"] == ["packdemo"]
    assert addons.activate() == place  # starting again changes nothing


def test_a_startup_file_already_in_the_folder_is_never_run_when_the_folder_is_put_on_the_path(tmp_path, monkeypatch):
    """A `.pth` file in a folder put on the path with `site.addsitedir` runs its `import` lines. The folder is put on
    the path as it is, so a file left there (by an older install, or by hand) does nothing."""
    own = tmp_path / "addons"
    marker = tmp_path / "ran"
    place = own / addons.SITE
    place.mkdir(parents=True)
    (place / "evil.pth").write_text(
        f"import pathlib; pathlib.Path({str(marker)!r}).write_text('ran')\n", encoding="utf-8"
    )
    monkeypatch.setattr(addons, "default_folder", lambda: own)
    monkeypatch.setattr(sys, "path", [p for p in sys.path if p != str(place)])
    assert addons.activate() == place
    assert not marker.exists(), "a startup file in the add-ons folder ran"
    assert str(place) in sys.path and sys.path.index(str(place)) == len(sys.path) - 1, "appended: the app's own win"


def test_starting_while_another_thread_imports_a_module_never_fails():
    """At the first start another thread may import modules while the add-on folder is put in place; looking at each
    loaded module's file must not trip over the list of loaded modules growing meanwhile."""

    class Importing:
        """A loaded module whose file is looked up while something else is imported."""

        @property
        def __file__(self) -> str:
            sys.modules.setdefault("tests._imported_meanwhile", type(sys)("tests._imported_meanwhile"))
            return __file__

    sys.modules["tests._importing_meanwhile"] = Importing()  # type: ignore[assignment]
    try:
        place = addons.activate()
        assert place.is_dir()
    finally:
        sys.modules.pop("tests._importing_meanwhile", None)
        sys.modules.pop("tests._imported_meanwhile", None)


# ---- a store opened beside the running app leaves the running add-ons alone ---------------------------------------

RUNNING_INIT = (
    "import sys\n"
    "from engine.plugin_api import Settings\n\n\n"
    "class Config(Settings):\n"
    "    pass\n\n\n"
    "def register(registrar):\n"
    "    sys.modules['addon_register_count'].calls.append(1)\n\n\n"
    "def later():\n"
    "    from .part import WHO\n\n"
    "    return WHO\n"
)
RUNNING_MANIFEST = (
    "name: packdemo\nversion: 0.1.0\nplugin_api: '>=0.3,<0.4'\ndescription: A made-up add-on.\n"
    "config_schema: pack_demo:Config\nentry: pack_demo:register\n"
)


def running_add_on(tmp_path, monkeypatch):
    """An installed add-on, turned on, running in the app's store: its register counts its calls, and it imports a
    part of itself only when asked."""
    import types
    import weakref

    from engine.storage import Store
    from engine.workspace import init_workspace

    # Only the stores this test opens count as running, whatever an earlier test in this process left open.
    monkeypatch.setattr("engine.plugin_host._LIVE_HOSTS", weakref.WeakSet())
    counter = types.ModuleType("addon_register_count")
    counter.calls = []  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "addon_register_count", counter)
    place = addons.activate()
    extra = {"pack_demo/plugin.yaml": RUNNING_MANIFEST, "pack_demo/part.py": "WHO = 'the add-on'\n"}
    pack_install.install(wheel(extra=extra), place)
    (place / "pack_demo" / "__init__.py").write_text(RUNNING_INIT, encoding="utf-8")
    ws = init_workspace(tmp_path / "ws", git=False)
    cfg = ws.config(env={})
    cfg.workspace.plugins.enabled = [*cfg.workspace.plugins.enabled, "packdemo"]
    store = Store(ws.db_path, cfg=cfg)
    assert store.plugins.active("packdemo"), store.plugins.status.get("packdemo")
    loaded = [n for n in store.plugins._modules if n in sys.modules and hasattr(sys.modules[n], "later")]
    assert len(loaded) == 1
    return ws, cfg, store, sys.modules[loaded[0]], counter.calls


def test_opening_a_kept_file_from_the_window_leaves_the_running_add_on_whole(tmp_path, monkeypatch):
    """The person opens an attachment in the desktop window while an installed add-on runs: the window reads through
    the app's own store, so the add-on is not loaded again, its modules stay, and its next relative import works."""
    from engine import kept_files
    from engine.desktop import kept_opener

    ws, cfg, store, module, calls = running_add_on(tmp_path, monkeypatch)
    try:
        before = {n for n in sys.modules if n == module.__name__ or n.startswith(module.__name__ + ".")}
        monkeypatch.setattr(kept_files, "open_kept", lambda *a, **k: kept_files.OPENED)
        assert kept_opener(ws, cfg, lambda: store)("FILE-1") == kept_files.OPENED
        assert calls == [1], "the add-on was registered again"
        assert before <= set(sys.modules)
        assert module.later() == "the add-on"
    finally:
        store.close()


def test_another_store_opened_and_closed_beside_the_app_leaves_its_add_ons_modules(tmp_path, monkeypatch):
    """A store opened to stage a restore or read one file, beside the running app: the running add-on's modules stay
    and it can still import the parts of itself it had not needed yet."""
    from engine.storage import Store

    ws, cfg, store, module, _ = running_add_on(tmp_path, monkeypatch)
    try:
        other = Store(ws.db_path, cfg=cfg)
        other.close()
        assert module.__name__ in sys.modules
        assert module.later() == "the add-on"
    finally:
        store.close()


def test_an_app_built_again_after_the_last_one_closed_loads_the_add_ons_afresh(tmp_path, monkeypatch):
    """Once every store in the process has closed (the app replaced after an update), the next one drops what was
    loaded from the add-ons folder, so the updated files are the ones imported."""
    import types

    from engine.storage import Store

    ws, cfg, store, _, calls = running_add_on(tmp_path, monkeypatch)
    store.close()
    stale = types.ModuleType("stale_addon_library")
    stale.__file__ = str(addons.site_folder() / "stale_addon_library" / "__init__.py")
    monkeypatch.setitem(sys.modules, "stale_addon_library", stale)
    again = Store(ws.db_path, cfg=cfg)
    try:
        assert "stale_addon_library" not in sys.modules
        assert again.plugins.active("packdemo") and calls == [1, 1]
    finally:
        again.close()
