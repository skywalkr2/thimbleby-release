"""Installing an add-on from the Add-ons screen: the release file the catalog names is downloaded, checked against its
checksum, and installed only when it is pure Python whose needs the app already has; removing takes away only what
was installed from here."""

import hashlib
import io
import os
import zipfile
from pathlib import Path

import httpx
import pytest

from engine import pack_install, state_file
from engine.pack_install import InstallError

WEB = "https" + "://"
RELEASE = f"{WEB}releases.example.com/p/pack-0.1.0-py3-none-any.whl"


#: The made-up add-on's manifest, as a release ships it; a test that needs another passes its own in `extra`.
PACK_MANIFEST = (
    "name: packdemo\nversion: 0.1.0\nplugin_api: '>=0.3,<0.4'\ndescription: A made-up add-on.\n"
    "config_schema: pack_demo:Config\nentry: pack_demo:register\n"
)


def wheel(name="pack-demo", tag="py3-none-any", purelib="true", requires=(), extra=None):
    extra = {"pack_demo/plugin.yaml": PACK_MANIFEST, **(extra or {})}
    buffer = io.BytesIO()
    info = f"{name.replace('-', '_')}-0.1.0.dist-info"
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("pack_demo/__init__.py", "def register(registrar):\n    pass\n")
        meta = f"Metadata-Version: 2.1\nName: {name}\nVersion: 0.1.0\n"
        meta += "".join(f"Requires-Dist: {r}\n" for r in requires)
        z.writestr(f"{info}/METADATA", meta)
        z.writestr(f"{info}/WHEEL", f"Wheel-Version: 1.0\nRoot-Is-Purelib: {purelib}\nTag: {tag}\n")
        z.writestr(f"{info}/entry_points.txt", "[thimbleby.plugins]\npackdemo = pack_demo:register\n")
        z.writestr(f"{info}/RECORD", "")
        for path, text in (extra or {}).items():
            z.writestr(path, text)
    return buffer.getvalue()


def test_a_pure_python_pack_installs_and_removes(tmp_path):
    done = pack_install.install(wheel(), tmp_path)
    assert (done.name, done.version) == ("pack-demo", "0.1.0")
    assert (tmp_path / "pack_demo" / "__init__.py").is_file()
    assert (tmp_path / "pack_demo-0.1.0.dist-info" / "INSTALLER").read_text(encoding="utf-8").strip() == "thimbleby"
    again = pack_install.install(wheel(), tmp_path)  # an update replaces the earlier install
    assert again.files == done.files
    pack_install.remove("pack-demo", tmp_path)
    assert not (tmp_path / "pack_demo").exists() and not list(tmp_path.glob("*.dist-info"))


def test_removing_a_pack_that_ran_leaves_nothing_of_it_behind(tmp_path):
    """Python writes compiled copies of a pack's files beside them once the app has run it; they aren't in the pack's
    record, and the package folder must still go, while another pack's compiled files stay."""
    pack_install.install(wheel(), tmp_path)
    (tmp_path / "pack_demo" / "__pycache__").mkdir()
    (tmp_path / "pack_demo" / "__pycache__" / "__init__.cpython-312.pyc").write_bytes(b"compiled")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "other.cpython-312.pyc").write_bytes(b"compiled")
    pack_install.remove("pack-demo", tmp_path)
    assert not (tmp_path / "pack_demo").exists() and not list(tmp_path.glob("*.dist-info"))
    assert (tmp_path / "__pycache__" / "other.cpython-312.pyc").is_file()


@pytest.mark.parametrize(
    "data, problem",
    [
        (wheel(tag="cp312-cp312-linux_x86_64"), "pure Python"),
        (wheel(purelib="false"), "pure Python"),
        (wheel(requires=["a-package-nobody-has>=1"]), "a-package-nobody-has"),
        (wheel(extra={"../escape.py": "x"}), "paths"),
        (wheel(extra={"pack_demo-0.1.0.data/scripts/run": "x"}), "paths"),
        (wheel(extra={"evil.pth": "import os; os.system('true')\n"}), "runs on its own"),
        (wheel(extra={"pack_demo/nested.PTH": "import os\n"}), "runs on its own"),
        (wheel(extra={"sitecustomize.py": "print('hi')\n"}), "runs on its own"),
        (wheel(extra={"usercustomize.py": "print('hi')\n"}), "runs on its own"),
        (b"not a zip", "isn't a package"),
    ],
    # Named, not derived from the bytes: a zip carries its build time, which would change the ids between workers.
    ids=[
        "compiled",
        "not-purelib",
        "missing-requirement",
        "escaping-path",
        "data-script",
        "pth-file",
        "nested-pth-file",
        "sitecustomize",
        "usercustomize",
        "not-a-zip",
    ],
)
def test_what_cant_be_installed_from_here_is_refused(tmp_path, data, problem):
    with pytest.raises(InstallError, match=problem):
        pack_install.install(data, tmp_path)
    assert not (tmp_path / "pack_demo").exists()


