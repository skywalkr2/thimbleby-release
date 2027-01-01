"""The installers' build files (TB2): the version rules, the folders a frozen app carries, the entry that starts the
app, both specs, the installer's policy, the pinned tools and the one release workflow. These are structural checks;
the frozen start itself is proved by `deploy/desktop/build_support/smoke_frozen.py`, which the workflow runs on every
build."""

import importlib.metadata
import json
import os
import re
import runpy
import shutil
import sqlite3
import subprocess
import sys
import types
from datetime import date, timedelta
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest
import yaml

from tests.platforms import WINDOWS

REPO = Path(__file__).resolve().parents[1]
BUILD = REPO / "deploy" / "desktop" / "build_support"
sys.path.insert(0, str(BUILD))

import release_tools  # noqa: E402
from build_model import BUNDLED_FOLDERS, bundled_data, release_versions  # noqa: E402


@pytest.mark.parametrize(
    "tag,display,numeric",
    [
        ("v1.2.3", "1.2.3", "1.2.3"),
        ("v0.1.0rc1", "0.1.0rc1", "0.1.0"),
        ("v1.2.3a2", "1.2.3a2", "1.2.3"),
        ("v1.2.3.post1", "1.2.3.post1", "1.2.3"),
    ],
)
def test_release_versions(tag, display, numeric):
    assert release_versions(tag) == (display, numeric)


@pytest.mark.parametrize(
    "tag", ["1.2.3", "v1.2", "v1.2.3.4", "v1.2.3+local", "v1!1.2.3", "v1.2.3\nX=bad", "v65536.0.0", "vnext", ""]
)
def test_invalid_tags(tag):
    with pytest.raises(ValueError):
        release_versions(tag)


@pytest.mark.parametrize("root", [PurePosixPath("/fictional/repo"), PureWindowsPath(r"C:\fictional\repo")])
def test_data_folder_layout(root):
    result = bundled_data(root)
    folders = tuple(destination for _, destination in result)
    assert folders[: len(BUNDLED_FOLDERS)] == BUNDLED_FOLDERS
    assert all(source == str(root / destination) for source, destination in result[: len(BUNDLED_FOLDERS)])
    # The rest is the evaluation corpus's allowlist (tests/test_evaluation_corpus.py), under the internal resources.
    assert all(f.startswith("engine/_shipped/evaluation-corpus/") for f in folders[len(BUNDLED_FOLDERS) :])


def test_every_bundled_folder_is_in_the_repository_and_nothing_made_up_is_bundled():
    for folder in BUNDLED_FOLDERS:
        if folder != "web/dist":  # built before a freeze
            assert (REPO / folder).is_dir() and any((REPO / folder).rglob("*")), folder
    # Only the allowlisted evaluation corpus is bundled from a fictional workspace, as internal resources and not as a
    # workspace (`evaluation_corpus.yaml`, tests/test_evaluation_corpus.py).
    assert not any(f.startswith(("workspaces", "plugins/example")) for f in BUNDLED_FOLDERS)
    assert not any(d.startswith("workspaces") for _, d in bundled_data(REPO))
    # No add-on is bundled but the kit's templates: the carriers and the arrival-day lookup are the core's own.
    assert not any(f.startswith("plugins/parcels") for f in BUNDLED_FOLDERS)
    # The folders of non-code files inside `engine/` are all there, so no data file is missing in a frozen app.
    holding = {
        path.parent.relative_to(REPO).parts[:3]
        for path in (REPO / "engine").rglob("*")
        if path.is_file() and path.suffix in {".yaml", ".md", ".json"} and "__pycache__" not in path.parts
    }
    bundled = {tuple(f.split("/")) for f in BUNDLED_FOLDERS if f.startswith("engine/")}
    assert all(any(h[: len(b)] == b for b in bundled) for h in holding), sorted(holding)


def test_opened_with_nothing_typed_the_frozen_entry_starts_the_app_and_with_arguments_runs_the_command(monkeypatch):
    calls = []
    engine = types.ModuleType("engine")
    cli = types.ModuleType("engine.cli")
    desktop = types.ModuleType("engine.desktop")
    cli.main = lambda: calls.append("command") or 37
    desktop.main = lambda: calls.append("desktop") or 0
    made_up = types.ModuleType("engine.made_up")
    made_up.hide_made_up = lambda: calls.append("made_up_hidden")
    engine.cli, engine.desktop, engine.made_up = cli, desktop, made_up
    for name, module in (
        ("engine", engine),
        ("engine.cli", cli),
        ("engine.desktop", desktop),
        ("engine.made_up", made_up),
    ):
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr("multiprocessing.freeze_support", lambda: calls.append("freeze_support"))
    for argv, code, ran in (
        (["Thimbleby"], 0, "desktop"),
        (["Thimbleby", "--at-login"], 0, "desktop"),
        (["Thimbleby", "--find-program", "agent-program"], 0, "desktop"),
        (["Thimbleby", "serve", "-w", "x"], 37, "command"),
    ):
        calls.clear()
        monkeypatch.setattr(sys, "argv", argv)
        with pytest.raises(SystemExit) as result:
            runpy.run_path(str(BUILD / "launcher.py"), run_name="__main__")
        assert result.value.code == code and calls == ["freeze_support", "made_up_hidden", ran]


@pytest.mark.parametrize("filename,system", [("thimbleby_macos.spec", "darwin"), ("thimbleby_windows.spec", "win32")])
def test_specs_preserve_resources_and_disable_console(monkeypatch, tmp_path, filename, system):
    observed = {}
    data = list(bundled_data(REPO))
    notices = tmp_path / "THIRD-PARTY-NOTICES.txt"
    notices.write_text("the notices", encoding="utf-8")
    (tmp_path / "dist" / "Thimbleby").mkdir(parents=True)
    common = types.ModuleType("freeze_common")

    def inputs(actual_root, actual_system):
        assert actual_root == REPO and actual_system == system
        return {
            "datas": data,
            "hiddenimports": ["engine.cli"],
            "architecture": "arm64",
            "version": "0.1.0",
            "numeric_version": "0.1.0",
            "build": "131",
            "icon": "the-icon-file",
            "notices": str(notices),
        }

    common.freeze_inputs = inputs
    monkeypatch.setitem(sys.modules, "freeze_common", common)
    monkeypatch.setattr(sys, "path", list(sys.path))

    def analysis(*args, **kwargs):
        observed["analysis"] = (args, kwargs)
        return types.SimpleNamespace(pure=(), scripts=(), binaries=(), datas=data)

    def executable(*args, **kwargs):
        observed["exe"] = kwargs
        return object()

    def bundle(*args, **kwargs):
        observed["bundle"] = kwargs
        return object()

    runpy.run_path(
        str(BUILD / filename),
        init_globals={
            "SPECPATH": str(BUILD),
            "DISTPATH": str(tmp_path / "dist"),
            "Analysis": analysis,
            "PYZ": lambda *args: object(),
            "EXE": executable,
            "COLLECT": lambda *args, **kwargs: object(),
            "BUNDLE": bundle,
        },
    )
    args, kwargs = observed["analysis"]
    assert kwargs["datas"] == data
    assert args[0] == [str(BUILD / "launcher.py")] and (BUILD / "launcher.py").is_file()
    assert all(Path(hook).is_file() for hook in kwargs["runtime_hooks"])
    assert observed["exe"]["console"] is False
    assert observed["exe"]["exclude_binaries"] is True
    assert observed["exe"]["upx"] is False
    assert observed["exe"]["name"] == "Thimbleby"
    assert observed["exe"]["icon"] == "the-icon-file"
    if system == "darwin":
        assert observed["exe"]["target_arch"] == "arm64"
        assert observed["exe"]["codesign_identity"] is None
        assert observed["bundle"]["name"] == "Thimbleby.app"
        assert observed["bundle"]["icon"] == "the-icon-file"
        # The About window reads "Version 0.1.0 (131)".
        about = observed["bundle"]["info_plist"]
        assert (about["CFBundleShortVersionString"], about["CFBundleVersion"]) == ("0.1.0", "131")
        assert observed["bundle"]["bundle_identifier"] == "app.thimbleby.desktop"
    else:
        assert observed["exe"]["contents_directory"] == "_internal"
        # S-1876: the third-party notices also sit beside the program in the installed folder.
        assert (tmp_path / "dist" / "Thimbleby" / notices.name).read_text(encoding="utf-8") == "the notices"


def test_the_freeze_looks_for_the_thimbleby_command_and_collects_what_is_loaded_by_name():
    text = (BUILD / "freeze_common.py").read_text(encoding="utf-8")
    assert 'name="thimbleby"' in text and 'name="cockpit"' not in text
    # truststore: AI calls trust the computer's own certificates through it, by modules chosen per system at import.
    for package in ("api", "plugins.kit", "uvicorn", "pystray", "webview", "truststore"):
        assert f'"{package}"' in text
    assert "plugins.example" not in text
    # The window library's script files, which put the bridge into each page: without them, nothing in the page can
    # reach the app on the Mac, and the build refuses to go on.
    assert 'collect_data_files("webview", includes=["js/**/*"])' in text
    assert "script files were not found" in text


def test_the_build_files_carry_the_new_names_only():
    for path in [*BUILD.glob("*.spec"), BUILD / "windows.iss"]:
        assert "cockpit" not in path.read_text(encoding="utf-8").lower(), path.name
    assert not list(BUILD.glob("cockpit_*"))
    assert "AppId={{8B79A062-067C-46D5-94D7-A27CBAA00C33}" in (BUILD / "windows.iss").read_text(encoding="utf-8")


