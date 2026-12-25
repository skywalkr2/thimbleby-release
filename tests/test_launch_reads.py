"""The reads of the app's launch and Today's week (S-1168, S-1169): the projects list, the setup steps, the business
setup, the week ahead and the Monday brief. Each reads in proportion to what it shows (open items, the paid runs, the
records filed under a side) and not to the history behind it, and each answers what the walks it replaced answered."""

import pytest
from fastapi.testclient import TestClient

import engine.storage.store as store_module
from api.app import create_app
from engine.projects import chain, project_of, spent_by_project, spent_on
from engine.records import referrers, referrers_among
from engine.storage import Store, WriteContext
from engine.storage.store import whole_kind_read
from engine.workspace import Workspace, init_workspace

_PM = WriteContext(actor="pm", trust="trusted", op="test")
TOKEN = "launch-reads-token"
ROUTES = ["/api/projects", "/api/setup", "/api/setup/business", "/api/week-ahead", "/api/brief?form=monday"]
#: The kinds whose records are the history of a long-used workspace: no launch read walks them whole.
HISTORY = ("request", "run", "fact", "source", "snapshot", "changeset")
_RUN = {"provider": "p", "model": "m", "tier": "fast", "task": "notes", "outcome": "ok"}


@pytest.fixture
def served(tmp_path):
    root = tmp_path / "ws"
    init_workspace(root, git=False)
    ws = Workspace(root)
    app = create_app(ws, ws.config(env={}, flags={"server.base_path": "/"}), TOKEN, ui_dist=tmp_path / "no-ui")
    app.state.sessions.pin(TOKEN)
    with TestClient(app, base_url="http://127.0.0.1:8765", headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client, app.state.store


def _owner(tx) -> list[dict]:
    """An owner for to-dos: a person made for the test."""
    return [{"person": tx.create("person", {"full_name": "Test Owner"}, _PM).id}]


def _history(store: Store, count: int, start: int, owners: list[dict]) -> None:
    """Finished work nothing on the launch reads is about: done requests with their unpaid runs, finished to-dos and
    facts that name no day."""
    with store.transaction() as tx:
        for n in range(start, start + count):
            request = tx.create(
                "request",
                {
                    "task": "notes",
                    "origin": "input",
                    "state": "done",
                    "created_at": "2026-01-01T00:00:00Z",
                    "note": str(n),
                },
                _PM,
            ).id
            tx.create("run", {"request": request, **_RUN, "started_at": "2026-01-01T00:00:00Z"}, _PM)
            tx.create("action", {"text": f"Finished {n}", "status": "done", "owners": owners}, _PM)
            tx.create("fact", {"text": f"A thing that was true {n}"}, _PM)


def _parsed_and_whole(client, store: Store, url: str) -> tuple[int, set[str]]:
    """How many stored rows the route turned into records, and the kinds it read whole."""
    real, count, seen = store_module._stored, {"n": 0}, []

    def counting(row):
        count["n"] += 1
        return real(row)

    # The route runs on the server's own threads, each with its own connection: trace every connection the store has
    # open, and any it opens while the route runs.
    real_connect = store_module.connect

    def connect(path, **how):
        conn = real_connect(path, **how)
        conn.set_trace_callback(seen.append)
        return conn

    with store._conns_lock:
        open_now = list(store._all)
    store_module._stored = counting
    store_module.connect = connect
    for conn in open_now:
        conn.set_trace_callback(seen.append)
    try:
        assert client.get(url).status_code == 200
    finally:
        store_module._stored = real
        store_module.connect = real_connect
        for conn in open_now:
            conn.set_trace_callback(None)
    return count["n"], {kind for sql in seen if (kind := whole_kind_read(sql))}


def test_the_launch_reads_do_not_grow_with_finished_history(served):
    client, store = served
    assert client.post("/api/setup/business", json={"name": "Harbor"}).status_code == 200
    with store.transaction() as tx:
        owners = _owner(tx)
    _history(store, 5, 0, owners)
    small = {url: _parsed_and_whole(client, store, url) for url in ROUTES}
    _history(store, 120, 5, owners)
    large = {url: _parsed_and_whole(client, store, url) for url in ROUTES}
    for url in ROUTES:
        assert large[url][0] == small[url][0], f"{url} parsed more records with more history"
        assert not set(HISTORY) & large[url][1], f"{url} read a whole history kind: {large[url][1]}"


def _project(tx, name: str, parent: str | None = None) -> str:
    return tx.create("project", {"name": name, "parent": parent}, _PM).id


def _naive_spent(store, project_id: str) -> float:
    """What the walk of every run answered."""
    from engine.packet import target_of

    view = store.read()
    total, memo = 0.0, {}
    for run in view.list("run"):
        request_id = run.data.get("request")
        if request_id not in memo:
            request = view.get("request", request_id) if request_id else None
            about = target_of(store, request.data) if request else None
            record = view.get(*about) if about else None
            memo[request_id] = any(p.id == project_id for p in chain(view, project_of(record)))
        if memo[request_id]:
            total += run.data.get("cost_usd") or 0.0
    return total


def test_what_is_spent_on_a_project_is_what_the_walk_of_every_run_added_up(served):
    _, store = served
    with store.transaction() as tx:
        owners = _owner(tx)
        series = _project(tx, "Series")
        book = _project(tx, "Book", series)
        other = _project(tx, "Other")
        todo = tx.create("action", {"text": "Write", "project": book, "owners": owners}, _PM).id
        elsewhere = tx.create("action", {"text": "Pay", "project": other, "owners": owners}, _PM).id
        about = {"task": "notes", "origin": "pm", "state": "done", "created_at": "2026-01-01T00:00:00Z"}
        for n, (target, cost) in enumerate(
            [(todo, 0.25), (todo, 0.5), (elsewhere, 1.5), (book, 0.125), (todo, None), (todo, 0.0), (None, 2.0)]
        ):
            request = tx.create(
                "request",
                {**about, "about": {"kind": "action", "id": target} if target in (todo, elsewhere) else None},
                _PM,
            ).id
            if target == book:
                tx.update("request", request, {"about": {"kind": "project", "id": book}}, _PM, read_version=1)
            tx.create(
                "run",
                {
                    "request": request,
                    **_RUN,
                    "started_at": f"2026-01-0{n + 1}T00:00:00Z",
                    "cost_usd": cost,
                },
                _PM,
            )
        tx.create(
            "run",
            {
                "request": "REQ-404",
                **_RUN,
                "started_at": "2026-02-01T00:00:00Z",
                "cost_usd": 9.0,
            },
            _PM,
        )
    every = spent_by_project(store)
    for project_id in (series, book, other):
        assert every.get(project_id, 0.0) == _naive_spent(store, project_id) == spent_on(store, project_id)
    assert every[book] == 0.875 and every[series] == 0.875 and every[other] == 1.5


def test_the_referrers_of_several_projects_are_what_each_one_alone_gave(served):
    _, store = served
    with store.transaction() as tx:
        owners = _owner(tx)
        side = _project(tx, "Side")
        inner = _project(tx, "Inner", side)
        empty = _project(tx, "Empty")
        tx.create("action", {"text": "In the side", "project": side, "owners": owners}, _PM)
        tx.create("action", {"text": "In the inner one", "project": inner, "owners": owners}, _PM)
        tx.create("fact", {"text": "A fact", "project": inner}, _PM)
        tx.create("action", {"text": "Mentions it only in words: " + side, "owners": owners}, _PM)
        tx.create("action", {"text": "Gone", "project": side, "owners": owners}, _PM)
        gone = tx.create("action", {"text": "Deleted", "project": side, "owners": owners}, _PM)
        tx.delete("action", gone.id if hasattr(gone, "id") else gone, _PM, read_version=1)
    view = store.read()
    ids = [side, inner, empty]
    together = referrers_among(view, "project", ids)
    for project_id in ids:
        assert together[project_id] == referrers(view, "project", project_id)
    assert together[empty] == [] and ("project", inner) in together[side] and len(together[inner]) == 2


def test_reading_a_source_with_no_calendar_entries_reads_no_to_do(served, tmp_path, monkeypatch):
    """A mailbox, a feed or a folder keeps no calendar entries, so no promise can be due at one: its read, every few
    minutes, doesn't go over the to-dos to find out."""
    from engine.entry_rules import Plain

    _client, store = served
    with store.transaction() as tx:
        owners = _owner(tx)
        entry = tx.create(
            "event", {"title": "Pick up the key", "start": "2026-10-28T09:00", "source": "calendar", "key": "k#1"}, _PM
        ).id
        tx.create("action", {"text": "Pick up the key", "status": "open", "owners": owners, "due_event": entry}, _PM)
        tx.create("action", {"text": "Done before", "status": "done", "owners": owners, "due_event": entry}, _PM)
        for n in range(40):
            tx.create("action", {"text": f"Open {n}", "status": "open", "owners": owners}, _PM)
    cfg = Workspace(tmp_path / "ws").config(env={})
    real, kinds = store_module._stored, []
    monkeypatch.setattr(store_module, "_stored", lambda row: kinds.append(row["kind"]) or real(row))
    assert Plain(store.read(), cfg, "mailbox").promised == set()
    assert "action" not in kinds
    # The calendar whose entry a promise is due at still knows it, by the entry's key and its series', from the to-dos
    # tied to an entry alone.
    assert Plain(store.read(), cfg, "calendar").promised == {"k#1", "k"}
    assert kinds.count("action") == 2