@pytest.mark.parametrize("name", ["pm-cockpit", "pm_cockpit", "PM-Cockpit", "thimbleby"])
def test_a_pack_that_depends_on_the_app_is_met_by_the_installed_core_under_either_name(tmp_path, name, monkeypatch):
    """The app's earlier name still counts as the app: it is met by what is installed, and nothing is looked up in a
    package index (the download function is never reached and no network is used)."""
    monkeypatch.setattr(pack_install, "download", lambda *a, **k: pytest.fail("an index or the network was asked"))
    done = pack_install.install(wheel(requires=[f"{name}>=0.1"]), tmp_path)
    assert done.name == "pack-demo"
    assert not (tmp_path / "pm_cockpit").exists() and not (tmp_path / "thimbleby").exists()


def test_a_pack_that_needs_a_newer_app_than_the_installed_one_is_refused_under_the_old_name_too(tmp_path):
    with pytest.raises(InstallError, match="pm-cockpit>=999"):
        pack_install.install(wheel(requires=["pm-cockpit>=999"]), tmp_path)


def test_a_pack_installed_before_the_rename_is_still_ours_to_remove(tmp_path):
    pack_install.install(wheel(), tmp_path)
    (tmp_path / "pack_demo-0.1.0.dist-info" / "INSTALLER").write_text("pm-cockpit\n", encoding="utf-8")
    pack_install.remove("pack-demo", tmp_path)
    assert not (tmp_path / "pack_demo").exists() and not list(tmp_path.glob("*.dist-info"))


def test_a_pack_installed_another_way_is_left_alone(tmp_path):
    pack_install.install(wheel(), tmp_path)
    (tmp_path / "pack_demo-0.1.0.dist-info" / "INSTALLER").write_text("pip\n", encoding="utf-8")
    with pytest.raises(InstallError, match="another way"):
        pack_install.remove("pack-demo", tmp_path)
    with pytest.raises(InstallError, match="another way"):
        pack_install.install(wheel(), tmp_path)


def test_the_download_must_match_the_checksum_and_a_token_stays_with_its_host():
    data = wheel()
    seen = []

    def service(request):
        seen.append((request.url.host, request.headers.get("authorization")))
        if request.url.host == "releases.example.com":
            return httpx.Response(302, headers={"location": f"{WEB}files.example.com/blob"})
        return httpx.Response(200, content=data)

    client = httpx.Client(transport=httpx.MockTransport(service), follow_redirects=True)
    got = pack_install.download(RELEASE, hashlib.sha256(data).hexdigest(), token="t0ken", client=client)
    assert got == data
    assert seen == [("releases.example.com", "Bearer t0ken"), ("files.example.com", None)]
    with pytest.raises(InstallError, match="checksum"):
        pack_install.download(RELEASE, "0" * 64, client=client)
    refused = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    with pytest.raises(InstallError, match="access key") as private:
        pack_install.download(RELEASE, "0" * 64, client=refused)
    for plumbing in ("release file", "read token", "the place it is kept"):
        assert plumbing not in str(private.value)  # a person reads this: no internal terms


