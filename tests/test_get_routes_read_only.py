"""Every GET route runs in a read scope, and none of them writes (S-1099): a scope is one snapshot of the database, so a
read that wrote would have to end it, and a person looking at a screen must never change what the screen shows."""

import asyncio

import pytest
from fastapi.routing import APIRoute, _IncludedRouter
from fastapi.testclient import TestClient

from api.app import create_app
from engine.storage import Store
from engine.workspace import Workspace
from tools.perf.seed import seed_workspace

TOKEN = "read-only-token"
#: What a path's name stands for, as the kind of record whose first id fills it.
_KINDS = {
    "person_id": "person",
    "pid": "person",
    "action_id": "action",
    "act_id": "action",
    "request_id": "request",
    "cs_id": "changeset",
    "source_id": "source",
    "src_id": "source",
    "snapshot_id": "snapshot",
    "snapshot": "snapshot",
    "project_id": "project",
    "record_id": "action",
    "qid": "question",
    "version_id": "text_version",
}


def _routes(routes):
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        elif isinstance(route, _IncludedRouter):
            yield from _routes(route.original_router.routes)


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    root = tmp_path_factory.mktemp("get-routes") / "ws"
    seed_workspace(root, "small")
    ws = Workspace(root)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    app = create_app(ws, cfg, TOKEN, ui_dist=root / "no-ui")
    app.state.sessions.pin(TOKEN)
    with TestClient(
        app, base_url=f"http://127.0.0.1:{cfg.server.port}", headers={"Authorization": f"Bearer {TOKEN}"}
    ) as c:
        yield app, c
    app.state.store.close()


def _fingerprint(store: Store) -> tuple:
    conn = store._conn
    return (
        conn.execute("SELECT COALESCE(MAX(seq), 0), COUNT(*) FROM ledger").fetchone()[:],
        conn.execute("SELECT COUNT(*), COALESCE(SUM(version), 0), COALESCE(SUM(deleted), 0) FROM records").fetchone()[
            :
        ],
        conn.execute("SELECT COALESCE(SUM(next), 0) FROM sequences").fetchone()[0],
    )


def _filled(path: str, store: Store) -> str:
    view = store.read()
    out = path
    for part in [p for p in path.split("/") if p.startswith("{")]:
        name = part.strip("{}").split(":")[0]
        kind = _KINDS.get(name)
        records = view.list(kind) if kind else []
        out = out.replace(part, records[0].id if records else "x")
    return out


def test_every_get_route_reads_in_a_scope_and_writes_nothing(served, monkeypatch):
    app, client = served
    store: Store = app.state.store
    # The page that serves the screens, and the live stream (which answers for as long as it is open, and is `async`).
    gets = [
        r
        for r in _routes(app.routes)
        if "GET" in r.methods and r.path != "/{path:path}" and not asyncio.iscoroutinefunction(r.endpoint)
    ]
    assert len(gets) > 100
    writes: list[str] = []
    scoped: list[str] = []
    current: dict[str, str | None] = {"route": None}
    real_transaction, real_scope = Store.transaction, Store.read_scope

    def watching_transaction(self, *a, **kw):
        if current["route"] is not None:
            writes.append(current["route"])
        return real_transaction(self, *a, **kw)

    def watching_scope(self):
        if current["route"] is not None:
            scoped.append(current["route"])
        return real_scope(self)

    monkeypatch.setattr(Store, "transaction", watching_transaction)
    monkeypatch.setattr(Store, "read_scope", watching_scope)
    unscoped: list[str] = []
    before = _fingerprint(store)
    for route in gets:
        url = _filled(route.path, store)
        current["route"] = route.path
        seen_before = len(scoped)
        response = client.get(url)
        current["route"] = None
        assert response.status_code < 500, f"{url} answered {response.status_code}: {response.text[:200]}"
        # An answer of 422 is the request's own parameters refused before it ran (the seed has none to give).
        if type(route).__name__ == "ScopedRoute" and response.status_code != 422 and len(scoped) == seen_before:
            unscoped.append(route.path)
        assert not store._conn.in_transaction, f"{url} left a transaction open on the thread that answered"
    assert not writes, f"GET routes that began a write transaction: {sorted(set(writes))}"
    assert _fingerprint(store) == before, "a GET changed the database"
    assert unscoped == [], f"routes that never entered a read scope: {unscoped}"


def test_the_scope_opens_on_the_thread_that_runs_the_endpoint(served):
    app, client = served
    store: Store = app.state.store
    seen: list[tuple[bool, bool]] = []
    route = next(r for r in _routes(app.routes) if r.path == "/api/status" and "GET" in r.methods)
    inner = route.get_route_handler  # the route exists, and wraps a sync endpoint
    assert type(route).__name__ == "ScopedRoute" and not asyncio.iscoroutinefunction(route.endpoint)
    assert inner is not None
    real = Store.read_scope

    def spying(self):
        manager = real(self)

        class Spy:
            def __enter__(inner_self):
                result = manager.__enter__()
                seen.append((self._conn.in_transaction, getattr(self._local, "snapshot", False)))
                return result

            def __exit__(inner_self, *exc):
                return manager.__exit__(*exc)

        return Spy()

    Store.read_scope = spying  # type: ignore[method-assign]
    try:
        assert client.get("/api/status").status_code == 200
    finally:
        Store.read_scope = real  # type: ignore[method-assign]
    assert seen and all(snapshot for _, snapshot in seen)
    assert not store._conn.in_transaction