def workflow():
    return yaml.safe_load((REPO / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))


def test_the_releases_checks_run_on_the_python_the_installers_embed():
    """The tests a tag runs before anything is released use the interpreter the desktop builds freeze, not another."""
    flow = workflow()
    embedded = flow["env"]["PYTHON_VERSION"]
    package = flow["jobs"]["package"]["steps"]
    [uv] = [step for step in package if str(step.get("uses", "")).startswith("astral-sh/setup-uv@")]
    assert uv["with"]["python-version"] in (embedded, "${{ env.PYTHON_VERSION }}")
    assert any("uv run pytest" in str(step.get("run", "")) for step in package)
    desktop = flow["jobs"]["desktop"]["steps"]
    [python] = [step for step in desktop if str(step.get("uses", "")).startswith("actions/setup-python@")]
    assert python["with"]["python-version"] == "${{ env.PYTHON_VERSION }}"


@pytest.mark.skipif(sys.platform == "win32", reason="runs lines of the release step, which runs on Linux, in bash")
def test_the_install_page_names_the_installers_that_are_built_and_their_checksum_files(tmp_path):
    """S-2885: the number, a row for each and the checksum files' names keep in step with the systems built."""
    page = (REPO / "docs" / "install.md").read_text(encoding="utf-8")
    targets = [item["target"] for item in json.loads((BUILD / "targets.json").read_text(encoding="utf-8"))["include"]]
    count = {1: "one installer,", 2: "two installers,", 3: "three installers,"}[len(targets)]
    assert f"Each version's {count}" in page
    assert re.findall(r"^\| `Thimbleby-<version>-(\w+-\w+)[.-]", page, re.M) == targets
    # The release names each checksum file after the whole folder the build kept its installer in, so the page's names
    # are made from that folder's name as the workflow gives it, by the lines that rename the files.
    flow = workflow()
    kept = next(
        s["with"]["name"]
        for s in flow["jobs"]["desktop"]["steps"]
        if str(s.get("with", {}).get("name", "")).endswith("-unsigned")
    )
    folders = [
        kept.replace("${{ env.APP_VERSION }}", "0.1.0").replace("${{ matrix.target }}", target) for target in targets
    ]
    attach = next(s["run"] for s in flow["jobs"]["attach"]["steps"] if "SHA256SUMS" in s.get("run", ""))
    for folder in folders:
        (tmp_path / "installers" / folder).mkdir(parents=True)
        (tmp_path / "installers" / folder / "SHA256SUMS.txt").write_text("a sum", encoding="utf-8")
    loop = re.search(r"^for dir in .*?^done$", attach, re.M | re.S)
    subprocess.run(["bash", "-euc", "files=()\n" + loop.group(0)], cwd=tmp_path, check=True)
    made = {p.name.replace("0.1.0", "<version>") for p in (tmp_path / "installers").glob("SHA256SUMS*")}
    assert len(made) == len(targets)
    assert set(re.findall(r"`(SHA256SUMS[^`]*)`", page)) == {"SHA256SUMS.txt", *made}


def test_one_release_workflow_builds_the_package_and_the_installers_from_a_tag_or_by_hand():
    flow = workflow()
    # YAML reads `on` as true. The private repository starts it only by hand and the public release repository's copy
    # also on a tag (tests/private/test_export.py checks each); the release step needs a tag.
    assert "workflow_dispatch" in flow[True]
    assert flow["permissions"] == {"contents": "read"}
    # It makes the draft release, and reads how the tagged commit's own checks ended.
    assert flow["jobs"]["package"]["permissions"] == {"contents": "write", "actions": "read"}
    assert "permissions" not in flow["jobs"]["desktop"]  # a build never writes to the repository
    assert flow["jobs"]["desktop"]["needs"] == "package"
    # The targets live in one file, and the package job hands the chosen ones on. The Mac installer is for an Apple chip
    # only: no Intel Mac is built (S-1875).
    assert flow["jobs"]["desktop"]["strategy"]["matrix"] == "${{ fromJSON(needs.package.outputs.targets) }}"
    matrix = json.loads((BUILD / "targets.json").read_text(encoding="utf-8"))["include"]
    assert {(item["target"], item["runner"], item["python_arch"], item.get("tag_only", False)) for item in matrix} == {
        ("macos-arm64", "macos-15", "arm64", False),
        ("windows-x64", "windows-2022", "x64", False),
    }
    assert all((REPO / item["spec"]).is_file() for item in matrix)
    checks = next(step for step in flow["jobs"]["package"]["steps"] if step.get("name") == "Checks")
    assert checks["if"] == "github.ref_type == 'tag'"
    # Publishing is never part of a build: a tag makes a draft release that a person publishes by hand, the package job
    # starts it, and the attach job adds the installers to it, for a tag only.
    steps = flow["jobs"]["package"]["steps"]
    release = next(step for step in steps if "gh release create" in step.get("run", ""))
    assert release["if"] == "github.ref_type == 'tag'" and "--draft" in release["run"]
    attach = flow["jobs"]["attach"]
    assert attach["needs"] == ["package", "desktop", "manifest"]
    assert attach["if"] == "${{ !cancelled() && github.ref_type == 'tag' && needs.manifest.result == 'success' }}"
    assert not any("release create" in step.get("run", "") or "edit" in step.get("run", "") for step in attach["steps"])
    wrote = re.compile(r"gh release (?!list|download)")
    assert not any(wrote.search(step.get("run", "")) for step in flow["jobs"]["desktop"]["steps"])
    assert any("smoke_frozen.py" in step.get("run", "") for step in flow["jobs"]["desktop"]["steps"])


def test_the_release_signs_its_list_of_files_and_a_tag_with_no_key_fails_while_a_run_by_hand_says_it_is_unsigned():
    """H5-28, signed releases: the list of installers is made once every build has ended (of the installers that
    passed, S-1875), signed with a key read from a repository secret, and attached with them; a tag never makes a
    release the app could not check."""
    flow = workflow()
    package = flow["jobs"]["package"]["steps"]
    names = [step.get("name", "") for step in package]
    early = next(step for step in package if "A tag needs the key" in step.get("name", ""))
    assert early["if"] == "github.ref_type == 'tag'" and "exit 1" in early["run"]
    assert early["env"] == {"RELEASE_SIGNING_KEY": "${{ secrets.RELEASE_SIGNING_KEY }}"}
    assert names.index(early["name"]) < names.index("Build the package")  # before anything is built
    job = flow["jobs"]["manifest"]
    assert job["needs"] == ["package", "desktop"] and "permissions" not in job
    made = next(step for step in job["steps"] if "release_manifest.py make" in step.get("run", ""))
    sign = next(step for step in job["steps"] if "release_manifest.py sign" in step.get("run", ""))
    assert job["steps"].index(made) < job["steps"].index(sign)
    assert sign["env"]["RELEASE_SIGNING_KEY"] == "${{ secrets.RELEASE_SIGNING_KEY }}"
    missing, signing = sign["run"].split("PUBLIC=", 1)
    assert 'if [ "$TAGGED" = "true" ]; then' in missing and "exit 1" in missing  # a tag with no key fails
    assert "::notice::" in missing and "not signed" in missing and "exit 0" in missing  # a run by hand says so
    assert '--public "$PUBLIC"' in signing  # the key must be the pair of the one the app carries
    # The key is never printed, passed as an argument or written to a file by the workflow.
    text = (REPO / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert text.count("secrets.RELEASE_SIGNING_KEY") == 2 and 'echo "$RELEASE_SIGNING_KEY"' not in text
    attach = next(step for step in flow["jobs"]["attach"]["steps"] if "gh release upload" in step.get("run", ""))
    assert "test -s manifest/RELEASE-MANIFEST.json.sig" in attach["run"]
    assert "manifest/RELEASE-MANIFEST.json manifest/RELEASE-MANIFEST.json.sig" in attach["run"]
    replace = next(step for step in package if "release_key:" in step.get("run", ""))
    assert replace["env"]["RELEASE_KEY"] == "${{ vars.RELEASE_KEY }}"  # the public half is a variable, never a secret


def key_checked_before_anything_is_packed(flow: dict) -> None:
    """The release workflow fills in the catalog's key, checks it, and only then packs."""
    steps = [step.get("run", "") for step in flow["jobs"]["package"]["steps"]]
    filled, checked, packed = (
        next(i for i, run in enumerate(steps) if words in run)
        for words in ("s|^pack_catalog_key:", "release_tools.py catalog-key", "uv build --wheel")
    )
    assert filled < checked < packed


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the job that fills the facts in runs on Linux")
def test_a_key_pasted_with_a_line_break_after_it_still_fills_in_the_builds_facts(tmp_path):
    """The build runs its own step on variables as a person saves them: a line break or a space at the end, two keys."""
    steps = workflow()["jobs"]["package"]["steps"]
    step = next(s for s in steps if "s|^pack_catalog_key:" in s.get("run", ""))
    (tmp_path / "catalog").mkdir()
    shutil.copy(REPO / "catalog" / "product.yaml", tmp_path / "catalog" / "product.yaml")
    first, spare, own = (f"{n}{'A' * 41}/=" for n in "123")
    done = subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        cwd=tmp_path,
        env={
            **os.environ,
            "RELEASE_KEY": f"{first}  {spare}\r\n",
            "PACK_CATALOG_KEY": f" {own}\n",
            "PACK_CATALOG": "",
            "FEEDBACK_TO": "\r\n",
        },
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    facts = yaml.safe_load((tmp_path / "catalog" / "product.yaml").read_text(encoding="utf-8"))
    assert facts["release_key"] == f"{first} {spare}"
    assert facts["pack_catalog_key"] == own
    assert facts["feedback_to"] is None  # nothing was given, so the shipped fact stays


def test_a_tag_stops_when_the_catalog_key_is_missing_or_is_not_a_key(tmp_path):
    """S-1486: the job runs the check on the facts it will ship, after the repository's variables filled them in."""
    import base64

    facts = (REPO / "catalog" / "product.yaml").read_text(encoding="utf-8")
    script = tmp_path / "deploy" / "desktop" / "build_support" / "release_tools.py"
    shutil.copytree(BUILD, script.parent, ignore=shutil.ignore_patterns("locks", "__pycache__"))
    (tmp_path / "engine").symlink_to(REPO / "engine")
    (tmp_path / "catalog").mkdir()

    def check(key: str, tagged: str):
        filled = re.sub(r"(?m)^pack_catalog_key:.*", f'pack_catalog_key: "{key}"', facts)
        (tmp_path / "catalog" / "product.yaml").write_text(filled, encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(script), "catalog-key"],
            env={**os.environ, "TAGGED": tagged},
            capture_output=True,
            text=True,
            timeout=60,
        )

    good, short = (base64.b64encode(bytes(n)).decode() for n in (32, 31))
    assert check(good, "true").returncode == 0 and check(good, "false").returncode == 0
    for key in ("", short, "not a key"):
        stopped = check(key, "true")
        assert stopped.returncode == 1 and "PACK_CATALOG_KEY" in stopped.stdout, key
    by_hand = check("", "false")
    assert by_hand.returncode == 0 and by_hand.stdout.startswith("::warning::")
    assert check(short, "false").returncode == 1
    key_checked_before_anything_is_packed(workflow())


