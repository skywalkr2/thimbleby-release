"""Shared fixtures. Tests read names and ids from the fictional workspaces instead of writing them out, so the
specificity scan holds for tests too."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

import pytest
import yaml

# Records the store shares between callers refuse every change in a test run, so a caller that writes to one fails.
os.environ.setdefault("THIMBLEBY_FREEZE_SHARED", "1")

from tests import speedups  # noqa: E402

# Faster parsing, plugin lookup, route validators and prepared workspaces; before the product's modules are imported.
speedups.install()

# CI's later-clock job: TEST_CLOCK_DAYS_AHEAD moves the date every test process sees that many days on, still ticking,
# so a test that mixes a fixed date with the real one fails now rather than on that day. TEST_CLOCK_AT starts every test
# process at one moment instead (an ISO moment in UTC, such as 2026-12-11T01:30:00Z), still ticking, so a run across
# midnight UTC can be made on purpose; it wins when both are set. Only the date moves: the clocks
# that time waits stay real, and programs a test starts see the real date.
if os.environ.get("TEST_CLOCK_AT") or os.environ.get("TEST_CLOCK_DAYS_AHEAD"):
    from datetime import UTC, datetime, timedelta

    import time_machine

    if os.environ.get("TEST_CLOCK_AT"):
        _moment = datetime.fromisoformat(os.environ["TEST_CLOCK_AT"].replace("Z", "+00:00"))
        if _moment.tzinfo is None:
            _moment = _moment.replace(tzinfo=UTC)
    else:
        _moment = datetime.now(UTC) + timedelta(days=int(os.environ["TEST_CLOCK_DAYS_AHEAD"]))
    time_machine.travel(_moment, tick=True).start()

import api.app as _api_app  # noqa: E402

_real_create_app = _api_app.create_app


def _create_app_with_the_test_session(ws, cfg, token, *args, **kwargs):
    """Tests give `create_app` a short install token and then send it as the bearer. The app takes only a session as
    the bearer, so the token is also pinned as a session value here, which keeps every test on the header path. A test
    of the install token itself builds the app with `_real_create_app` (`tests/test_session.py`)."""
    app = _real_create_app(ws, cfg, token, *args, **kwargs)
    app.state.sessions.pin(token)
    return app


_api_app.create_app = _create_app_with_the_test_session

from engine.config import load_config  # noqa: E402
from engine.selfcheck import FIXTURES  # noqa: E402
from engine.storage import Store  # noqa: E402
from engine.workspace import Workspace, init_workspace  # noqa: E402

# Text a person reads that names a settings file, a key, a secret reference or a command fails the response while the
# whole suite runs (api/screen_text.py).
os.environ["COCKPIT_CHECK_WORDING"] = "1"

# Run the same core suite against copied fixtures without bundled contributions.
# Plugin contract tests are run separately with their plugins explicitly enabled.
_CORE_FIXTURES = None
if os.environ.get("COCKPIT_TEST_CORE_ONLY") == "1":
    _CORE_FIXTURES = tempfile.TemporaryDirectory(prefix="cockpit-core-fixtures-")
    copied = []
    for original in FIXTURES:
        target = Path(_CORE_FIXTURES.name) / original.name
        shutil.copytree(original, target)
        settings = target / "config" / "workspace.yaml"
        raw = yaml.safe_load(settings.read_text())
        raw["plugins"]["enabled"] = []
        settings.write_text(yaml.safe_dump(raw))
        stages_path = target / "config" / "stages.yaml"
        stages = yaml.safe_load(stages_path.read_text())
        stages["types"] = {kind: value for kind, value in stages["types"].items() if "/" not in kind}
        stages_path.write_text(yaml.safe_dump(stages))
        for child in (target / "data").iterdir():
            if child.is_dir():
                shutil.rmtree(child)
        copied.append(target)
    FIXTURES = tuple(copied)

DEMO_A, DEMO_B = FIXTURES


def fixture_records(ws_root: Path, kind: str) -> list[dict]:
    path = ws_root / "data" / f"{kind}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


@pytest.fixture(params=[(0, 30), (23, 30)], ids=["00:30 UTC", "23:30 UTC"])
def moment(request):
    """The moment a test runs at: just after midnight UTC, when a workspace that is behind UTC is still on yesterday's
    date, and late the same UTC day. Ask for it before any fixture that makes records, and read "today" the way the
    code does (the workspace's zone), never from the UTC date."""
    from datetime import UTC, datetime

    import time_machine

    hour, minute = request.param
    with time_machine.travel(datetime(2026, 11, 10, hour, minute, tzinfo=UTC), tick=False):
        yield datetime.now(UTC)


@pytest.fixture(params=FIXTURES, ids=lambda p: p.name)
def demo(request: pytest.FixtureRequest) -> Path:
    return request.param


@pytest.fixture
def store(tmp_path: Path, demo: Path) -> Store:
    s = Store(tmp_path / "test.db", cfg=load_config(demo / "config", env={}))
    yield s
    s.close()


def without_first_go(config_dir: Path) -> None:
    """Let AI runs start on their own in a workspace's copy of the fixture settings. The first runs wait for one go
    by default (`first_go`), which only the tests about that wait should see."""
    path = config_dir / "ai.yaml"
    path.write_text(path.read_text().replace("first_go: true", "first_go: false"))


@pytest.fixture
def workspace(tmp_path: Path, demo: Path) -> Workspace:
    ws = init_workspace(tmp_path / "ws", template=demo)
    without_first_go(ws.config_dir)
    return ws


# ---- no test reaches the developer's own home, app data or workspace ---------------------------------------------

REAL_HOME = Path.home()
#: Where a person's own marker of the workspace started last is kept: no test may change it.
_REAL_LAST_WORKSPACE = REAL_HOME / ".thimbleby" / "last-workspace"
#: Settings a deployment gives through the environment, and the places that name a workspace: none reaches a test.
_DEPLOYMENT_PREFIXES = ("THIMBLEBY__", "COCKPIT__")
_DEPLOYMENT_NAMES = ("THIMBLEBY_WORKSPACE", "COCKPIT_WORKSPACE", "THIMBLEBY_PACKAGES", "COCKPIT_PACKAGES")
_PLACES = (
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_CACHE_HOME",
    "XDG_STATE_HOME",
    "XDG_BIN_HOME",
    "APPDATA",
    "LOCALAPPDATA",
)
#: Caches the tools a test starts keep in the real home; they are kept where they are so nothing is downloaded again.
_KEPT_CACHES = {
    "UV_CACHE_DIR": REAL_HOME / ".cache" / "uv",
    "npm_config_cache": REAL_HOME / ".npm",
    "PLAYWRIGHT_BROWSERS_PATH": REAL_HOME / ".cache" / "ms-playwright",
}


def _stamp(path: Path) -> tuple[bool, int]:
    try:
        return True, path.stat().st_mtime_ns
    except OSError:
        return False, 0


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch):
    """Every test has its own home folder and app-data places, and none of the deployment's settings or workspace
    names: the workspace started last, the add-ons folder and the settings a person's own computer holds never reach a
    test, and a test never changes them. A test that wants a home makes its own (`monkeypatch.setenv("HOME", ...)`)."""
    home = tmp_path_factory.mktemp("home")
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    for name in _PLACES:
        monkeypatch.delenv(name, raising=False)
    for name in [n for n in os.environ if n.startswith(_DEPLOYMENT_PREFIXES) or n in _DEPLOYMENT_NAMES]:
        monkeypatch.delenv(name, raising=False)
    for name, kept in _KEPT_CACHES.items():
        if name not in os.environ:
            monkeypatch.setenv(name, str(kept))
    # What git reads from the home folder: an identity of its own, so a commit never depends on the developer's.
    (home / ".gitconfig").write_text(
        "[user]\n\tname = Test\n\temail = test@example.com\n[init]\n\tdefaultBranch = main\n"
    )
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    before = _stamp(_REAL_LAST_WORKSPACE)
    yield home
    assert _stamp(_REAL_LAST_WORKSPACE) == before, "a test changed the real last-workspace marker in the home folder"


