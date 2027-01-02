"""Shared fixtures. Tests read names and ids from the fictional workspaces instead of writing them out, so the
specificity scan holds for tests too."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

import pytest
import yaml

# Records the store shares between callers refuse every change in a test run, so a caller that writes to one fails.
os.environ.setdefault("THIMBLEBY_FREEZE_SHARED", "1")

from tests import speedups  # noqa: E402
from tests.parts import in_part  # noqa: E402

# Faster parsing, plugin lookup, route validators and prepared workspaces; before the product's modules are imported.
speedups.install()


def pytest_ignore_collect(collection_path: Path) -> bool | None:
    """With `TEST_PART` set, the test files of the other parts are left out (`tests/parts.py`)."""
    part = os.environ.get("TEST_PART")
    if part and collection_path.name.startswith("test_") and collection_path.suffix == ".py":
        return True if not in_part(collection_path, part) else None
    return None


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

from datetime import date as _date  # noqa: E402

# The made-up records are of 2026: a day of theirs reads without its year whatever day the suite runs on. A test about
# the year gives the present day itself.
import engine.written_dates as _written_dates  # noqa: E402
from engine.config import load_config  # noqa: E402
from engine.selfcheck import FIXTURES  # noqa: E402
from engine.storage import Store  # noqa: E402
from engine.workspace import Workspace, init_workspace  # noqa: E402

_written_dates.present_day = lambda: _date(2026, 11, 2)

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
        raw = yaml.safe_load(settings.read_text(encoding="utf-8"))
        raw["plugins"]["enabled"] = []
        settings.write_text(yaml.safe_dump(raw), encoding="utf-8")
        stages_path = target / "config" / "stages.yaml"
        stages = yaml.safe_load(stages_path.read_text(encoding="utf-8"))
        stages["types"] = {kind: value for kind, value in stages["types"].items() if "/" not in kind}
        stages_path.write_text(yaml.safe_dump(stages), encoding="utf-8")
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
    path.write_text(path.read_text(encoding="utf-8").replace("first_go: true", "first_go: false"), encoding="utf-8")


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
    test, and a test never changes them. A test that wants a home makes its own (`tests.platforms.set_home`)."""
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
        "[user]\n\tname = Test\n\temail = test@example.com\n[init]\n\tdefaultBranch = main\n", encoding="utf-8"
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
def _no_parsed_calendars() -> None:
    """The calendars parsed lately are kept for the whole process; each test starts with none kept."""
    from engine.connectors.calendar import forget_parsed

    forget_parsed()


@pytest.fixture(autouse=True)
def _no_scripted_stand_in() -> None:
    """A scripted stand-in answer is kept for the whole process; each test starts with the stand-in's own rules."""
    from engine.ai.adapters.stub import set_responder

    set_responder(None)


@pytest.fixture(autouse=True)
def _acts_finish_before_the_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    """A yes to several acts is answered after two seconds at most, with those still waiting for their turn. On a busy
    computer that may be all but the first, so a test waits until they are done; one about the waiting sets its own."""
    from engine.act_run import ActRun

    wait = ActRun.wait
    monkeypatch.setattr(ActRun, "wait", lambda self, seconds: wait(self, max(seconds, 60.0)))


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


# ---- no test reaches the network -------------------------------------------------------------------------------------
#
# Every socket a test process opens may connect only to this computer: the test servers, the browser and the app's own
# answers are on loopback. Any other connection is refused where it is made, with an error that names the host, and the
# test that made it fails at its end even when the code under test swallowed the error (a client that took the refusal
# for "offline", say). A proxy named in the environment is dropped for the run, so a client can't reach a real service
# through a proxy that listens on loopback. A test stands in for a service with a mock transport or a fake client.

_LOOPBACK_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}
_PROXY_VARIABLES = ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")
#: The hosts tests tried to reach since the current test started, in order.
REACHED: list[str] = []


class RealNetworkRefused(ConnectionRefusedError):
    """A test tried to connect to a host that isn't this computer."""


def _loopback(host: object) -> bool:
    import ipaddress

    name = str(host).strip("[]").lower().split("%", 1)[0]
    if name in _LOOPBACK_NAMES or name.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return address.is_loopback or address.is_unspecified or bool(mapped and mapped.is_loopback)


def _refuse(host: object, port: object) -> None:
    where = f"{host}:{port}" if port is not None else str(host)
    REACHED.append(where)
    raise RealNetworkRefused(f"a test tried to reach {where}; tests never reach the network")


def _install_socket_guard() -> None:
    import socket

    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex
    real_create = socket.create_connection

    def place(address: object) -> tuple[object, object] | None:
        """The host and port of an internet address; None for a local socket's path."""
        if isinstance(address, tuple) and address:
            return address[0], address[1] if len(address) > 1 else None
        return None

    def connect(self, address):
        found = place(address)
        if found is not None and not _loopback(found[0]):
            _refuse(*found)
        return real_connect(self, address)

    def connect_ex(self, address):
        found = place(address)
        if found is not None and not _loopback(found[0]):
            _refuse(*found)
        return real_connect_ex(self, address)

    def create_connection(address, *args, **kwargs):
        # Refused by name before the name is looked up, so the message says which service it was.
        found = place(address)
        if found is not None and not _loopback(found[0]):
            _refuse(*found)
        return real_create(address, *args, **kwargs)

    socket.socket.connect = connect  # type: ignore[method-assign]
    socket.socket.connect_ex = connect_ex  # type: ignore[method-assign]
    socket.create_connection = create_connection