def test_a_release_stops_on_ai_prices_nobody_looked_at_for_a_month_and_says_which_page_to_read():
    prices = (REPO / "catalog" / "ai-prices.yaml").read_text(encoding="utf-8")
    service, listed = next(iter(yaml.safe_load(prices)["services"].items()))
    checked = date.fromisoformat(str(listed["checked"]))
    release_tools.check_prices(prices, checked + timedelta(days=30))
    said = re.escape(f"{service}: checked 31 days ago; compare it with {listed['page']}")
    with pytest.raises(ValueError, match=said):
        release_tools.check_prices(prices, checked + timedelta(days=31))
    package = workflow()["jobs"]["package"]["steps"]
    order = [
        next(i for i, s in enumerate(package) if w in str(s.get("run"))) for w in ("ai-prices", "uv build --wheel")
    ]
    assert order == sorted(order), "the prices are looked at before anything is built"


def test_every_action_in_the_workflow_is_pinned_by_commit_hash():
    uses = [step["uses"] for job in workflow()["jobs"].values() for step in job["steps"] if "uses" in step]
    assert uses
    for action in uses:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[a-f0-9]{40}", action), action


def test_the_pinned_python_is_one_the_runners_can_install_and_the_locks_were_made_for_it():
    version = workflow()["env"]["PYTHON_VERSION"]
    assert re.fullmatch(r"3\.\d+\.\d+", version)
    for lock in (BUILD / "locks").glob("*.txt"):
        assert f"--python-version {'.'.join(version.split('.')[:2])} " in lock.read_text(encoding="utf-8"), lock.name


@pytest.mark.parametrize("target", ["macos-arm64", "windows-x64", "linux-x64"])
def test_each_lock_is_complete_and_hashed(target):
    text = (BUILD / "locks" / f"{target}.txt").read_text(encoding="utf-8")
    blocks = re.split(r"\n(?=[A-Za-z0-9][\w.-]*==)", text)
    pinned = [b for b in blocks if re.match(r"[A-Za-z0-9][\w.-]*==", b)]
    assert pinned
    for block in pinned:
        assert "--hash=sha256:" in block, block.splitlines()[0]
    names = {b.split("==")[0].lower() for b in pinned}
    # The app's own libraries, the tray, the build backend the source install needs, and the freezer, at its pin.
    assert {"fastapi", "uvicorn", "pillow", "hatchling", "pyinstaller"} <= names
    # AI calls trust the computer's own certificates (the Mac's keychain, the Windows store) through this library.
    assert "truststore" in names
    # The window is the system's web view on the Mac and Windows; the Mac's menu-bar item is made with PyObjC and the
    # Windows tray is pystray (a Linux lock only tries the frozen start, with a stand-in window).
    assert ("pywebview" in names) == (target != "linux-x64")
    assert ("pystray" in names) == (not target.startswith("macos"))
    assert ("pyobjc-framework-cocoa" in names) == target.startswith("macos")
    assert "pyinstaller==6.22.3" in text and "thimbleby" not in names
    assert (target.startswith("windows")) == ("pywin32-ctypes" in names)
    assert (target.startswith("macos")) == ("macholib" in names)
    # The disk image's window is laid out by this library, which only the Mac builds use.
    assert (target.startswith("macos")) == ("dmgbuild" in names)


def _name(raw: str) -> str:
    """A library's name as package indexes compare them (PEP 503)."""
    return re.sub(r"[-_.]+", "-", raw).lower()


def _pins(lock: Path) -> dict[str, str]:
    return {
        _name(found.group(1)): found.group(2)
        for found in re.finditer(r"^([A-Za-z0-9][\w.-]*)==([^\s;\\]+)", lock.read_text(encoding="utf-8"), re.MULTILINE)
    }


@pytest.mark.parametrize("lock", sorted((BUILD / "locks").glob("*.txt")), ids=lambda p: p.stem)
def test_each_installer_ships_the_versions_the_tests_ran_on(lock):
    """Every library an installer's lock shares with `uv.lock` (what the tests, the gate and the command-line install
    use) is at the same version: a tester gets the versions the tests ran on (design 11)."""
    import tomllib

    tested = {
        _name(package["name"]): package["version"]
        for package in tomllib.loads((REPO / "uv.lock").read_text(encoding="utf-8"))["package"]
        if "version" in package
    }
    shipped = _pins(lock)
    assert {"fastapi", "pypdf", "python-dateutil"} <= shipped.keys()
    differ = {name: (tested[name], pin) for name, pin in shipped.items() if tested.get(name, pin) != pin}
    assert differ == {}, f"uv.lock and {lock.name} differ (tested, shipped): {differ}"


def test_a_build_by_hand_takes_its_version_from_the_package_and_a_tag_from_the_tag(monkeypatch, tmp_path):
    env_file = tmp_path / "github-env"
    monkeypatch.setenv("GITHUB_ENV", str(env_file))
    monkeypatch.setattr(sys, "argv", ["release_tools.py", "prepare"])
    # The stamp goes where this test can see it, never into the repository's own catalog, where a source run would
    # read it as a build's.
    stamped: list[tuple[Path, str]] = []
    monkeypatch.setattr(release_tools, "write_build_stamp", lambda path, env, maker="": stamped.append((path, maker)))
    maker = release_tools.read_maker()
    publisher = f"APP_PUBLISHER={maker['maker']}\nAPP_COPYRIGHT={maker['copyright']}\n"
    own = importlib.metadata.version("thimbleby")
    monkeypatch.delenv("RELEASE_TAG", raising=False)
    release_tools.main()
    assert env_file.read_text(encoding="utf-8").startswith(f"APP_VERSION={own}\n")
    assert env_file.read_text(encoding="utf-8").endswith(publisher)
    env_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("RELEASE_TAG", "v1.2.3rc1")
    release_tools.main()
    assert env_file.read_text(encoding="utf-8") == "APP_VERSION=1.2.3rc1\nWINDOWS_VERSION=1.2.3\n" + publisher
    assert [(path.name, name) for path, name in stamped] == [("build.yaml", maker["maker"])] * 2


CHANGELOG = """# Changelog

## 0.2.0 (2026-12-01)

Newer.

## 0.1.0a1 (2026-11-14)

- First thing.
- Second thing.

## 0.0.9 (2026-10-01)

Older.
"""


def test_a_section_still_headed_unreleased_is_refused_until_its_date_is_the_tags_day():
    text = "# Changelog\n\n## 0.3.0 (unreleased)\n\n- Coming.\n"
    with pytest.raises(ValueError, match="unreleased"):
        release_tools.release_notes(text, "0.3.0")
    assert release_tools.release_notes(text.replace("unreleased", "2030-01-02"), "0.3.0") == "- Coming.\n"


def test_the_release_notes_are_the_tags_section_of_the_change_log():
    assert release_tools.release_notes(CHANGELOG, "0.1.0a1") == "- First thing.\n- Second thing.\n"
    assert release_tools.release_notes(CHANGELOG, "0.2.0") == "Newer.\n"
    assert release_tools.release_notes(CHANGELOG, "0.0.9") == "Older.\n"  # the last section runs to the end


@pytest.mark.parametrize("version", ["0.3.0", "0.1.0", "0.1.0rc1"])
def test_a_version_with_no_section_in_the_change_log_is_refused_saying_so(version):
    with pytest.raises(ValueError, match=f"no section for version {version}"):
        release_tools.release_notes(CHANGELOG, version)


