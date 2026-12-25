"""The table of kinds and screens an open page reads again by (`web/src/lib/live-table.json`, design 6.28, S-1947)
misses nothing. Which address each screen's query reads is worked out from `web/src`, which kinds of record the server
reads to answer it is watched at the database (`tests/live_reads.py`), and a query whose family misses one is refused
here: the page would go on showing what a press just changed. A family the table says nothing of reads again after every
change and needs no row. Names and ids come from the fixtures."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import time_machine
from fastapi.testclient import TestClient

from api.app import create_app
from api.routes import change_news
from engine.dispatcher import FIRST_GO
from engine.names import People
from engine.records import REGISTRY
from engine.storage import WriteContext
from engine.worker import Events
from engine.workspace import init_workspace
from tests import live_reads
from tests.conftest import DEMO_A, DEMO_B
from tests.test_live_news import Told
from tests.test_plugin_api_0390_screens_runs import note, opened

NOW = datetime(2026, 10, 20, 14, 0, tzinfo=UTC)
TOKEN = "t"
_W = WriteContext(actor="pm", trust="trusted", op="test")

_ORIGIN = "looks up what a record was made by, which never changes once the record, which names the family, is written"
_FEW = "only a few of these reach it, and the server names the family for those (`{}`)"
_CODES = "read for the codes an act gives away; the yes looks again, and a refused one reads the act again"
#: The kinds that can hold a stored code and are nothing else to an act.
HOLDS_CODES = {
    "action",
    "event",
    "fact",
    "glossary_entry",
    "lesson",
    "note",
    "question",
    "request",
    "rule",
    "series",
    "week_plan",
}
#: The kinds an answer reads and the table leaves out on purpose, each with its reason. Nearly every press writes a
#: request, a change and a signal, so naming those reads a screen again after every press.
LEFT_OUT: dict[tuple[str, str], str] = {
    ("today/agenda", "changeset"): _ORIGIN,
    ("today/schedule", "changeset"): _ORIGIN,
    ("today/week", "changeset"): _ORIGIN,
    ("projects", "signal"): "a to-do kept or put off from a stale line is still open and as late as it was",
    ("watch", "request"): _FEW.format("engine/acquisition.py"),
    ("setup", "request"): _FEW.format("engine/setup.py"),
    ("setup", "changeset"): _FEW.format("engine/setup.py"),
    ("business", "request"): _FEW.format("engine/setup.py"),
    ("business", "action"): _FEW.format("engine/setup.py"),
    ("business", "team"): "who gets a note when a side goes: the Remove question reads it again as it opens",
    ("stages/requests", "request"): _FEW.format("engine/stages.py"),
    **{("acts", kind): _CODES for kind in HOLDS_CODES},
    **{
        (family, kind): _FEW.format("engine/promises.py, engine/deferral.py")
        for family in ("people", "followups")
        for kind in ("changeset", "request", "signal")
    },
}
#: The families in the table whose address no small workspace answers (it needs an add-on's screen, mail read by a real
#: account or a question being asked), with the kinds the code reads for it. A new one is refused until it is put here.
BY_HAND: dict[str, set[str]] = {
    "changes/asking": {"question", "changeset", "request"},
    "full-read": {"watch_run"},
    "handled/work-detail": {"changeset", "request", "source"},
    "panel-document": {live_reads.ADDON},
    "panel-rows": {live_reads.ADDON},
    "stages/history": {live_reads.ADDON, "project"},
}


@pytest.fixture(scope="module")
def table():
    return live_reads.table()


def open_app(tmp_path, template):
    ws = init_workspace(tmp_path / "ws", template=template, git=False, history=True)
    flags = {
        "storage.backups.automatic": False,
        "ui.notifications.enabled": True,  # what waits for a notice is counted only while notices are on
        "ui.notifications.browser": True,
    }
    cfg = ws.config(env={}, flags=flags)
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    base = f"http://127.0.0.1:{cfg.server.port}"
    return cfg, TestClient(app, base_url=base, headers={"Authorization": f"Bearer {TOKEN}"})


def first_ids(store) -> dict[str, list[str]]:
    view = store.read()
    ids = {kind: [record.id for record in view.list(kind)] for kind in REGISTRY}
    return {kind: found if kind == "project" else found[:1] for kind, found in ids.items() if found}


def served(client) -> set[str]:
    paths = client.app.openapi()["paths"]
    return {re.sub(r"\{[^}]*\}", "{}", path).removeprefix("/api/") for path, does in paths.items() if "get" in does}


@pytest.fixture(scope="module")
def families(tmp_path_factory):
    _, client = open_app(tmp_path_factory.mktemp("families"), DEMO_B)
    return live_reads.families(served(client))


@pytest.fixture(scope="module")
def reads(tmp_path_factory, families, table):
    """The kinds each family of the table reads, over both fixtures with one record of every kind added. A query about
    one record is not told of its own kind when the table says it reads that by itself."""
    found: dict[str, set[str]] = {}
    wanted = {family: addresses for family, addresses in families.items() if live_reads.mapped(table, family)}
    for template in (DEMO_A, DEMO_B):
        with time_machine.travel(NOW, tick=False):
            _, client = open_app(tmp_path_factory.mktemp("reads"), template)
            store = client.app.state.store
            live_reads.one_of_each(store, NOW, {kind: held[0] for kind, held in first_ids(store).items()})
            ids = first_ids(store)
            answered: dict[str, set[str]] = {}
            with client:
                for family, addresses in wanted.items():
                    own = family.split("/")[0] in table["reads_its_own_kind"]
                    for url, about in (one for address in addresses for one in _asked(family, address, ids)):
                        if (url, own) not in answered:
                            with live_reads.watching(store) as seen:
                                status = client.get(url).status_code
                            assert status < 500, url
                            if status != 200:
                                continue
                            answered[url, own] = seen - {about} if own else set(seen)
                        found.setdefault(family, set()).update(answered[url, own])
    return found


def _asked(family: str, address: str, ids):
    return [] if family in BY_HAND else live_reads.asked(address, ids)


def test_every_family_of_the_table_names_each_kind_its_answer_is_made_from(table, reads):
    """The hole that left Mark done on a to-do that was done: `record` did not name `action`."""
    reads = reads | BY_HAND
    missed = {
        f"{family}: {kind}"
        for family, kinds in reads.items()
        for kind in kinds
        if not live_reads.named(table, family, kind) and (family, kind) not in LEFT_OUT
    }
    assert not missed, (
        "a page that shows these goes on showing what was there before a press. Name the kind for the family in "
        f"web/src/lib/live-table.json: {sorted(missed)}"
    )


def test_every_family_of_the_table_is_a_query_of_the_app_and_was_asked(table, families, reads):
    asked = set(reads) | set(BY_HAND)
    wanted = {family for family in families if live_reads.mapped(table, family)}
    assert not (unasked := wanted - asked), f"no answer to watch: put these in BY_HAND, with their kinds: {unasked}"
    gone = {
        one for one in [*table["reads"], *BY_HAND] if not any(f == one or f.startswith(f"{one}/") for f in families)
    }
    assert not gone, f"no query of the app reads these any more: {gone}"
    unused = {pair for pair in LEFT_OUT if pair[1] not in reads[pair[0]]}
    assert not unused, f"no longer read, or named: take these out of LEFT_OUT: {unused}"


def test_every_kind_of_record_is_in_the_table(table, reads):
    """A kind the page doesn't know reads everything again, as a press on a view, a copied message or a series did."""
    known = {kind for kinds in table["reads"].values() for kind in kinds} - {live_reads.ADDON}
    nowhere = set(table["named_by_no_screen"])
    assert known | nowhere == set(REGISTRY) and not known & nowhere