def test_the_install_route_uses_the_catalog_entry(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from api.app import create_app
    from engine import packs
    from tests.test_setup import make

    data = wheel()
    entry = packs.Entry(
        id="packdemo",
        name="Pack demo",
        release={"url": RELEASE, "sha256": hashlib.sha256(data).hexdigest()},
    )
    bare = packs.Entry(id="bare", name="Bare", install="Ask the publisher.")
    monkeypatch.setattr(packs, "read_feeds", lambda *a, **k: [packs.Feed(RELEASE, [entry, bare])])
    monkeypatch.setattr(pack_install, "download", lambda url, sha, token=None, client=None: data)
    place = tmp_path / "site"
    place.mkdir()
    monkeypatch.setattr(pack_install, "target", lambda: place)
    ws, cfg, store = make(tmp_path)
    store.close()
    c = TestClient(create_app(ws, cfg, "t", start_worker=False))
    c.headers["Authorization"] = "Bearer t"
    api = cfg.server.base_path.rstrip("/") + "/api"
    listed = {p["id"]: p for p in c.get(f"{api}/packs").json()["available"]}
    assert listed["packdemo"]["installable"] and not listed["bare"]["installable"]
    done = c.post(f"{api}/packs/packdemo/install")
    assert done.status_code == 200, done.text
    assert done.json() == {
        "name": "pack-demo",
        "version": "0.1.0",
        "needs_restart": True,
        "applying": None,
        "file_kept": False,
        "still_used_by": [],
        "libraries": [],
    }
    assert (place / "pack_demo" / "__init__.py").is_file()
    assert c.post(f"{api}/packs/bare/install").status_code == 409
    assert c.post(f"{api}/packs/nothing/install").status_code == 404


@pytest.fixture
def screen(tmp_path, monkeypatch):
    """The app with a catalog listing one installable add-on, the download faked, and a folder to install into."""
    from fastapi.testclient import TestClient

    from api.app import create_app
    from engine import packs
    from tests.test_setup import make

    data = wheel()
    entry = packs.Entry(
        id="packdemo",
        name="Pack demo",
        release={"url": RELEASE, "sha256": hashlib.sha256(data).hexdigest()},
    )
    monkeypatch.setattr(packs, "read_feeds", lambda *a, **k: [packs.Feed(RELEASE, [entry])])
    monkeypatch.setattr(pack_install, "download", lambda url, sha, token=None, client=None: data)
    place = tmp_path / "site"
    place.mkdir()
    monkeypatch.setattr(pack_install, "target", lambda: place)
    monkeypatch.syspath_prepend(str(place))
    ws, cfg, store = make(tmp_path)
    store.close()
    app = create_app(ws, cfg, "t", start_worker=False)
    c = TestClient(app)
    c.headers["Authorization"] = "Bearer t"
    c.made = (ws, cfg)  # type: ignore[attr-defined]  # for a test that builds the app again
    return c, cfg.server.base_path.rstrip("/") + "/api", app.state.worker, place


def test_installing_an_add_on_that_isnt_running_holds_no_work(screen):
    c, api, worker, _ = screen
    assert worker.restart_needed is None and worker.restart_for == []
    done = c.post(f"{api}/packs/packdemo/install")
    assert done.status_code == 200 and done.json()["needs_restart"] is True  # the row offers Restart now
    assert worker.restart_needed is None and worker.restart_for == []  # but nothing the app runs changed
    assert c.get(f"{api}/packs").json()["available"][0]["removable"] is True


def test_updating_an_add_on_that_is_running_waits_for_a_restart(screen, monkeypatch):
    c, api, worker, _ = screen
    monkeypatch.setattr(type(worker.store.plugins), "active", lambda self, name: name == "packdemo")
    assert c.post(f"{api}/packs/packdemo/install").status_code == 200
    assert worker.restart_needed and worker.restart_for == ["add-ons"]
    status = c.get(f"{api}/status").json()
    assert status["restart_needed"] and status["restart_for"] == ["add-ons"]


def test_removing_an_add_on_the_app_installed_holds_no_work(screen):
    c, api, worker, place = screen
    c.post(f"{api}/packs/packdemo/install")
    done = c.post(f"{api}/packs/packdemo/uninstall")
    assert done.status_code == 200, done.text
    assert done.json()["needs_restart"] is True
    assert not (place / "pack_demo").exists()
    assert worker.restart_needed is None and worker.restart_for == []
    assert c.get(f"{api}/packs").json()["available"][0]["removable"] is False


def test_removing_an_add_on_takes_a_backup_first_and_changes_nothing_when_it_cannot(screen, monkeypatch):
    from engine import backup

    c, api, worker, place = screen
    c.post(f"{api}/packs/packdemo/install")
    made: list[str] = []
    monkeypatch.setattr(backup, "backup_before", lambda ws, cfg, now=None: made.append("backup") or True)
    assert c.post(f"{api}/packs/packdemo/uninstall").status_code == 200
    assert made == ["backup"] and not (place / "pack_demo").exists()
    # With the backup failing, the add-on stays exactly as it was.
    c.post(f"{api}/packs/packdemo/install")

    def fail(ws, cfg, now=None):
        raise backup.BackupFirstFailed("Nothing was changed, because the backup made first couldn't be made.")

    monkeypatch.setattr(backup, "backup_before", fail)
    refused = c.post(f"{api}/packs/packdemo/uninstall")
    assert refused.status_code == 409 and "backup made first" in refused.json()["detail"]
    assert (place / "pack_demo" / "__init__.py").is_file()


def test_an_add_on_the_app_didnt_install_is_not_removed_from_the_screen(screen):
    c, api, worker, place = screen
    c.post(f"{api}/packs/packdemo/install")
    (place / "pack_demo-0.1.0.dist-info" / "INSTALLER").write_text("pip\n", encoding="utf-8")
    worker.restart_needed, worker.restart_for = None, []
    assert c.get(f"{api}/packs").json()["available"][0]["removable"] is False
    refused = c.post(f"{api}/packs/packdemo/uninstall")
    assert refused.status_code == 409 and "another way" in refused.json()["detail"]
    assert (place / "pack_demo" / "__init__.py").is_file()
    assert worker.restart_needed is None and worker.restart_for == []


def test_a_refused_install_says_why_in_a_sentence_and_marks_no_restart(screen, monkeypatch):
    c, api, worker, _ = screen

    def refuse(*args, **kwargs):
        raise InstallError("the file doesn't match")

    monkeypatch.setattr(pack_install, "download", refuse)
    refused = c.post(f"{api}/packs/packdemo/install")
    assert refused.status_code == 409 and refused.json()["detail"] == "The file doesn't match."
    assert worker.restart_needed is None


def test_an_add_on_turned_off_but_still_running_can_be_removed_and_work_waits_for_the_restart(screen, monkeypatch):
    c, api, worker, place = screen
    c.post(f"{api}/packs/packdemo/install")
    # Turned off in the saved settings, but this process still runs it until the restart.
    monkeypatch.setattr(type(worker.store.plugins), "active", lambda self, name: name == "packdemo")
    done = c.post(f"{api}/packs/packdemo/uninstall")
    assert done.status_code == 200, done.text
    assert not (place / "pack_demo").exists()
    assert worker.restart_needed and worker.restart_for == ["add-ons"]


def test_an_add_on_still_on_in_the_saved_settings_is_not_removed(screen):
    import yaml

    c, api, worker, place = screen
    c.post(f"{api}/packs/packdemo/install")
    path = worker.ws.config_dir / "workspace.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data.setdefault("plugins", {})["enabled"] = [*data.get("plugins", {}).get("enabled", []), "packdemo"]
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    refused = c.post(f"{api}/packs/packdemo/uninstall")
    assert refused.status_code == 409 and "Turn it off first" in refused.json()["detail"]
    assert (place / "pack_demo" / "__init__.py").is_file()


# ---- one release file that holds several add-ons -------------------------------------------------------------------


def duo_wheel(version="0.1.0"):
    """One package holding two add-ons, each with its own folder, manifest and entry point."""
    buffer = io.BytesIO()
    info = f"pack_duo-{version}.dist-info"
    with zipfile.ZipFile(buffer, "w") as z:
        for name in ("alpha", "beta"):
            z.writestr(f"pack_{name}/__init__.py", "def register(registrar):\n    pass\n")
            z.writestr(
                f"pack_{name}/plugin.yaml",
                f"name: {name}\nversion: {version}\nplugin_api: '>=0.3,<0.4'\ndescription: The {name} add-on.\n"
                f"config_schema: pack_{name}:Config\nentry: pack_{name}:register\n",
            )
        z.writestr(f"{info}/METADATA", f"Metadata-Version: 2.1\nName: pack-duo\nVersion: {version}\n")
        z.writestr(f"{info}/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        z.writestr(
            f"{info}/entry_points.txt", "[thimbleby.plugins]\nalpha = pack_alpha:register\nbeta = pack_beta:register\n"
        )
        z.writestr(f"{info}/RECORD", "")
    return buffer.getvalue()


@pytest.fixture
def duo(tmp_path, monkeypatch):
    """The app with a catalog whose two entries name the same release file, the download faked, and a folder to install
    into."""
    import importlib

    from fastapi.testclient import TestClient

    from api.app import create_app
    from engine import packs
    from tests.test_setup import make

    data = duo_wheel()
    release = {"url": RELEASE, "sha256": hashlib.sha256(data).hexdigest()}
    entries = [packs.Entry(id=name, name=f"Name of {name}", release=release) for name in ("alpha", "beta")]
    monkeypatch.setattr(packs, "read_feeds", lambda *a, **k: [packs.Feed(RELEASE, entries)])
    monkeypatch.setattr(pack_install, "download", lambda url, sha, token=None, client=None: data)
    place = tmp_path / "site"
    place.mkdir()
    monkeypatch.setattr(pack_install, "target", lambda: place)
    monkeypatch.syspath_prepend(str(place))
    importlib.invalidate_caches()
    ws, cfg, store = make(tmp_path)
    store.close()
    app = create_app(ws, cfg, "t", start_worker=False)
    c = TestClient(app)
    c.headers["Authorization"] = "Bearer t"
    return c, cfg.server.base_path.rstrip("/") + "/api", app.state.worker, place, release["sha256"]


def listing(c, api):
    view = c.get(f"{api}/packs").json()
    mine = {"alpha", "beta"}  # the workspace's own add-ons are listed too
    return {p["id"]: p for p in view["available"]}, {p["name"]: p for p in view["installed"] if p["name"] in mine}


def test_entries_that_share_one_release_file_say_so_and_both_are_installed_by_one_install(duo):
    c, api, _, place, sha = duo
    available, installed = listing(c, api)
    assert available["alpha"]["file"] == available["beta"]["file"] == sha and not installed
    assert c.post(f"{api}/packs/alpha/install").status_code == 200
    available, installed = listing(c, api)
    assert {a["installed_version"] for a in available.values()} == {"0.1.0"}  # one file, so both are here
    assert set(installed) == {"alpha", "beta"} and {i["file"] for i in installed.values()} == {sha}
    assert all(p["removable"] for p in available.values())
    assert available["alpha"]["signed_in"] is None  # not running, so nothing to say about signing in


def test_removing_one_entry_of_a_shared_file_keeps_the_file_while_another_entry_uses_it(duo):
    c, api, worker, place, _ = duo
    c.post(f"{api}/packs/alpha/install")
    kept = c.post(f"{api}/packs/alpha/uninstall")
    assert kept.status_code == 200, kept.text
    assert kept.json() == {
        "name": "pack-duo",
        "version": "0.1.0",
        "needs_restart": False,
        "applying": None,
        "file_kept": True,
        "still_used_by": ["beta"],
        "libraries": [],
    }
    assert (place / "pack_alpha" / "__init__.py").is_file() and (place / "pack_beta" / "__init__.py").is_file()
    assert worker.restart_needed is None and worker.restart_for == []
    available, installed = listing(c, api)
    assert set(installed) == {"beta"}, "the removed entry reads as not installed"
    assert available["alpha"]["installed_version"] is None and not available["alpha"]["removable"]
    assert available["beta"]["installed_version"] == "0.1.0" and available["beta"]["removable"]


def test_the_file_goes_with_the_last_entry_that_uses_it(duo):
    c, api, worker, place, _ = duo
    c.post(f"{api}/packs/alpha/install")
    c.post(f"{api}/packs/alpha/uninstall")
    last = c.post(f"{api}/packs/beta/uninstall")
    assert last.status_code == 200 and last.json()["file_kept"] is False and last.json()["needs_restart"] is True
    assert not (place / "pack_alpha").exists() and not (place / "pack_beta").exists()
    assert not list(place.glob("*.dist-info"))
    assert not pack_install.removed_entries(worker.ws.private_dir), "nothing is left marked once the file is gone"


def test_an_entry_removed_while_the_file_stayed_comes_back_with_an_install(duo):
    c, api, _, _, _ = duo
    c.post(f"{api}/packs/alpha/install")
    c.post(f"{api}/packs/alpha/uninstall")
    assert c.post(f"{api}/packs/alpha/install").status_code == 200
    available, installed = listing(c, api)
    assert set(installed) == {"alpha", "beta"} and available["alpha"]["installed_version"] == "0.1.0"


def test_an_entry_that_is_on_is_not_removed_and_the_file_stays_for_it(duo):
    import yaml

    c, api, worker, place, _ = duo
    c.post(f"{api}/packs/alpha/install")
    path = worker.ws.config_dir / "workspace.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data.setdefault("plugins", {})["enabled"] = [*data.get("plugins", {}).get("enabled", []), "beta"]
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    refused = c.post(f"{api}/packs/beta/uninstall")
    assert refused.status_code == 409 and "Turn it off first" in refused.json()["detail"]
    kept = c.post(f"{api}/packs/alpha/uninstall").json()  # beta is on and uses the file
    assert kept["file_kept"] and kept["still_used_by"] == ["beta"]
    assert (place / "pack_beta" / "__init__.py").is_file()


def test_the_install_command_puts_an_add_on_file_in_place(tmp_path, monkeypatch, capsys):
    from engine.cli import main

    place = tmp_path / "site"
    place.mkdir()
    monkeypatch.setattr(pack_install, "target", lambda: place)
    file = tmp_path / "pack_demo-0.1.0-py3-none-any.whl"
    file.write_bytes(wheel())
    assert main(["install", str(file)]) == 0
    assert (place / "pack_demo" / "__init__.py").is_file()
    assert "Installed pack-demo 0.1.0" in capsys.readouterr().out
    assert pack_install.installed_here("pack-demo", place)


def test_the_install_command_refuses_a_file_that_needs_compiling_and_a_missing_file(tmp_path, monkeypatch, capsys):
    from engine.cli import main

    monkeypatch.setattr(pack_install, "target", lambda: tmp_path)
    native = tmp_path / "native.whl"
    native.write_bytes(wheel(tag="cp312-cp312-macosx_11_0_arm64", purelib="false"))
    assert main(["install", str(native)]) == 1
    assert "pure Python" in capsys.readouterr().err
    assert main(["install", str(tmp_path / "nothing.whl")]) == 1


def test_an_add_on_installed_where_the_app_can_swap_itself_is_taken_in_at_once(screen):
    """Installing is the person's own act: where the app can replace itself in place, it does so at once, and the
    screen asks for no restart (the wait the person had after downloading an add-on)."""
    from fastapi.testclient import TestClient

    from api.app import create_app

    c, api, _, place = screen
    asked: list[bool] = []
    ws, cfg = c.made
    able = TestClient(create_app(ws, cfg, "t", start_worker=False, on_restart=lambda: asked.append(True)))
    able.headers["Authorization"] = "Bearer t"
    done = able.post(f"{api}/packs/packdemo/install")
    assert done.status_code == 200, done.text
    assert done.json()["needs_restart"] is False and done.json()["applying"] is True
    assert (place / "pack_demo").exists()
    worker = able.app.state.worker
    assert asked == [] and worker.restart_requested  # asked for; it starts between requests, never inside the install
    assert worker.restart_due() and asked == [True]
    able.close()


def test_an_app_built_again_imports_its_add_ons_afresh(tmp_path, monkeypatch):
    """The previous app has stopped when the next is built in the same process, so a module it loaded from the add-ons
    folder is dropped (an updated add-on's new files are used); the app's own modules stay."""
    import sys
    import types

    from engine import addons

    root = tmp_path / "addons"
    place = root / addons.SITE
    place.mkdir(parents=True)
    old = types.ModuleType("journey_old_addon")
    old.__file__ = str(place / "journey_old_addon" / "__init__.py")
    own = types.ModuleType("journey_own_module")
    own.__file__ = str(tmp_path / "elsewhere.py")
    monkeypatch.setitem(sys.modules, "journey_old_addon", old)
    monkeypatch.setitem(sys.modules, "journey_own_module", own)
    monkeypatch.setattr(sys, "path", list(sys.path))
    addons.activate(str(root))  # beside an app still running, nothing it loaded is dropped
    assert sys.modules["journey_old_addon"] is old
    addons.activate(str(root), fresh=True)
    assert "journey_old_addon" not in sys.modules
    assert sys.modules["journey_own_module"] is own


def test_an_install_the_screen_turns_on_next_asks_for_no_swap_and_a_swap_on_its_way_asks_nothing_of_the_person(screen):
    """Setup's Connect installs and then turns on: only the turn-on is taken in, so the swap never cuts off its
    request. And while a swap is on its way, the status offers no "Restart now"."""
    from fastapi.testclient import TestClient

    from api.app import create_app

    c, api, _, _ = screen
    ws, cfg = c.made
    able = TestClient(create_app(ws, cfg, "t", start_worker=False, on_restart=lambda: None))
    able.headers["Authorization"] = "Bearer t"
    done = able.post(f"{api}/packs/packdemo/install", params={"then_on": "true"})
    assert done.status_code == 200, done.text
    assert not done.json()["applying"] and not able.app.state.worker.restart_requested
    worker = able.app.state.worker
    worker.restart_needed, worker.restart_for = "add-ons", ["add-ons"]
    assert able.get(f"{api}/status").json()["restart_needed"]
    worker.request_restart()
    status = able.get(f"{api}/status").json()
    assert status["restart_needed"] is None and status["restart_for"] == []
    able.close()


# ---- an update that fails leaves the earlier version installed ----------------------------------------------------


def versioned(version, text=None):
    """The made-up add-on at a version, its package file saying which."""
    from tests.test_pack_libraries import built

    return built("pack-demo", version, files={"pack_demo/__init__.py": text or f"VERSION = {version!r}\n"})


def still_one_point_oh(place):
    assert pack_install.installed_here("pack-demo", place)
    assert (place / "pack_demo" / "__init__.py").read_text(encoding="utf-8") == "VERSION = '1.0'\n"
    assert [p.name for p in place.glob("*.dist-info")] == ["pack_demo-1.0.dist-info"]
    assert not [p for p in place.parent.iterdir() if ".staging-" in p.name or ".aside-" in p.name]


def test_a_write_failure_while_updating_leaves_the_earlier_version_installed_and_says_so(tmp_path, monkeypatch):
    """The disk fills while 1.1 is written over 1.0: 1.0 stays installed, whole, and the message saying nothing was
    changed is true."""
    import errno

    place = tmp_path / "site"
    place.mkdir()
    pack_install.install(versioned("1.0"), place)

    def full(*_a, **_k):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(pack_install.shutil, "copyfileobj", full)
    with pytest.raises(InstallError, match="nothing was changed"):
        pack_install.install(versioned("1.1"), place)
    still_one_point_oh(place)


@pytest.mark.parametrize("fails_at", [1, 3, 5])
def test_a_failure_while_the_new_files_are_moved_in_puts_the_earlier_version_back(tmp_path, monkeypatch, fails_at):
    """A file held by another program (the earlier version moved aside, or the new one moved in) fails the swap
    part-way: every change is taken back and 1.0 is installed as it was."""
    place = tmp_path / "site"
    place.mkdir()
    pack_install.install(versioned("1.0"), place)
    real, calls = os.replace, []

    def held(source, goal):
        if ".staging-" in str(goal) or (".staging-" not in str(source) and ".aside-" not in str(goal)):
            return real(source, goal)  # a small file written whole, in the staging folder or not part of the swap
        if (source, goal) not in calls:  # the same move tried again meets the same program
            calls.append((source, goal))
        if calls.index((source, goal)) == fails_at - 1:
            raise PermissionError("the file is held by another program")
        return real(source, goal)

    monkeypatch.setattr(state_file, "REPLACE_WAITS", (0, 0))
    monkeypatch.setattr(os, "replace", held)
    with pytest.raises(InstallError, match="nothing was changed"):
        pack_install.install(versioned("1.1"), place)
    monkeypatch.setattr(os, "replace", real)
    still_one_point_oh(place)
    assert pack_install.install(versioned("1.1"), place).version == "1.1"  # and the update works once it can


def test_a_failed_move_into_the_new_metadata_folder_leaves_no_folder_and_the_add_on_can_still_be_updated(
    tmp_path, monkeypatch
):
    """The first file of the new version's metadata fails to move in: the folder made for it is taken back too, so the
    add-on is still seen as installed from here, and updating and removing it still work."""
    place = tmp_path / "site"
    place.mkdir()
    pack_install.install(versioned("1.0"), place)
    before = sorted(p.name for p in place.iterdir())
    real = os.replace

    def held(source, goal):
        moved_in = ".staging-" in str(source) and ".staging-" not in str(goal)
        if moved_in and Path(goal).parent.name.endswith("-1.1.dist-info"):
            raise OSError(5, "Input/output error")
        return real(source, goal)

    monkeypatch.setattr(os, "replace", held)
    with pytest.raises(InstallError, match="nothing was changed"):
        pack_install.install(versioned("1.1"), place)
    monkeypatch.setattr(os, "replace", real)
    assert sorted(p.name for p in place.iterdir()) == before
    assert pack_install.installed_here("pack-demo", place)
    assert pack_install.install(versioned("1.1"), place).version == "1.1"


def test_a_metadata_folder_left_part_written_never_hides_the_installed_one(tmp_path, monkeypatch):
    """An empty metadata folder beside the real one, left by an earlier fault, doesn't make the add-on look installed
    another way."""
    place = tmp_path / "site"
    place.mkdir()
    pack_install.install(versioned("1.0"), place)
    empty = place / "pack_demo-1.1.dist-info"
    empty.mkdir()
    real_glob = Path.glob
    # The part-written folder is listed first, as a file system may list it.
    monkeypatch.setattr(Path, "glob", lambda self, pattern: sorted(real_glob(self, pattern), key=lambda p: p != empty))
    assert pack_install.installed_here("pack-demo", place)


def test_a_retry_rewrites_a_library_whose_recorded_files_are_missing(tmp_path):
    """An earlier try left a library's metadata but not its package file: the next install writes it again instead of
    only recording that the add-on uses it."""
    from tests.test_pack_libraries import HERE, built

    place = tmp_path / "site"
    place.mkdir()
    pack_install.install(versioned("1.0"), place, [built("alpha-lib")], fits=HERE)
    pack_install.install(built("pack-other", "1.0"), place, [built("alpha-lib")], fits=HERE)
    (place / "alpha_lib" / "__init__.py").unlink()
    pack_install.install(versioned("1.1"), place, [built("alpha-lib")], fits=HERE)
    assert (place / "alpha_lib" / "__init__.py").read_text(encoding="utf-8") == "VALUE = 1\n"
    required = (place / "alpha_lib-1.0.0.dist-info" / pack_install.REQUIRED_BY).read_text(encoding="utf-8").split()
    assert required == ["pack-demo", "pack-other"]


def test_the_install_route_answers_a_disk_fault_in_plain_words(screen, monkeypatch):
    """A fault reading or writing the add-ons folder that reaches the route is an answer the screen can show, not a
    server error."""
    c, api, _, _ = screen

    def broken(*_a, **_k):
        raise PermissionError("access denied")

    monkeypatch.setattr(pack_install, "install", broken)
    done = c.post(f"{api}/packs/packdemo/install")
    assert done.status_code == 409
    assert "couldn't be written" in done.json()["detail"] and "access denied" not in done.json()["detail"]


def test_a_remove_that_fails_part_way_puts_back_what_it_took(tmp_path, monkeypatch):
    """A file held by another program stops a remove part-way: the add-on is installed as it was, and the message says
    nothing was changed."""
    place = tmp_path / "site"
    place.mkdir()
    pack_install.install(versioned("1.0"), place)
    real, calls = os.replace, []

    def held(source, goal):
        if ".aside-" in str(goal):
            if goal not in calls:  # the same move tried again meets the same program
                calls.append(goal)
            if calls.index(goal) == 1:
                raise PermissionError("the file is held by another program")
        return real(source, goal)

    monkeypatch.setattr(state_file, "REPLACE_WAITS", (0, 0))
    monkeypatch.setattr(os, "replace", held)
    with pytest.raises(InstallError, match="nothing was changed"):
        pack_install.remove("pack-demo", place)
    monkeypatch.setattr(os, "replace", real)
    still_one_point_oh(place)


@pytest.mark.parametrize(
    "manifest, problem",
    [
        ("name: packdemo\nversion: [0.1\n", "can't be read"),
        ("name: packdemo\n", "doesn't fit"),
        (None, "comes without the file that describes it"),
    ],
    ids=["not-yaml", "missing-fields", "missing"],
)
def test_an_add_on_whose_manifest_cant_be_used_is_refused_before_anything_is_written(tmp_path, manifest, problem):
    """The release's own plugin.yaml is read and checked before the install writes anything, so an add-on the app
    couldn't run never lands in the add-ons folder."""
    place = tmp_path / "site"
    place.mkdir()
    data = wheel(extra={"pack_demo/plugin.yaml": manifest}) if manifest else wheel_without_manifest()
    with pytest.raises(InstallError, match=problem):
        pack_install.install(data, place)
    assert list(place.iterdir()) == []


def wheel_without_manifest():
    """The made-up add-on's wheel with every file but its plugin.yaml."""
    source = zipfile.ZipFile(io.BytesIO(wheel()))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for item in source.infolist():
            if item.filename != "pack_demo/plugin.yaml":
                z.writestr(item, source.read(item))
    return buffer.getvalue()