@pytest.fixture(autouse=True)
def _no_packet_helpers(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """The worker builds packets in the app, so a test starts no helper process. A test module that is about the helpers
    sets `WITH_HELPERS = True`."""
    if not getattr(request.module, "WITH_HELPERS", False):
        monkeypatch.setattr("engine.worker.Worker.packet_pool", lambda self: None)


@pytest.fixture(autouse=True)
def _no_held_accounts() -> None:
    """The gates that pace an account's requests are kept for the whole process; each test starts with none held."""
    from engine import gate

    gate.reset()


@pytest.fixture(autouse=True)
def _no_scripted_stand_in() -> None:
    """A scripted stand-in answer is kept for the whole process; each test starts with the stand-in's own rules."""
    from engine.ai.adapters.stub import set_responder

    set_responder(None)


@pytest.fixture(autouse=True)
def _no_temp_folder_notice(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests work in temporary folders on purpose; the command's "this folder is emptied" notice is tested directly."""
    monkeypatch.setattr("engine.cli.system_temp_roots", lambda: ())


@pytest.fixture(autouse=True)
def _own_addons_folder(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """No test installs an add-on into the person's real add-ons folder, or leaves one on the import path for the next
    test: each starts with its own empty folder as the app's data place. Not through the setting's environment variable,
    which settings loaded from the environment would read as a changed setting waiting for a restart."""
    import sys

    from engine import addons

    own = tmp_path_factory.mktemp("addons")
    monkeypatch.setattr(addons, "default_folder", lambda: own)
    monkeypatch.setattr(addons, "_active", None)
    # A test never moves what an earlier install left in the environment running it.
    monkeypatch.setattr("engine.pack_install.environment_places", lambda: [])
    before = list(sys.path)
    yield
    sys.path[:] = before


@pytest.fixture(autouse=True)
def _no_product_feed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never read the product's own catalog feed over the network: the routes see a build without one, and a test
    of the feed itself reads `engine.shipped.product` directly."""
    import api.pack_routes as pack_routes

    real = pack_routes.product
    monkeypatch.setattr(pack_routes, "product", lambda *a, **k: {**real(*a, **k), "pack_catalog": None})
    import engine.worker as worker_module

    real_worker = worker_module.shipped_product
    monkeypatch.setattr(
        worker_module,
        "shipped_product",
        lambda *a, **k: {**real_worker(*a, **k), "pack_catalog": None, "release_feed": None},
    )


@pytest.fixture(autouse=True)
def _no_report_address(monkeypatch: pytest.MonkeyPatch) -> None:
    """The build's own report address is blank in tests, as the release feed is: Report a problem is offered only where
    a test names an address."""
    import engine.report_send as report_send

    real = report_send.product
    monkeypatch.setattr(report_send, "product", lambda *a, **k: {**real(*a, **k), "report_to": None})


@pytest.fixture(autouse=True)
def _no_real_network_in_the_trial(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never reach a mail server or a web address: the trial read that checks a source before it is added sees a
    mailbox with an inbox and a sent folder, and finds a web address readable. A test that stands in for the network
    itself (by replacing the mail library or the web client) is asked, as the product is; a file or a folder is real."""
    import imaplib
    from types import SimpleNamespace

    import engine.connectors.mailbox as mailbox
    import engine.net as net
    import engine.source_trial as source_trial

    real_list, real_imap, real_web = mailbox.list_folders, imaplib.IMAP4_SSL, net.WebClient.request
    real_read = source_trial._read_once

    def folders(settings):
        if mailbox.list_folders is not real_list or imaplib.IMAP4_SSL is not real_imap:
            return mailbox.list_folders(settings)
        return SimpleNamespace(names=("INBOX", "Sent"), sent="Sent")

    def read_once(connector, settings, **where):
        if connector.network and not getattr(settings, "file", "").strip() and net.WebClient.request is real_web:
            return None
        return real_read(connector, settings, **where)

    monkeypatch.setattr(source_trial, "mailbox_folders", folders)
    monkeypatch.setattr(source_trial, "_read_once", read_once)


@pytest.fixture(autouse=True)
def _client_at_the_apps_address(monkeypatch: pytest.MonkeyPatch) -> None:
    """The app answers only to its own address (design 12.1), so a test client built on an app starts at that address,
    read from the app's own settings, unless the test names another one. This is the one place the tests follow the
    rule; the product allows no test address."""
    from starlette.testclient import TestClient

    original = TestClient.__init__

    def at_the_apps_address(self, app, *args, **kwargs):
        worker = getattr(getattr(app, "state", None), "worker", None)
        if "base_url" not in kwargs and not args and worker is not None:
            server = worker.cfg.server
            # The address a person would open: the listen address, or the public one when hosted.
            kwargs["base_url"] = (server.mode == "hosted" and server.public_url) or f"http://127.0.0.1:{server.port}"
        original(self, app, *args, **kwargs)

    monkeypatch.setattr(TestClient, "__init__", at_the_apps_address)


def add_example_account(ai_yaml: Path | dict) -> tuple[str, str, str]:
    """Add the example AI account (tests/fixtures/ai/example-account.yaml: a key from an environment variable) to an
    ai.yaml, a file written back or its loaded dict. The fictional workspaces list only the stand-in account, so
    tests about keys and model names add this one. Returns (name, model, env var)."""
    import yaml

    example = yaml.safe_load((Path(__file__).parent / "fixtures" / "ai" / "example-account.yaml").read_text())
    data = yaml.safe_load(ai_yaml.read_text()) if isinstance(ai_yaml, Path) else ai_yaml
    data.setdefault("providers", {})[example["name"]] = example["provider"]
    if isinstance(ai_yaml, Path):
        ai_yaml.write_text(yaml.safe_dump(data, sort_keys=False))
    return example["name"], example["model"], example["env"]


def connection_answer(task) -> str:
    """What a working account answers the connection test with: the plain ok line for each kind of work, and one lesson
    to keep for the learning round-trip."""
    from engine.ai.learning_check import CHECK_REQUEST

    if task.request != CHECK_REQUEST:
        return '{"ok": true}'
    lesson = {"op": "lesson.add", "text": "Ask whoever owns the delivery.", "guard": "Name the delivery's owner."}
    return json.dumps({"summary": "A lesson.", "topic": "delivery dates", "ops": [lesson]})


@pytest.fixture
def first_window_held(monkeypatch):
    """A source's first window held for the go, as a look further back still is: the fixture for tests of the go path
    (connecting a source is the go for its first window, so nothing else holds it)."""
    from engine import source_intake

    def held(ws, store, cfg, source, now, router=None, back_to=None, from_now=False):
        return source_intake._take(
            ws, store, cfg, source, now, router, source_intake._onboarding_accept(store, source, now, back_to)
        )

    monkeypatch.setattr(source_intake, "take_in", held)