# ---- real presses ----------------------------------------------------------------------------------------------------


def answers(client, families, store) -> dict[str, dict[str, object]]:
    """What the server says now to each family's address."""
    ids = first_ids(store)
    said: dict[str, object] = {}
    found: dict[str, dict[str, object]] = {}
    for family, addresses in families.items():
        for address in addresses:
            if address in live_reads.OF_ANY_RECORD or ("{}" in address and address not in live_reads.ABOUT):
                continue
            for url, _ in live_reads.asked(address, ids):
                if url not in said:
                    answer = client.get(url)
                    assert "{}" in address or answer.status_code == 200, f"{url}: {answer.text}"
                    said[url] = answer.json() if answer.status_code == 200 else answer.status_code
                    if address == "status":
                        said[url].pop("version")  # counts every change, and no screen shows it
                found.setdefault(family, {})[url] = said[url]
    return found


@pytest.fixture
def pressed(tmp_path, families, table):
    """Press, and hold every answer that changed against what the page would read again."""
    with time_machine.travel(NOW, tick=False):
        cfg, client = open_app(tmp_path, DEMO_B)
        store = client.app.state.store
        shown = {family: addresses for family, addresses in families.items() if live_reads.mapped(table, family)}
        with client:
            screen = Told(client, store)
            last: dict[str, Any] = {"at": None, "said": {}}

            def press(what: str, act) -> set[str]:
                # What was read after the press before stands while nothing was written since.
                if last["at"] != store.read().ledger_position():
                    last["said"] = answers(client, shown, store)
                    screen.news()
                before = last["said"]
                act()
                news = screen.news()
                assert news["kinds"], f"{what}: it read everything, or wrote nothing"
                told = set(news.get("families", []))
                stale = set()
                changed = set()
                last.update(at=store.read().ledger_position(), said=answers(client, shown, store))
                for family, now in last["said"].items():
                    if all(said == before[family].get(url, said) for url, said in now.items()):
                        continue
                    changed.add(family)
                    named = any(live_reads.named(table, family, kind) for kind in news["kinds"])
                    if not named and not told & {family, family.split("/")[0]}:
                        stale.add(family)
                assert not stale, f"{what} wrote {news['kinds']}; these go on showing the old answer: {sorted(stale)}"
                return changed

            yield client, cfg, store, press