def test_a_tag_with_no_section_fails_the_notes_step_before_the_release_is_made(monkeypatch, tmp_path):
    out = tmp_path / "notes.md"
    monkeypatch.setattr(sys, "argv", ["release_tools.py", "notes", "--out", str(out)])
    monkeypatch.setenv("RELEASE_TAG", "v99.0.0")
    with pytest.raises(SystemExit, match="no section for version 99.0.0"):
        release_tools.main()
    assert not out.exists()
    # The current version's own section: refused while it is still headed (unreleased), its notes once it is dated.
    own = importlib.metadata.version("thimbleby")
    monkeypatch.setenv("RELEASE_TAG", f"v{own}")
    if f"## {own} (unreleased)" in (REPO / "CHANGELOG.md").read_text(encoding="utf-8"):
        with pytest.raises(SystemExit, match="unreleased"):
            release_tools.main()
        assert not out.exists()
    else:
        release_tools.main()
        assert out.read_text(encoding="utf-8").strip()


def test_installer_per_user_and_installs_the_whole_folder():
    text = (BUILD / "windows.iss").read_text(encoding="utf-8")
    assert "PrivilegesRequired=lowest" in text
    assert "DefaultDirName={localappdata}\\Programs\\Thimbleby" in text
    assert "PrivilegesRequiredOverridesAllowed" not in text
    assert "recursesubdirs createallsubdirs" in text
    assert "[UninstallDelete]" not in text


def test_compiler_download_has_an_exact_version_and_hash():
    tool = json.loads((BUILD / "tool_downloads.yaml").read_text(encoding="utf-8"))["inno_setup"]
    assert tool["version"] == "6.4.3"
    assert tool["url"].endswith("/innosetup-6.4.3.exe")
    assert re.fullmatch(r"[a-f0-9]{64}", tool["sha256"])


def test_each_runner_opens_the_frozen_app_in_its_desktop_session_and_keeps_the_pictures():
    """A start that only proves the server runs let a crash in the menu-bar item through: the check opens the app as a
    person does, and the Mac run is under Apple's main-thread checker set to stop on any report."""
    # The release repository's copy has the same jobs (tests/private/test_export.py), so this file is enough.
    for path in (REPO / ".github" / "workflows" / "release.yml",):
        steps = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]["desktop"]["steps"]
        assert any("session_check.py" in step.get("run", "") for step in steps), path
        assert any("window-pictures" in str(step.get("with", {}).get("name", "")) for step in steps), path
    script = (BUILD / "session_check.py").read_text(encoding="utf-8")
    assert "MTC_CRASH_ON_REPORT" in script and "libMainThreadChecker.dylib" in script and "Start-Process" in script
    assert '"open"' in script and "screencapture" in script and "System.Drawing" in script


def test_the_app_and_its_installer_carry_the_mark_as_their_icon(tmp_path):
    """Without an icon file PyInstaller's own picture is the Dock, taskbar and title bar icon."""
    from PIL import Image

    from engine import brandmark

    ico = brandmark.write_ico(tmp_path / "x.ico")
    assert Image.open(ico).info["sizes"] >= {(16, 16), (32, 32), (256, 256)}
    icns = brandmark.write_icns(tmp_path / "x.icns")
    assert icns.read_bytes()[:4] == b"icns"
    assert 'brandmark.write_icns(icons / "Thimbleby.icns")' in (BUILD / "freeze_common.py").read_text(encoding="utf-8")
    assert 'brandmark.write_ico(icons / "Thimbleby.ico")' in (BUILD / "freeze_common.py").read_text(encoding="utf-8")
    assert "SetupIconFile={#IconFile}" in (BUILD / "windows.iss").read_text(encoding="utf-8")
    # The release repository's copy has the same jobs (tests/private/test_export.py), so this file is enough.
    for path in (REPO / ".github" / "workflows" / "release.yml",):
        assert "/DIconFile=" in path.read_text(encoding="utf-8") and "Thimbleby.ico" in path.read_text(
            encoding="utf-8"
        ), path


def test_the_session_check_fails_on_a_page_that_has_not_drawn():
    import session_check

    blank = {"address": "http://127.0.0.1:1/", "drawn": False}
    starting = {"address": "", "drawn": True}
    live = {"address": "http://127.0.0.1:1/", "drawn": True}
    assert not session_check.page_drawn(None) and not session_check.page_drawn(blank)
    assert not session_check.page_drawn(starting) and session_check.page_drawn(live)
    clock = iter(range(1000))
    answers = iter([blank, blank, live])
    assert session_check.wait_drawn(lambda: next(answers), 30, lambda: next(clock), lambda s: None) == live
    clock = iter(range(1000))
    assert session_check.wait_drawn(lambda: blank, 30, lambda: next(clock), lambda s: None) == blank


def test_the_disk_image_and_setup_pictures_are_drawn_at_the_stated_sizes(tmp_path):
    import dmg_settings
    from PIL import Image

    from engine import installer_art

    one, two = installer_art.write_dmg_background(tmp_path, dmg_settings.LINES)
    assert one.name == "dmg-background.png" and two.name == "dmg-background@2x.png"
    assert Image.open(one).size == (620, 340) and Image.open(two).size == (1240, 680)
    # The system joins the two by their resolution, so they must carry 72 and 144.
    assert round(Image.open(one).info["dpi"][0]) == 72 and round(Image.open(two).info["dpi"][0]) == 144
    assert Image.open(one).getpixel((2, 2)) == installer_art.CREAM
    # The arrow is brass, between the two icon places.
    arrow = Image.open(one).getpixel((300, installer_art.DMG_APP_CENTER[1] + 2))
    assert all(abs(a - b) <= 6 for a, b in zip(arrow, installer_art.BRASS, strict=True)), arrow

    made = installer_art.write_wizard_images(tmp_path / "wiz", "Name", "Version 1.2.3")
    sizes = {role: Image.open(path).size for role, path in made.items()}
    assert sizes == {"side": (164, 314), "side_large": (328, 628), "small": (55, 55), "small_large": (110, 106)}
    assert all(path.suffix == ".bmp" for path in made.values())
    assert Image.open(made["side"]).getpixel((2, 2)) == installer_art.BRAND


def test_the_disk_image_names_its_volume_window_and_two_lines():
    import dmg_settings

    from engine import installer_art

    assert dmg_settings.volume_name("0.1.0") == "Thimbleby 0.1.0"
    assert dmg_settings.LINES == (
        "Drag Thimbleby into Applications",
        "Then open it from Applications or Launchpad",
    )
    chosen = dmg_settings.settings("Thimbleby.app", Path("x/dmg-background.png"))
    assert chosen["window_rect"][1] == (620, 340) == installer_art.DMG_WINDOW
    assert chosen["icon_size"] == 112 and chosen["default_view"] == "icon-view"
    assert chosen["symlinks"] == {"Applications": "/Applications"}
    assert set(chosen["icon_locations"]) == {"Thimbleby.app", "Applications"}
    # Both icons sit on the window's middle line, one each side of the arrow.
    (left_x, left_y), (right_x, right_y) = (chosen["icon_locations"][k] for k in ("Thimbleby.app", "Applications"))
    assert left_y == right_y and left_x < 310 < right_x
    assert not chosen.get("show_toolbar") and not chosen.get("show_sidebar")
    # The layout comes from the library, with no Finder scripting, and the build and its pictures are the steps' own.
    script = (BUILD / "release_tools.py").read_text(encoding="utf-8")
    assert "dmgbuild.build_dmg" in script and "osascript" not in script and "hdiutil" not in script


def test_a_mounted_images_folder_is_read_from_the_systems_answer():
    import plistlib

    import dmg_picture

    answer = plistlib.dumps(
        {"system-entities": [{"dev-entry": "/dev/disk4"}, {"mount-point": "/Volumes/Thimbleby 0.1.0"}]}
    )
    assert dmg_picture.mount_point(answer) == "/Volumes/Thimbleby 0.1.0"
    with pytest.raises(SystemExit):
        dmg_picture.mount_point(plistlib.dumps({"system-entities": []}))


