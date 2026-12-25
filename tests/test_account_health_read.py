"""Today's account problems come from one grouped read (S-1132): the statements made and the records parsed to answer
it do not grow with the number of sources, and the compact read says of every source what the detailed source list
says of it (identity, whether it is on, its account and sign-in, its sides, its latest try and its last read), so
Today's accounts are the same whichever it asks."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from api.app import create_app
from engine.storage import WriteContext
from engine.workspace import init_workspace
from tests.test_sign_in_accounts import world  # noqa: F401, F811

TOKEN = "account-health-token"
_CTX = WriteContext(actor="pm", trust="trusted", op="test.account-health")
HEALTH = "/api/watch/account-health"
#: Forty more sources may add at most this many statements, never one each.
GROWTH_STATEMENTS = 4
#: And at most this many records parsed for each source added (its latest try, and its latest try that read it).
PARSES_PER_SOURCE = 2
#: What the grouped read of the bigger fixture may make in all.
STATEMENT_CEILING = 40

OUTCOMES = ["ok", "baseline", "failed", "offline", "throttled", None]


class Counter:
    def __init__(self) -> None:
        self.on = False
        self.statements = 0
        self.parses = 0
        self._lock = threading.Lock()

    def sql(self, text: str) -> None:
        if self.on and text.strip().upper() not in ("BEGIN", "ROLLBACK", "COMMIT"):
            with self._lock:
                self.statements += 1

    def reset(self) -> None:
        self.statements = self.parses = 0


def _workspace(root, count: int):
    ws = init_workspace(root, git=False)
    path = ws.config_dir / "watch.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = []
    for n in range(count):
        entries.append(
            {
                "id": f"feed-{n:04d}",
                "connector": "folder",
                "label": f"Folder {n:04d}",
                "enabled": n % 5 != 4,
                "account": f"person{n % 3}@example.com" if n % 2 else None,
                "every_minutes": 30,
                "settings": {"path": f"inbox/{n}", "patterns": ["*.txt"]},
            }
        )
    path.write_text(yaml.safe_dump({**document, "sources": entries}, sort_keys=False), encoding="utf-8")
    return ws


def _runs(store, count: int) -> None:
    with store.transaction() as tx:
        for n in range(count):
            for step, outcome in enumerate(OUTCOMES[n % 5 : n % 5 + 3] or ["ok"]):
                if outcome is None:
                    continue
                data = {
                    "source": f"feed-{n:04d}",
                    "started_at": f"2026-12-0{step + 1}T0{n % 9}:00:00Z",
                    "outcome": outcome,
                }
                if outcome == "failed":
                    data["error_kind"] = "auth" if n % 2 else "outage"
                tx.create("watch_run", data, _CTX)


@pytest.fixture
def make(tmp_path, monkeypatch):
    counter = Counter()
    import engine.storage.store as store_module

    real_connect, real_stored = store_module.connect, store_module._stored

    def connect(path, **how):
        conn = real_connect(path, **how)
        conn.set_trace_callback(counter.sql)
        return conn

    def stored(row):
        if counter.on:
            counter.parses += 1
        return real_stored(row)

    monkeypatch.setattr(store_module, "connect", connect)
    monkeypatch.setattr(store_module, "_stored", stored)
    opened: list[TestClient] = []

    def build(name: str, count: int):
        ws = _workspace(tmp_path / name, count)
        cfg = ws.config(env={}, flags={"server.base_path": "/"})
        app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui")
        _runs(app.state.store, count)
        client = TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})
        client.__enter__()
        opened.append(client)
        return client

    yield build, counter
    for client in opened:
        client.__exit__(None, None, None)


def _measure(client: TestClient, counter: Counter, path: str) -> tuple[int, int]:
    assert client.get(path).status_code == 200  # the first read, so nothing is still starting up
    counter.reset()
    counter.on = True
    try:
        assert client.get(path).status_code == 200
    finally:
        counter.on = False
    return counter.statements, counter.parses


def test_the_account_health_read_does_not_grow_with_the_sources(make):
    build, counter = make
    few = _measure(build("few", 8), counter, HEALTH)
    many = _measure(build("many", 48), counter, HEALTH)
    assert many[0] - few[0] <= GROWTH_STATEMENTS, f"40 more sources added {many[0] - few[0]} statements"
    assert many[0] <= STATEMENT_CEILING, f"{many[0]} statements"
    assert (many[1] - few[1]) <= PARSES_PER_SOURCE * 40, f"40 more sources added {many[1] - few[1]} parsed records"


def test_the_compact_read_says_what_the_source_list_says_of_each_source(make):
    build, _ = make
    client = build("same", 24)
    full = {s["id"]: s for s in client.get("/api/watch").json()}
    compact = client.get(HEALTH).json()
    assert [s["id"] for s in compact] == list(full)  # the same sources, in the same order
    for source in compact:
        whole = full[source["id"]]
        for field in (
            "label",
            "connector",
            "connector_label",
            "enabled",
            "account",
            "account_state",
            "sides",
            "reads",
            "read_at",
        ):
            assert source[field] == whole[field], (source["id"], field)
        want = whole["last"] and {k: whole["last"][k] for k in ("outcome", "error_kind", "started_at", "retry_at")}
        assert source["last"] == want, source["id"]


def test_the_compact_read_gives_the_sign_in_states_the_source_list_gives_for_signed_in_signed_out_and_refused_accounts(
    world,  # noqa: F811
):
    from datetime import UTC, datetime

    from engine import sign_in as flow
    from engine import watch
    from engine.config import load_config
    from engine.storage import Store
    from tests.test_several_accounts import as_started
    from tests.test_sign_in_accounts import ALICE, BOB, inboxes, sign_in

    ws, c, api = world
    sign_in(c, api, "alice")
    sign_in(c, api, "bob")
    by_account = inboxes(ws)
    assert c.delete(f"{api}/sign-ins/p18/service?account={flow.account_key(ALICE)}").status_code == 200
    store = Store(ws.db_path, cfg=load_config(ws.config_dir, env={}))
    try:
        watch._record(store, by_account[BOB]["id"], datetime.now(UTC), 0.0, "failed", error_kind="auth", error="no")
    finally:
        store.close()
    app = as_started(ws)
    full = {s["id"]: s for s in app.get(f"{api}/watch").json()}
    compact = {s["id"]: s for s in app.get(f"{api}/watch/account-health").json()}
    assert list(compact) == list(full)
    states = {compact[by_account[a]["id"]]["account_state"] for a in (ALICE, BOB)}
    assert states == {"signed_out", "expired"}  # the cases the test is about were reached
    for source_id, source in compact.items():
        for field in ("account", "account_state", "enabled", "read_at", "reads", "sides"):
            assert source[field] == full[source_id][field], (source_id, field)
        assert (source["last"] or {}).get("outcome") == (full[source_id]["last"] or {}).get("outcome")


GOLDEN = Path(__file__).parent / "data" / "watch_list_golden.json"
MOMENT = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


def detailed_list(tmp_path) -> str:
    """The source list of the fixture's 24 sources, as the server answers it with the clock held still."""
    import time_machine

    ws = _workspace(tmp_path / "golden", 24)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    with time_machine.travel(MOMENT, tick=False):
        app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui")
        _runs(app.state.store, 24)
        with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
            body = client.get("/api/watch").json()
    return json.dumps(body, sort_keys=True, indent=1) + "\n"


def test_the_detailed_source_list_answers_exactly_as_it_did_before_the_grouped_read(tmp_path):
    """Reading the settings, names and sign-ins once for the request changes no answer of the source list."""
    assert detailed_list(tmp_path) == GOLDEN.read_text(encoding="utf-8")


def test_the_source_list_works_each_source_out_from_its_own_settings_and_reads_no_message_to_count_them(
    tmp_path, monkeypatch
):
    """The list's work grows with the sources, not with their square, and a source's messages are counted in the
    database, however many there are."""
    from engine.config.schema import WatchSource
    from engine.storage.store import Tx

    ws = _workspace(tmp_path / "many", 60)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui")
    dumped, read = [], []
    dump, find = WatchSource.model_dump, Tx.find
    monkeypatch.setattr(WatchSource, "model_dump", lambda self, **kw: dumped.append(self.id) or dump(self, **kw))
    monkeypatch.setattr(Tx, "find", lambda self, kind, equals: read.append(kind) or find(self, kind, equals))
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        dumped.clear()
        read.clear()
        assert len(client.get("/api/watch").json()) == 60
    assert len(dumped) <= 2 * 60
    assert "snapshot" not in read