def test_no_answer_a_press_changes_is_left_unread(pressed):
    """The auditor's presses on to-dos, people and projects, each read back at every address of the table."""
    client, _, store, press = pressed
    view = store.read()
    todo = next(a for a in view.list("action") if a.data["status"] == "open" and a.data.get("project"))
    owner, project = todo.data["owners"][0]["person"], todo.data["project"]
    made: dict[str, str] = {}

    def post(path: str, body: dict | None = None):
        answer = client.post(f"/api/{path}", json=body or {})
        assert answer.status_code == 200, f"{path}: {answer.text}"
        return answer.json()

    def add():
        body = {"text": "Fold the paper samples", "owners": [owner], "project": project}
        made["todo"] = post("todos", body)["action"]

    assert {"open-items", "people", "projects"} <= press("Adding a to-do", add)
    own = f"actions/{made['todo']}"
    press("On hold", lambda: post(f"{own}/hold", {"waiting_for": "the paper"}))
    press("Off hold", lambda: post(f"{own}/unhold"))
    done = press("Mark done", lambda: post(f"{own}/status", {"status": "done"}))
    assert {"open-items", "open-items/done", "people", "projects"} <= done
    press("Reopen", lambda: post(f"{own}/status", {"status": "open"}))
    press("Drop", lambda: post(f"{own}/drop", {"reason": "Not needed"}))
    renamed = press("A person's new name", lambda: post(f"people/{owner}", {"full_name": "Wilma Oxley"}))
    assert {"open-items", "people"} <= renamed
    moved = press("A project's new name", lambda: post(f"projects/{project}", {"name": "Second printing"}))
    assert {"open-items", "projects"} <= moved
    press("A new person", lambda: post("people", {"full_name": "Ada Finch"}))
    question = next(q for q in view.list("question") if q.data["status"] not in ("answered", "dropped"))
    dropped = press("Dropping a question", lambda: post(f"questions/{question.id}/drop", {"reason": "Settled"}))
    assert "open-items" in dropped