def test_the_setup_has_three_pages_in_the_targets_words_and_no_licence_folder_or_ready_page():
    text = (BUILD / "windows.iss").read_text(encoding="utf-8")
    # Only the pages that say something: no licence, folder, Start-menu group or ready page.
    for line in ("DisableDirPage=yes", "DisableProgramGroupPage=yes", "DisableReadyPage=yes", "WizardStyle=modern"):
        assert line in text
    assert "LicenseFile" not in text and "DisableFinishedPage" not in text
    # The modern style hides the Welcome page unless it is asked for (the runner's pictures showed it missing).
    assert "DisableWelcomePage=no" in text
    assert "WizardImageFile={#ImageDir}\\side.bmp,{#ImageDir}\\side@2x.bmp" in text
    assert "CloseApplications=yes" in text and "PrivilegesRequired=lowest" in text
    # Welcome: three facts.
    for words in (
        "For you only. No administrator password.",
        "About a minute, and {#SizeMB} MB of space.",
        "Your work is kept in its own folder. Removing the app never deletes it.",
    ):
        assert words in text
    # A couple of choices: the desktop shortcut ticked, starting at sign-in not, the folder as text, and Install.
    assert 'Name: "desktopicon"; Description: "{cm:TaskDesktop}"; Flags: checkedonce' in text
    assert 'Name: "signin"; Description: "{cm:TaskSignIn}"; Flags: unchecked' in text
    assert "english.TaskDesktop=Put Thimbleby on the desktop" in text
    assert "english.TaskSignIn=Start Thimbleby when I sign in to Windows" in text
    assert "WizardSelectTasks=A couple of choices" in text and "ButtonInstall=Install" in text
    assert "WizardDirValue" in text and "msgButtonInstall" in text
    # Installed: "Open Thimbleby now", ticked (no `unchecked` flag), then Finish.
    assert "english.RunNow=Open Thimbleby now" in text
    run = next(line for line in text.splitlines() if line.startswith("Filename:") and "postinstall" in line)
    assert "unchecked" not in run and "{cm:RunNow}" in run
    assert "FinishedHeadingLabel=Thimbleby is installed" in text and "InstallingLabel=Installing Thimbleby" in text
    # Removing: says what stays and how to delete it too; never deletes the work.
    assert "Your work stays in AppData\\Local\\Thimbleby: your workspace, backups and saved keys." in text
    assert "Settings > Advanced > Delete everything" in text
    assert "[UninstallDelete]" not in text
    # The removal button reads "Remove the app", and the last page links the folder the work stays in.
    # Inno's own confirmation is a system box whose buttons no message reaches, so the uninstaller asks its own question
    # (a task dialog with these two buttons) and the entry Windows runs is silent, which skips Inno's box.
    assert "english.RemoveButton=Remove the app" in text and "english.KeepButton=Keep the app" in text
    assert "ButtonYes" not in text and "ButtonNo" not in text
    assert "function InitializeUninstall: Boolean;" in text and "CustomMessage('RemoveButton')" in text
    assert "CustomMessage('KeepButton')" in text and "Result := Answer = IDYES" in text
    assert "'UninstallString'" in text and "{uninstallexe}" in text and "/SILENT /ASKFIRST" in text
    assert "CurStep = ssDone" in text
    # The folder dialog shows after the person's own removal, which is silent, and never after an administrator's.
    assert "(CurUninstallStep = usDone) and AskedFirst" in text and "not UninstallSilent" not in text
    assert "english.OpenWorkFolder=Open the folder" in text
    assert "usDone" in text and "{localappdata}\\Thimbleby" in text and "TaskDialogMsgBox" in text
    # Every line is in [Messages] or [CustomMessages], and the file is plain text the compiler reads without a mark.
    assert "[Messages]" in text and "[CustomMessages]" in text
    text.encode("ascii")


def test_the_setups_sign_in_choice_writes_what_the_apps_own_switch_writes():
    from engine import login_item

    text = (BUILD / "windows.iss").read_text(encoding="utf-8")
    entry = next(line for line in text.splitlines() if line.startswith("Root: HKCU") and "signin" in line)
    assert f'Subkey: "{login_item.WINDOWS_KEY}"' in entry and f'ValueName: "{login_item.WINDOWS_VALUE}"' in entry
    # The value is the program and the flag, each in quotes, as the app writes it.
    written = " ".join(f'"{a}"' for a in login_item.command("{app}\\Thimbleby.exe"))
    assert 'ValueData: "' + written.replace('"', '""') + '"' in entry
    assert "uninsdeletevalue" in entry and "RegDeleteValue" in text


def test_each_runner_takes_a_picture_of_the_disk_image_and_of_every_setup_page():
    flow = workflow()["jobs"]["desktop"]["steps"]
    by_name = {step.get("name"): step for step in flow}
    mac = by_name["Mount the disk image and take a picture of its window"]
    assert "dmg_picture.py" in mac["run"] and mac["if"] == "runner.os == 'macOS'"
    assert (BUILD / "dmg_picture.py").read_text(encoding="utf-8").count("dmg-window.png") == 1
    drawn = by_name["Draw the setup's side and header pictures"]["run"]
    assert "release_tools.py wizard-art" in drawn
    compile_step = by_name["Compile the per-user installer"]["run"]
    assert "/DImageDir=" in compile_step and "/DSizeMB=" in compile_step
    pictures = next(step for name, step in by_name.items() if name.startswith("Run the setup"))
    assert "setup_pictures.ps1" in pictures["run"]
    script = (BUILD / "setup_pictures.ps1").read_text(encoding="utf-8")
    for page in (
        "setup-1-welcome",
        "setup-2-choices",
        "setup-3-progress",
        "setup-4-installed",
        "remove-1-first",
        "remove-3-folder",
    ):
        assert f"'{page}.png'" in script
    assert "WScript.Shell" in script and "{ENTER}" in script
    # The pictures are downloads of the run, beside the window pictures, after every step that adds one.
    names = [step.get("name") for step in flow]
    keep = next(i for i, n in enumerate(names) if n and n.startswith("Keep the pictures"))
    assert keep > names.index(pictures["name"]) > names.index("Compile the per-user installer")
    assert keep > names.index("Mount the disk image and take a picture of its window")
    assert flow[keep]["if"] == "always()"


def test_each_runner_tests_a_fresh_install_from_first_start_to_uninstall_after_the_installer_is_kept():
    """S-0459: the built installer is installed on an empty home, started, closed, started again, put over, and removed,
    with a browser test of the page on the first and the later visits. It runs after the installer is kept."""
    steps = workflow()["jobs"]["desktop"]["steps"]
    names = [step.get("name") for step in steps]
    check = next(i for i, step in enumerate(steps) if "fresh_install_check.py" in step.get("run", ""))
    assert check > names.index("Upload the installer and checksums")
    assert any("playwright install" in step.get("run", "") for step in steps[:check])
    assert steps[check + 1]["if"] == "always()" and "fresh-install" in steps[check + 1]["with"]["name"]
    script = (BUILD / "fresh_install_check.py").read_text(encoding="utf-8")
    for visit in ('"first start"', '"start again"', '"after the update"'):
        assert visit in script
    # The uninstall removes the app and never the work; both systems do it.
    assert "unins000.exe" in script and "Removing the app removed the person's work" in script
    assert "hdiutil" in script and "/VERYSILENT" in script
    spec = (REPO / "web" / "e2e-install" / "fresh-install.spec.ts").read_text(encoding="utf-8")
    assert "Getting started" in spec and "FRESH_INSTALL_VISIT" in spec
    assert "testMatch: /fresh-install\\.spec\\.ts/" in (REPO / "web" / "playwright.install.config.ts").read_text(
        encoding="utf-8"
    )


def test_the_fresh_install_check_keeps_the_apps_log_and_the_slow_or_failed_requests_beside_its_pictures(tmp_path):
    """S-0542: after every visit, passed or failed, the app's log folder is copied beside the pictures, and the browser
    test writes every request that failed or took over two seconds; so a slow or failing install shows its cause."""
    import fresh_install_check

    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "desktop.log").write_text("the app said this", encoding="utf-8")
    kept = tmp_path / "pictures" / "app-log-first-start"
    fresh_install_check.keep_log(logs, kept)
    assert (kept / "desktop.log").read_text(encoding="utf-8") == "the app said this"
    # A folder that is not there, or cannot be copied, never raises over the visit's own failure.
    fresh_install_check.keep_log(tmp_path / "missing", tmp_path / "nowhere")
    assert not (tmp_path / "nowhere").exists()
    script = (BUILD / "fresh_install_check.py").read_text(encoding="utf-8")
    assert "finally:" in script.split("def visit(")[1].split("def keep_log(")[0]
    spec = (REPO / "web" / "e2e-install" / "fresh-install.spec.ts").read_text(encoding="utf-8")
    assert "slow-or-failed-requests.txt" in spec and "test.afterEach" in spec
    assert "responseEnd > 2000" in spec and "status() >= 400" in spec


def test_the_fresh_install_walk_presses_a_button_only_when_it_is_enabled_and_checks_the_add_ons_screen():
    """S-0542 and S-0551: the walk presses a step's button once it is enabled and still on the step it was found on
    (a press on a disabled button landed a step late and waited on a button that had gone), and the check proves the
    Add-ons screen opens, on both systems (the app bundles no add-on, S-0535)."""
    spec = (REPO / "web" / "e2e-install" / "fresh-install.spec.ts").read_text(encoding="utf-8")
    assert "toBeEnabled" in spec
    assert "#settings/addons" in spec and '"Add-ons"' in spec and "parcels" not in spec


@pytest.mark.parametrize("check", ["fresh_install_check", "update_check"])
def test_a_check_that_fails_leaves_no_app_open_for_the_next_one(check, tmp_path, monkeypatch):
    """The checks run one after another on one machine: a copy left open answered the next check instead of its own."""
    from types import SimpleNamespace

    module = __import__(check)
    stopped = []

    def refused(*_args, **_named):
        raise SystemExit("the image would not open")

    # A throwaway home is a folder of this computer, so the check runs as on Windows there and as on the Mac elsewhere.
    monkeypatch.setattr(module, "platform", SimpleNamespace(system=lambda: "Windows" if WINDOWS else "Darwin"))
    monkeypatch.setattr(module, "mount_mac", refused)
    monkeypatch.setattr(module, "install_windows", refused)
    monkeypatch.setattr(module, "running_pids", lambda _system: [41, 42])
    monkeypatch.setattr(module, "stop_now", stopped.append)
    with pytest.raises(SystemExit, match="the image would not open"):
        module.main("image.dmg", str(tmp_path / "pictures"))
    assert stopped == [41, 42]