_install_socket_guard()
for _variable in _PROXY_VARIABLES:
    os.environ.pop(_variable, None)


@pytest.fixture(autouse=True)
def _no_real_network() -> object:
    """A test that tried to reach a host other than this computer fails, naming the host, whatever the code did with
    the refusal."""
    REACHED.clear()
    yield
    if REACHED:
        tried = ", ".join(dict.fromkeys(REACHED))
        REACHED.clear()
        pytest.fail(f"This test tried to reach the network ({tried}). Stand in for the service instead.")


class KeyedServices:
    """The adapters an account's check makes, in place of real ones: each answers like the stand-in for a key it takes
    and refuses, or fails as told, for one it doesn't. `asked` holds each (key, model) asked for."""

    def __init__(self) -> None:
        self.refused: dict[str, str] = {}  # key -> the kind of failure
        self.asked: list[tuple[str | None, str]] = []

    def __call__(self, settings: Any, secret: str | None = None, **_: Any) -> Any:
        from engine.ai.adapters.stub import StubAdapter
        from engine.ai.task import AiError

        services = self

        class Service(StubAdapter):
            def run(self, task: Any, model: str) -> Any:
                services.asked.append((secret, model))
                if secret in services.refused:
                    raise AiError(services.refused[secret], "refused")
                return StubAdapter(settings).run(task, model)

        return Service(settings)


@pytest.fixture
def services_answer(monkeypatch: pytest.MonkeyPatch) -> KeyedServices:
    """Every AI service takes any key and answers, unless the test says which it refuses."""
    from engine.ai.adapters import ADAPTERS

    services = KeyedServices()
    for name in [n for n in ADAPTERS if n != "stub"]:
        monkeypatch.setitem(ADAPTERS, name, services)
    return services


@pytest.fixture
def services_out_of_reach(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every AI service answers as one that can't be reached, through the adapters' own transport: for a test that
    saves or checks an account and isn't about what its service says. A service on this computer keeps its real client,
    and so does a test that hands the adapter a transport of its own."""
    import inspect
    from urllib.parse import urlsplit

    import httpx

    from engine.ai.adapters import ADAPTERS

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no network in this test", request=request)

    # The adapters that reach a service over the web are the ones that take a transport.
    for adapter in [a for a in ADAPTERS.values() if "transport" in inspect.signature(a.__init__).parameters]:
        real = adapter.__init__

        def init(self, settings, secret=None, *, transport=None, _real=real, **more):
            if transport is None and not _loopback(urlsplit(settings.base_url or "").hostname):
                transport = httpx.MockTransport(down)
            _real(self, settings, secret, transport=transport, **more)

        monkeypatch.setattr(adapter, "__init__", init)


@pytest.fixture
def mail_server_out_of_reach(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every mail server answers as one that can't be reached: for a test that adds a mailbox and isn't about what the
    server holds."""
    import engine.connectors.mailbox as mailbox
    from engine.connectors import ConnectorError

    def down(settings):
        raise ConnectorError("offline", "couldn't reach the mail server")

    monkeypatch.setattr(mailbox, "_open", down)


@pytest.fixture(autouse=True)
def _no_real_network_in_the_trial(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never reach a mail server or a web address: the trial read that checks a source before it is added sees a
    mailbox with an inbox and a sent folder, and finds a web address readable. A test that stands in for the network
    itself (by replacing the mail library, the web client or its transport) is asked, as the product is; a file or a
    folder is real."""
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
        answered = net.WebClient.request is not real_web or net.TRANSPORT is not None
        if connector.network and not getattr(settings, "file", "").strip() and not answered:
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

    example = yaml.safe_load(
        (Path(__file__).parent / "fixtures" / "ai" / "example-account.yaml").read_text(encoding="utf-8")
    )
    data = yaml.safe_load(ai_yaml.read_text(encoding="utf-8")) if isinstance(ai_yaml, Path) else ai_yaml
    data.setdefault("providers", {})[example["name"]] = example["provider"]
    if isinstance(ai_yaml, Path):
        ai_yaml.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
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


#: A made-up backup key. Tests that sync use it; no real key is ever read.
MADE_UP_BACKUP_KEY = "made-up backup key for tests only"


def lock_with_a_key(ws, storage: dict, *, key: str = MADE_UP_BACKUP_KEY, name: str = "made-up-backup-key") -> dict:
    """`storage` (the parsed storage.yaml) with the backup key set from a file beside the workspace's folder."""
    key_file = ws.root.parent / name
    key_file.write_text(key, encoding="utf-8")
    storage.setdefault("backups", {})["encrypt"] = f"file:{key_file}"
    return storage


def apart(host) -> None:
    """Each plugin failure the host sees from now on is a separate incident: its clock moves an hour at every look,
    past any back-off, as failures a long while apart would be."""
    import itertools

    hours = itertools.count(0, 3600)
    host._now = lambda: float(next(hours))


@pytest.fixture
def in_november():
    """The test's day is one in the made-up records' own November, for a list that shows recent weeks only: the records
    keep their days, so a test that reads such a list on today's date stops finding them a few weeks later."""
    from datetime import UTC, datetime

    import time_machine

    with time_machine.travel(datetime(2026, 11, 5, 12, tzinfo=UTC), tick=True):
        yield