def test_what_the_server_names_beside_the_kinds_covers_what_the_table_leaves_out(pressed):
    """A put-off, an ending that waits for the person's Keep and set aside, a source's own reading, a note handed in, a
    run held for the first go, and a request about a project of a side."""
    client, cfg, store, press = pressed
    todo = next(a for a in store.read().list("action") if a.data["status"] == "open")
    other = next(p.id for p in store.read().list("person") if p.id != People(store, cfg).pm)
    # A promise of theirs, due tomorrow: only the promise rule says it is time to chase, and an ending held stops it.
    promised = {
        "owners": [{"person": other}],
        "promised_to": [People(store, cfg).pm],
        "due": (NOW + timedelta(days=1)).date().isoformat(),
    }
    with store.transaction() as tx:
        tx.update("action", todo.id, promised, _W, read_version=todo.version)

    def write(act) -> None:
        with store.transaction() as tx:
            act(tx)
        client.app.state.events.wrote()

    held = [
        {"index": 0, "op": {"op": "action.close", "id": todo.id}, "status": "held", "label": "Close it", "group": "g"}
    ]
    made: dict[str, str] = {}

    def hold_an_ending(tx) -> None:
        at = {"created_at": NOW.isoformat()}
        made["request"] = tx.create("request", {"task": "extract", "origin": "input", "state": "review", **at}, _W).id
        change = {"request": made["request"], "ops": held, "status": "held", "trust": "trusted", **at}
        change_id = tx.create("changeset", change, _W).id
        tx.update("request", made["request"], {"changeset": change_id}, _W, read_version=1)

    def set_it_aside(tx) -> None:
        tx.update("request", made["request"], {"dismissed": True, "dismissed_from": "review"}, _W, read_version=2)

    def tell_them(tx) -> None:
        told = {"told": {other: (NOW - timedelta(days=9)).date().isoformat()}}
        tx.update("action", todo.id, told, _W, read_version=tx.get("action", todo.id).version)

    def read_from_a_source(tx) -> None:
        source = cfg.watch.sources[0].id
        waiting = {"task": "extract", "origin": "input", "state": "queued", "intake": source}
        tx.create("request", {**waiting, "created_at": NOW.isoformat()}, _W)

    assert {"followups", "people"} & press("An ending waits for a Keep", lambda: write(hold_an_ending))
    assert {"followups", "people"} & press("The ending is set aside", lambda: write(set_it_aside))
    press("A source's message waits to be read", lambda: write(read_from_a_source))
    press("They were told", lambda: write(tell_them))
    days = client.get("/api/followups").json()[0]["defer_days"][0]["days"]
    until = (NOW.date() + timedelta(days=days)).isoformat()

    def put_off() -> None:
        assert client.post(f"/api/actions/{todo.id}/defer", json={"until": until}).status_code == 200

    assert "followups" in press("Put off", put_off)

    def hold_for_the_go(tx) -> None:
        held = {"state": "needs_you", "approval": "required", "waiting": FIRST_GO, "created_at": NOW.isoformat()}
        made["held"] = tx.create("request", {"task": "extract", "origin": "input", **held}, _W).id

    def let_it_go(tx) -> None:
        tx.update("request", made["held"], {"dismissed": True, "waiting": None}, _W, read_version=1)

    def about_a_side(tx) -> None:
        side = client.get("/api/setup/business").json()["sides"][0]["project"]
        work = {"task": "extract", "origin": "pm", "state": "queued", "about": {"kind": "project", "id": side}}
        tx.create("request", {**work, "project": side, "created_at": NOW.isoformat()}, _W)

    assert client.post("/api/setup/business", json={"name": "Print shop"}).status_code == 200
    assert "setup" in press("Work waits for the first go", lambda: write(hold_for_the_go))
    assert "setup" in press("That work is set aside", lambda: write(let_it_go))
    assert "business" in press("Work about a side's own project", lambda: write(about_a_side))


def test_what_an_add_ons_own_code_answers_is_told_with_every_change(tmp_path):
    """An action offered while another record allows it, and a computed column: code that may read any record."""
    with opened(tmp_path) as ws:
        assert {"plugin-actions", "panel-rows"} <= ws.store.plugins.asked_of_code()
        events = Events()
        position = ws.store.read().ledger_position()
        note(ws, "Only note")
        events.wrote()
        news, _ = change_news(events, ws.store, 0, events.version, position)
        assert news["kinds"] and {"plugin-actions", "panel-rows"} <= set(news["families"])