def test_the_mac_session_check_closes_the_window_then_quits_by_the_systems_quit():
    """A close must leave the app running and the system's Quit (command-Q, the Dock's Quit) must end it and free the
    workspace; the logic is run here with the system calls replaced, and the release run proves it on a real Mac."""
    import session_check

    sent = []

    def run(command):
        sent.append(command[-1])
        return 0

    assert session_check.close_keeps_running(run, lambda: [7], lambda s: None) is True
    assert session_check.close_keeps_running(run, lambda: [], lambda s: None) is False
    assert sent[0] == session_check.CLOSE_WINDOW
    alive = iter([[7], [7], []])
    assert session_check.system_quit_ends_app(run, lambda: next(alive), lambda: True, lambda s: None) is None
    assert sent[-1] == session_check.QUIT_EVENT
    assert "locked" in session_check.system_quit_ends_app(run, lambda: [], lambda: False, lambda s: None)
    assert "still running" in session_check.system_quit_ends_app(run, lambda: [7], lambda: True, lambda s: None, 3)
    # The app answers the system's Quit with "later" and then yes. A refusal (the script reports a cancel)
    # would stop a log-out too, so it fails the check even when the app ends by itself after it.
    cancelled = []
    told = session_check.system_quit_ends_app(
        lambda c: cancelled.append(c[-1]) or 1, lambda: [], lambda: True, lambda s: None
    )
    assert cancelled == [session_check.QUIT_EVENT] and "refused" in told


def test_each_runner_updates_the_installed_app_to_the_built_installer_through_a_local_feed_after_the_fresh_install():
    """S-0625: one real update on each system, run by the code a person's click runs, with the feed on this computer
    and the app told where it is by the setting, never by a check for a test."""
    steps = workflow()["jobs"]["desktop"]["steps"]
    names = [step.get("name") for step in steps]
    fresh = next(i for i, step in enumerate(steps) if "fresh_install_check.py" in step.get("run", ""))
    update = next(i for i, step in enumerate(steps) if "update_check.py" in step.get("run", ""))
    assert update > fresh and steps[update + 1]["if"] == "always()" and "update" in steps[update + 1]["with"]["name"]
    assert "Update the installed app" in names[update]
    script = (BUILD / "update_check.py").read_text(encoding="utf-8")
    assert "THIMBLEBY__UPDATES__FEED_ADDRESS" in script and "/api/update/" in script and "/install" in script
    for proof in (
        "Today did not say the app was updated",
        "The workspace lost its work",
        "The running program did not change",
    ):
        assert proof in script
    assert "frozen" not in script and "pretend" not in script.lower()  # nothing special-cased for the check


def test_the_update_checks_local_feed_is_read_as_a_newer_release_whose_installer_downloads_and_checks(tmp_path):
    """The feed the release build serves from the runner is taken as a real one is: the release is offered only
    because its list of files is signed with the key made for that run, which the app is told to trust."""
    import update_check

    from engine import app_update, update_offer

    installer = tmp_path / "Thimbleby-setup.exe"
    installer.write_bytes(b"installer bytes" * 1000)
    server, feed, trusted = update_check.serve_feed(installer, "Windows", 0)
    try:
        import urllib.request

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        class Local:
            def get(self, url, **_more):
                return type("Answer", (), {"content": opener.open(url).read()})()

            def close(self):
                pass

        def fetch(url):
            return opener.open(url).read()

        def look(keys):
            return update_offer.look(
                tmp_path / "private", feed, current="0.1.0", web_for=lambda _u: Local(), system="Windows", keys=keys,
                fetch=fetch,
            )  # fmt: skip

        assert look([]) is None  # without the run's key the app is offered nothing
        found = look([trusted])
        assert found is not None and found.version == update_check.FEED_VERSION
        assert found.size == installer.stat().st_size
        got = app_update.download(
            found.download_url, found.sha256, tmp_path / "dl", "Windows", expected_size=found.size
        )
        assert got.read_bytes() == installer.read_bytes()
    finally:
        server.shutdown()


def test_the_update_check_makes_the_installed_copy_an_older_version_so_the_new_one_is_the_one_the_feed_names(tmp_path):
    """The new version answers for an update only when it is the version the update was for, so the check's feed
    states the installer's real version and the installed copy is the one given an earlier number."""
    import update_check

    facts = tmp_path / "Thimbleby" / "_internal" / "thimbleby-0.3.0.dist-info" / "METADATA"
    other = tmp_path / "Thimbleby" / "_internal" / "other-1.0.dist-info" / "METADATA"
    for path, name, version in ((facts, "thimbleby", "0.3.0"), (other, "other", "1.0")):
        path.parent.mkdir(parents=True)
        path.write_text(f"Metadata-Version: 2.4\nName: {name}\nVersion: {version}\nSummary: x\n", encoding="utf-8")
    assert update_check.make_older(tmp_path / "Thimbleby") == "0.3.0"
    assert f"Version: {update_check.EARLIER_VERSION}\nSummary: x\n" in facts.read_text(encoding="utf-8")
    assert "Version: 1.0\n" in other.read_text(encoding="utf-8")
    with pytest.raises(SystemExit):
        update_check.make_older(tmp_path / "empty")
    script = (BUILD / "update_check.py").read_text(encoding="utf-8")
    # The update the check makes succeed names the built version; only the one made to fail names another.
    assert "serve_feed(Path(installer), system, feed_port, FEED_VERSION if rollback else built)" in script
    assert "THIMBLEBY__UPDATES__TRUSTED_KEYS" in script


def test_the_linux_proofs_stand_in_window_carries_the_script_folder_the_freeze_requires():
    """The freeze refuses a window library with no script files (`freeze_common.py`); the Linux proof's stand-in once
    had none, so the documented proof build failed until a scratch copy added one."""
    stand_in = REPO / "deploy" / "desktop" / "proof" / "stub" / "webview"
    assert (stand_in / "__init__.py").is_file()
    assert any(p.is_file() for p in (stand_in / "js").rglob("*"))
    assert "window library's script files" in (REPO / "deploy/desktop/build_support/freeze_common.py").read_text(
        encoding="utf-8"
    )


def test_the_update_check_waits_for_the_hand_over_to_remove_the_old_copy_and_still_fails_when_it_stays(tmp_path):
    """The hand-over removes the old copy only after the new version says it runs, retrying for up to a minute while
    the old program's files are let go; the check waits past that window, and judges what is left after it."""
    import update_check

    place = tmp_path / "installed"
    (place / "Thimbleby").mkdir(parents=True)
    (place / "Thimbleby.old").mkdir()
    (place / "Thimbleby.new").mkdir()
    assert {p.name for p in update_check.working_copies(place)} == {"Thimbleby.old", "Thimbleby.new"}
    assert update_check.REMOVE_SECONDS > 60
    source = (BUILD / "update_check.py").read_text(encoding="utf-8")
    wait = source.index("for _ in range(REMOVE_SECONDS):")
    assert wait < source.index('raise SystemExit(f"The update left its working copies behind: {left}")')


# ---- The failure paths on the release repository's runners (S-1673) --------------------------------------------------


def test_a_run_by_hand_builds_the_one_it_names_and_a_tag_builds_every_target_and_no_intel_mac():
    """S-1673 item 6, and S-1875: a tag builds every target, a run by hand the one it names; no Intel Mac is a
    target."""
    import choose_targets

    wanted = json.loads((BUILD / "targets.json").read_text(encoding="utf-8"))["include"]
    names = lambda chosen: [t["target"] for t in chosen]  # noqa: E731
    assert names(choose_targets.choose(wanted, True, "all")) == [t["target"] for t in wanted]
    assert names(choose_targets.choose(wanted, True, "windows-x64")) == [t["target"] for t in wanted]
    assert names(choose_targets.choose(wanted, False, "all")) == ["macos-arm64", "windows-x64"]
    assert choose_targets.choose(wanted, False, "macos-x86_64") == []
    assert names(choose_targets.choose(wanted, False, "windows-x64")) == ["windows-x64"]
    step = next(s for s in workflow()["jobs"]["package"]["steps"] if s.get("id") == "targets")
    assert "choose_targets.py" in step["run"] and step["env"]["ONLY"] == "${{ inputs.only || 'all' }}"


def test_on_windows_the_checks_home_has_an_accented_name_with_an_apostrophe_and_the_app_and_its_work_live_under_it(
    tmp_path,
):
    """S-1673 item 3 (S-1543): the fresh-install and update checks run under a home whose name has letters outside
    ASCII, a space and an apostrophe, with the app installed under it as a per-user install is; the name reaches the
    app's workspace whole, and the PowerShell start doubles the apostrophe."""
    import fresh_install_check

    from engine.desktop import places

    name = fresh_install_check.WINDOWS_HOME
    assert name == "J\u00fcrgen \u00d1and\u00fa O'Brien" and not name.isascii()
    (tmp_path / "win").mkdir()
    (tmp_path / "mac").mkdir()
    home, place = fresh_install_check.throwaway_home(tmp_path / "win", "Windows")
    assert home.name == name and home.is_dir() and place.is_dir() and place.is_relative_to(home)
    # The app's own folders are made from the home the check gives it, as Windows spells it.
    account = PureWindowsPath("C:/Users", name)
    env = {"USERPROFILE": str(account), "LOCALAPPDATA": str(account / "AppData" / "Local")}
    workspace, _ = places(env, account, "Windows")  # type: ignore[arg-type]
    assert PureWindowsPath(workspace).is_relative_to(account)
    app = place / "Thimbleby" / "Thimbleby.exe"
    command = fresh_install_check.start_command(app)
    start = "Start-Process -FilePath '"
    assert command[-1].startswith(start) and command[-1].endswith("'")
    # PowerShell reads a single-quoted string as written, a doubled quote as one: no quote ends it early.
    inside = command[-1][len(start) : -1]
    assert "'" not in inside.replace("''", "") and inside.replace("''", "'") == str(app)
    plain_home, plain_place = fresh_install_check.throwaway_home(tmp_path / "mac", "Darwin")
    assert plain_home.name == "home" and not plain_place.is_relative_to(plain_home)
    for script in ("fresh_install_check.py", "update_check.py"):
        assert "throwaway_home(scratch, system)" in (BUILD / script).read_text(encoding="utf-8"), script


@pytest.mark.parametrize("chip,other", [("arm64", "x86_64"), ("x86_64", "arm64")])
def test_a_mac_feed_lists_the_other_chips_image_first_and_the_app_downloads_its_own(tmp_path, monkeypatch, chip, other):
    """S-1673 item 6 (S-1542): the update check's feed on a Mac lists both disk images, the other chip's first, both in
    the signed list; the app's own choice takes its own chip's, and the check fails a download of the other."""
    import urllib.request

    import update_check

    from engine import app_update, update_offer

    monkeypatch.setattr(update_offer, "_chip", lambda: chip)
    installer = tmp_path / "Thimbleby.dmg"
    installer.write_bytes(b"disk image bytes" * 1000)
    server, feed, trusted = update_check.serve_feed(installer, "Darwin", 0, chip=chip)
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        listed = json.loads(opener.open(feed).read())[0]["assets"]
        images = [a["name"] for a in listed if a["name"].endswith(".dmg")]
        assert images == [server.other, server.own] and server.own.endswith(f"-macos-{chip}.dmg")
        assert server.other.endswith(f"-macos-{other}.dmg")

        class Local:
            def get(self, url, **_more):
                return type("Answer", (), {"content": opener.open(url).read()})()

            def close(self):
                pass

        found = update_offer.look(
            tmp_path / "private", feed, current="0.1.0", web_for=lambda _u: Local(), system="Darwin",
            keys=[trusted], fetch=lambda url: opener.open(url).read(),
        )  # fmt: skip
        assert found is not None and found.download_url.endswith(server.own)
        got = app_update.download(found.download_url, found.sha256, tmp_path / "dl", "Darwin", expected_size=found.size)
        assert got.read_bytes() == installer.read_bytes()
        assert server.downloads == [server.own]
        assert update_check.chose_own_image(server.downloads, server.own, server.other) is None
    finally:
        server.shutdown()
    wrong = update_check.chose_own_image([server.other], server.own, server.other)
    assert wrong is not None and "other chip" in wrong
    assert "never downloaded" in update_check.chose_own_image([], server.own, server.other)
    assert update_check.installer_names("Windows", "1.0.0", chip) == ("Thimbleby-1.0.0-windows-x64-setup.exe", None)


def test_the_forced_rollback_passes_only_with_the_old_version_back_its_work_kept_and_a_failed_result(tmp_path):
    """S-1673 item 5: an update whose new version never says it is the one expected must end with the hand-over's
    failed result, the old version running again from its own files, and the marker still in the workspace."""
    import update_check

    old = update_check.EARLIER_VERSION
    failed = {"status": "failed", "reason": "wrong_version", "restore": True, "from": old}
    assert update_check.rollback_verdict(failed, True, old, "kept", True) is None
    assert update_check.rollback_verdict({**failed, "reason": "no_answer"}, True, old, "kept", True) is None
    for result, running, version, kept, taken, words in (
        (None, True, old, "kept", True, "no failed result"),
        ({"status": "ok"}, True, old, "kept", True, "no failed result"),
        ({**failed, "reason": "install", "restore": False}, True, old, "kept", True, "another reason"),
        (failed, False, old, "kept", True, "not running"),
        (failed, True, "0.9.0", "kept", True, "not the old"),
        (failed, True, old, "kept", False, "did not take in"),
        (failed, True, old, None, True, "lost its work"),
    ):
        assert words in update_check.rollback_verdict(result, running, version, kept, taken)
    facts = tmp_path / "Thimbleby" / "_internal" / "thimbleby-0.3.0.dist-info" / "METADATA"
    facts.parent.mkdir(parents=True)
    facts.write_text("Metadata-Version: 2.4\nName: thimbleby\nVersion: 0.3.0\n", encoding="utf-8")
    assert update_check.installed_version(tmp_path / "Thimbleby") == "0.3.0"
    update_check.make_older(tmp_path / "Thimbleby")
    assert update_check.installed_version(tmp_path / "Thimbleby") == old
    assert update_check.installed_version(tmp_path / "missing") is None
    script = (BUILD / "update_check.py").read_text(encoding="utf-8")
    assert "FEED_VERSION if rollback else built" in script and "--rollback" in script


def test_the_git_fails_run_leaves_no_git_that_runs_and_takes_only_a_whole_workspace(tmp_path):
    """S-1673 item 4 (S-1505): the check's git fails for real (here with the Mac's recipe on this computer), Windows'
    path keeps every folder but git's, and after each start the workspace is whole or holds nothing a retry would
    take for one."""
    import smoke_frozen

    from engine.legacy_names import private_dir
    from engine.workspace import init_workspace

    env, how = smoke_frozen.failing_git_env({"PATH": "/usr/bin:/bin"}, tmp_path, "Darwin")
    assert env["DEVELOPER_DIR"] == smoke_frozen.NO_DEVELOPER_DIR and how
    assert smoke_frozen.git_runs(env) is None
    folders = {r"C:\Windows\system32": False, r"C:\Program Files\Git\cmd": True, r"C:\tools": False}
    kept = smoke_frozen.without_git(";".join(folders), ";", folders.__getitem__)
    assert kept == r"C:\Windows\system32;C:\tools"

    whole = init_workspace(tmp_path / "whole", git=False).root
    assert smoke_frozen.workspace_problem(whole, True) is None
    assert smoke_frozen.workspace_problem(whole, False) is None
    empty = tmp_path / "empty"
    private_dir(empty).mkdir(parents=True)
    assert smoke_frozen.workspace_problem(empty, False) is None
    assert smoke_frozen.workspace_problem(tmp_path / "never-made", False) is None
    assert "made no workspace" in smoke_frozen.workspace_problem(empty, True)
    half = tmp_path / "half"
    (half / "config").mkdir(parents=True)
    assert "no database" in smoke_frozen.workspace_problem(half, False)
    (empty / "data").mkdir()
    assert "left ['data']" in smoke_frozen.workspace_problem(empty, False)
    # Without git the app must still start and make the workspace whole: a clean failure does not pass.
    assert smoke_frozen.git_fails_problem(whole, True) is None
    assert "did not start" in smoke_frozen.git_fails_problem(tmp_path / "never-made", False)


def test_the_stop_and_reopen_run_needs_the_lock_let_go_and_the_same_work_after_a_stop_with_no_warning(tmp_path):
    """S-1673 item 7: the verdict on Windows' stop-and-reopen, the lock probe it uses, and the marker it reads back."""
    import session_check

    from engine.launcher import InstanceLock
    from engine.legacy_names import db_file
    from engine.workspace import init_workspace

    assert session_check.reopen_verdict(True, True, True, True, "kept") is None
    for args, words in (
        ((False, True, True, True, "kept"), "still there"),
        ((True, False, True, True, "kept"), "stayed locked"),
        ((True, True, False, True, "kept"), "did not answer"),
        ((True, True, True, False, "kept"), "did not draw"),
        ((True, True, True, True, None), "was not there"),
    ):
        assert words in session_check.reopen_verdict(*args)
    held = InstanceLock(tmp_path / "private")
    assert held.acquire()
    assert session_check.lock_is_free(tmp_path / "private") is False
    held.file.close()
    assert session_check.lock_is_free(tmp_path / "private") is True
    assert session_check.lock_is_free(tmp_path / "private") is True  # the probe lets the lock go again
    ws = init_workspace(tmp_path / "ws", git=False)
    assert db_file(ws.root).is_file() and session_check.marker(ws.root) is None
    assert session_check.marker(ws.root, write=True) == "kept" and session_check.marker(ws.root) == "kept"
    steps = workflow()["jobs"]["desktop"]["steps"]
    step = next(s for s in steps if "--stop-and-reopen" in s.get("run", ""))
    assert "runner.os == 'Windows'" in step["if"]


def test_the_copy_run_seeds_a_message_to_copy_and_judges_the_clipboard_against_it(tmp_path):
    """S-1673 item 8 (S-1423): the Copy run's workspace has a follow-up message the app shows, the press is a search
    of the window by name, and the clipboard must hold exactly that message."""
    import session_check
    from fastapi.testclient import TestClient

    from api.app import create_app
    from engine.workspace import resolve

    session_check.seed_follow_up(tmp_path / "ws")
    ws = resolve(tmp_path / "ws")
    cfg = ws.config(env={})
    local = f"http://127.0.0.1:{cfg.server.port}"
    client = TestClient(create_app(ws, cfg, "t", start_worker=False), base_url=local)
    client.headers.update({"Authorization": "Bearer t", "Origin": local})
    client.headers["Authorization"] = "Bearer " + client.post("/api/session").json()["session"]
    sections = [s for s in client.get("/api/followups").json() if not s["is_pm"] and s["to_send"] and s["message"]]
    assert [s["name"] for s in sections] == [session_check.COPY_PERSON]
    message = sections[0]["message"]
    assert session_check.COPY_TODO in message
    assert session_check.copy_verdict(message, message) is None
    assert session_check.copy_verdict(message, message.replace("\n", "\r\n") + "\n") is None
    assert "nothing" in session_check.copy_verdict(message, session_check.CLIPBOARD_BEFORE)
    assert "other words" in session_check.copy_verdict(message, "Hi")
    # a press that finds nothing says what was on the screen
    assert "on the screen" in session_check.press_script("Copy message")
    script = session_check.press_script('Say "hi" \\ now', starts=True)
    assert 'starts with "Say \\"hi\\" \\\\ now"' in script and 'perform action "AXPress"' in script
    steps = workflow()["jobs"]["desktop"]["steps"]
    step = next(s for s in steps if "--copy" in s.get("run", ""))
    assert "runner.os == 'macOS'" in step["if"]


@pytest.mark.skipif(sys.platform != "darwin", reason="only a Mac reads AppleScript")
@pytest.mark.parametrize("starts", [True, False])
def test_the_script_that_presses_a_control_can_be_read_by_the_mac(tmp_path, starts):
    import session_check

    script = session_check.press_script('Say "hi" \\ now', starts=starts)
    made = ["osacompile", "-o", str(tmp_path / "press.scpt"), "-e", script]
    done = subprocess.run(made, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


def test_the_failure_paths_run_after_every_normal_check_once_the_installer_is_kept_and_keep_their_pictures():
    """S-1673: the failure-path steps come after the update and low-end checks, each runs whatever failed before it
    once the installer is kept, and their pictures are kept even when one fails."""
    steps = workflow()["jobs"]["desktop"]["steps"]
    runs = [s.get("run", "") for s in steps]
    kept = next(i for i, s in enumerate(steps) if s.get("id") == "kept")
    last_normal = next(i for i, r in enumerate(runs) if "low_end_check.py" in r)
    found = [
        next(i for i, r in enumerate(runs) if words in r)
        for words in (
            "smoke_frozen.py --git-fails",
            "use_check.py",
            "update_check.py --rollback",
            "--stop-and-reopen",
            "--copy",
        )
    ]
    assert kept < last_normal < min(found)
    for index in found:
        assert "!cancelled()" in steps[index]["if"] and "steps.kept.outcome == 'success'" in steps[index]["if"]
        assert "failure-path-pictures" in runs[index] or "--git-fails" in runs[index]
    keep = next(s for s in steps if "failure-path" in str(s.get("with", {}).get("name", "")))
    assert keep["if"] == "always()" and steps.index(keep) > max(found)


def test_every_installer_waits_for_a_real_use_of_its_frozen_app():
    """S-0805, S-1044: on the Mac and on Windows alike the frozen app is used before the build may say that it passed,
    with the browser the earlier step fetched; only an installer that says so joins a release."""
    steps = workflow()["jobs"]["desktop"]["steps"]
    use = next(i for i, s in enumerate(steps) if "use_check.py" in s.get("run", ""))
    fetched = next(i for i, s in enumerate(steps) if "playwright install" in s.get("run", ""))
    passed = next(i for i, s in enumerate(steps) if "passed" in s.get("run", "") and s.get("if") == "success()")
    assert fetched < use < passed
    assert "runner.os" not in steps[use]["if"] and "continue-on-error" not in steps[use]
    assert steps[use]["env"]["PLAYWRIGHT_BROWSERS_PATH"] == steps[fetched]["env"]["PLAYWRIGHT_BROWSERS_PATH"]


def test_a_release_goes_ahead_with_the_installers_that_passed_and_names_the_missing_ones(tmp_path, monkeypatch, capsys):
    """S-1875: one installer whose build fails never stops the others: the signed list and the attached files hold only
    the installers whose whole build passed, and the run names the missing ones. A release never lists a file that
    isn't there, and with none passed there is nothing to release."""
    flow = workflow()
    desktop = flow["jobs"]["desktop"]["steps"]
    marks = [s for s in desktop if "passed" in str(s.get("name", "")).lower()]
    assert marks and all(s["if"] == "success()" for s in marks)
    manifest = flow["jobs"]["manifest"]
    assert manifest["if"] == "${{ !cancelled() && needs.package.result == 'success' }}"
    names = [s.get("name", "") for s in manifest["steps"]]
    keep = names.index("Keep only the installers whose build passed, and name the missing ones")
    assert keep < next(i for i, n in enumerate(names) if n.startswith("List the installers"))
    attach = flow["jobs"]["attach"]["steps"]
    assert not any(s.get("with", {}).get("pattern") == "Thimbleby-*-unsigned" for s in attach)  # only what passed

    expected = {"include": [{"target": "macos-arm64"}, {"target": "windows-x64"}]}
    installers, passed = tmp_path / "installers", tmp_path / "passed"
    for target in ("macos-arm64", "windows-x64"):
        (installers / f"Thimbleby-0.2.0-{target}-unsigned").mkdir(parents=True)
    passed.mkdir()
    (passed / "macos-arm64").touch()  # the Windows build kept its installer, then a later check failed
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    release_tools._passed_step(installers, passed, json.dumps(expected))
    assert [p.name for p in installers.iterdir()] == ["Thimbleby-0.2.0-macos-arm64-unsigned"]
    assert (tmp_path / "missing.txt").read_text(encoding="utf-8") == "windows-x64\n"
    assert "::warning::Missing, because their build didn't pass: windows-x64." in capsys.readouterr().out
    (passed / "macos-arm64").unlink()
    with pytest.raises(SystemExit):
        release_tools._passed_step(installers, passed, json.dumps(expected))


@pytest.mark.parametrize(
    "target", [t["target"] for t in json.loads((BUILD / "targets.json").read_text(encoding="utf-8"))["include"]]
)
def test_every_pin_a_shipped_installer_installs_has_a_wheel_for_it(target):
    """S-1875: every library a release's installer installs from its hashed lock comes as a wheel built for that
    system, so no runner compiles one with tools nobody pinned (cryptography with no Intel Mac wheel would have
    stopped a release). Read from the recorded list (`locks/wheels.json`, made by `wheel_record.py`), never from the
    network: the record must hold every pin at the lock's version, and each wheel's SHA-256 must be one of the lock's
    hashes. A pin with no wheel is allowed only when its source archive holds no code to compile."""
    import wheel_record

    record = json.loads((BUILD / "locks" / "wheels.json").read_text(encoding="utf-8"))[target]
    pins = wheel_record.pins(BUILD / "locks" / f"{target}.txt")
    assert set(record) == set(pins), "make the record again: python deploy/desktop/build_support/wheel_record.py"
    for name, (version, hashes) in pins.items():
        entry = record[name]
        assert entry["version"] == version, name
        if entry["wheel"] is None:
            assert entry.get("pure_python") is True, f"{name} {version} has no wheel for {target} and must be compiled"
            continue
        assert wheel_record.fits(entry["wheel"], target), entry["wheel"]
        assert entry["sha256"] in hashes, name


def test_the_update_check_takes_the_page_of_whats_new_for_the_line_it_replaces(tmp_path):
    """The new version's window may show what's new before the check reads Today: that marks the update as seen."""
    import update_check

    folder = update_check.private_dir(tmp_path)
    folder.mkdir(parents=True, exist_ok=True)
    assert update_check.page_was_shown(tmp_path) is False
    (folder / "update-result.json").write_text('{"status": "ok"}', encoding="utf-8")
    assert update_check.page_was_shown(tmp_path) is False
    (folder / "update-result.json").write_text('{"status": "ok", "seen": true}', encoding="utf-8")
    assert update_check.page_was_shown(tmp_path) is True


def test_an_update_from_a_published_version_says_what_of_the_work_is_gone(tmp_path):
    """S-2966: the work compared is a real workspace, made by the version the update starts from."""
    import update_check

    work = tmp_path / "work"
    update_check.put_published_work("0.1.0", work)
    held = update_check.whole_work(work)
    assert update_check.what_is_gone(held, update_check.whole_work(work)) == []
    kept = ["config/plugins/kit.yaml", "plugins/shelf/plugin.yaml", ".thimbleby/keys/mailbox/made-up.key"]
    assert {f"file {name}" for name in kept} <= set(held) and held["setting ui.list_rows"] == "40"
    (work / "config" / "ui.yaml").write_text("version: 1\nlist_rows: 25\n", encoding="utf-8")
    (work / ".thimbleby" / "keys" / "mailbox" / "made-up.key").unlink()
    conn = sqlite3.connect(work / "thimbleby.db")
    (todo,) = conn.execute("SELECT id FROM records WHERE kind='action' ORDER BY id LIMIT 1").fetchone()
    conn.execute("DELETE FROM records WHERE kind='action' AND id=?", (todo,))
    conn.commit()
    conn.close()
    gone = update_check.what_is_gone(held, update_check.whole_work(work))
    assert {k for k in gone if not k.startswith("setting ui.")} == {
        "file .thimbleby/keys/mailbox/made-up.key",
        f"record action {todo}",
    }
    assert "setting ui.list_rows" in gone
    with pytest.raises(SystemExit, match="no workspace made by 9.9.9"):
        update_check.put_published_work("9.9.9", work)


def test_only_a_newer_build_is_an_update_and_a_tag_that_is_not_one_fails():
    import update_check

    assert update_check.newer("0.1.1", "0.1.0") and update_check.newer("0.10.0", "0.9.9")
    assert not update_check.newer("0.1.0", "0.1.0") and not update_check.newer("0.1.0", "0.2.0")
    step = next(s for s in workflow()["jobs"]["desktop"]["steps"] if "published app people have" in s.get("name", ""))
    assert "--from" in step["run"] and "--rollback --from" in step["run"]
    assert "continue-on-error" not in step and "!cancelled()" in step["if"]
