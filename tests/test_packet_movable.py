"""The packet build can move into a helper process that only reads (S-1177, batch 2; design 6.7, plan option (b)).

Before any process code exists, two things are proven in this one process, for every task kind the registry holds:

* the packet builds on a store whose connections refuse every write (`PRAGMA query_only=ON`), and is equal to the
  packet built on an ordinary store, so a builder that writes fails here and not inside a helper;
* the packet, and the versions of the records it shows, survive a pickle round trip unchanged, so they can be handed
  back to the server across a process boundary.

Requests come from the fixtures (`tests/workspaces`) and from the replay cases' own starting records; names and ids are
read from the made records.
"""

from __future__ import annotations

import pickle
import sqlite3
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
import yaml

from engine import area_offers, facts_tidy, follow_on, guess_fit, learn, packet, person_look, week_goals, week_plan
from engine.ai.adapters.stub import set_responder
from engine.applier import apply_as_person
from engine.config import load_config
from engine.dispatcher import send_back
from engine.replays import evaluate_replays, load_replays
from engine.storage import Store, WriteContext
from engine.storage.db import connect
from engine.workspace import init_workspace
from tests.aged_workspace import everyday_requests
from tests.conftest import DEMO_A, DEMO_B, fixture_records, without_first_go
from tests.test_area_offers import book_orders
from tests.test_delivery_arrival import undated
from tests.test_guess_fit import waiting_entry
from tests.test_learn_correction import interior
from tests.test_many_sides import add_side
from tests.test_plugin_tasks import FIXTURE as PLUGIN_FIXTURE

NOW = datetime(2026, 10, 14, 14, 0, tzinfo=UTC)
TODAY = date(2026, 10, 14)
_TEST = WriteContext("engine", "trusted", "test")

#: Task kinds whose work never goes through `packet.build`: each has its own call path, so they are not built here.
OWN_PATH = {
    "transcribe": "a voice note: `transcribe.process` builds its own call",
    "read-image": "a picture: `read_image.process` builds its own call",
    "sort-mail": "a batch of mail: `mail_sorting.build_task` builds each batch's call",
    "side-draft": "needs the four sides: `tests/test_packet_movable_sides.py`",
    "offer-draft": "needs the four sides: `tests/test_packet_movable_sides.py`",
}


def make(store, kind, **data) -> str:
    with store.transaction() as tx:
        return tx.create(kind, data, _TEST).id


def queued(store, task, **fields) -> str:
    return make(
        store,
        "request",
        task=task,
        origin="schedule",
        state="queued",
        waiting="With the assistant, starting now",
        created_at=NOW.isoformat(),
        **fields,
    )


def _env(tmp_path: Path, template: Path):
    ws = init_workspace(tmp_path / "ws", template=template, git=False)
    without_first_go(ws.config_dir)
    checks = ws.root / "config" / "checks.yaml"
    checks.write_text(
        checks.read_text(encoding="utf-8").replace("near-duplicate-action: return", "near-duplicate-action: warn"),
        encoding="utf-8",
    )
    cfg = ws.config(env={})
    return ws, cfg, Store(ws.db_path, cfg=cfg)


@pytest.fixture
def env(tmp_path):
    ws, cfg, store = _env(tmp_path, DEMO_B)
    yield ws, cfg, store
    store.close()
    set_responder(None)
    person_look.use_lines(None)


# ---- the requests, one for each kind -------------------------------------------------------------


def _entry_moved(env) -> str:
    ws, cfg, store = env
    project = fixture_records(DEMO_B, "project")[0]["id"]
    entry = make(store, "event", title="Printer sync", start="2026-10-22", project=project, trust="trusted")
    op = {
        "op": "record.edit",
        "record": {"kind": "event", "id": entry},
        "fields": {"start": "2026-10-24"},
        "read_version": store.read().get("event", entry).version,
    }
    apply_as_person(store, cfg, [op], "Changed on screen")
    return next(r.id for r in store.read().list("request") if r.data["task"] == follow_on.TASK)


def _learning(env) -> str:
    ws, cfg, store = env
    cs_id, _, _ = interior(env)
    send_back(store, cs_id, "Interior files go to the editor first.", now=NOW)
    return next(r.id for r in store.read().list("request") if r.data["task"] == learn.TASK)


def _a_week_plan(store, cfg) -> str:
    from engine.names import People

    return make(store, "week_plan", person=People(store, cfg).pm, week="2026-10-12")


def _requests(env) -> dict[str, str]:
    """One request of each kind the packet builder serves, by kind, each on the records its builder needs."""
    ws, cfg, store = env
    project = store.read().list("project")[0].id
    me = cfg.workspace.user.person
    make(store, "event", title="Printer sync", start="2026-10-15T10:00:00+00:00", project=project, trust="trusted")
    made = everyday_requests(ws, store, cfg, NOW)
    book_orders(store, cfg)
    made["area-read"] = area_offers.queue(store, cfg, NOW)
    made["monday-goals"] = week_goals.make_request(store, cfg, NOW, "pm")
    job = add_side(env, "Weekday job", kind="job")
    make(store, "person", full_name="Lena Fictional", stance="report_to", sides=[job])
    made["monday-message"] = week_plan.ask_for_message(store, cfg, NOW)
    # The look reads a tally of mail headers; the evaluation harness's stand-in lines serve in its place here.
    person_look.use_lines(
        ["lena@example.com | Lena Fictional | 5 from them, 1 to them | 2026-09-01 to 2026-10-10 | sides: none"]
    )
    made["knowledge-person"] = person_look._create(store, cfg, NOW)
    made["follow-on"] = _entry_moved(env)
    other = next(p.id for p in store.read().list("person") if p.id != me and p.data.get("full_name"))
    waiting_entry(store, cfg, store.read().get("project", project), person=other)
    make(store, "action", text="Send the proof to the printer", owners=[{"person": me}], project=project)
    made["guess-fit"] = guess_fit.queue_open(store, cfg, NOW.isoformat())
    for text in ("Maud Orrin teaches cello at the music school.", "Maud Orrin teaches the cello at the music school."):
        make(store, "fact", text=text, project=project, trust="untrusted", basis="said")
    (made["tidy-facts"],) = facts_tidy.queue(store, cfg, NOW)
    made["learn-correction"] = _learning(env)
    undated_entry = undated(ws, cfg, store)
    made["read-arrival"] = queued(
        store, "read-arrival", about={"kind": "event", "id": undated_entry.id}, note="Your parcel is on its way."
    )
    made["example/capture"] = queued(store, "example/capture", note="Capture this idea.")
    return made


# ---- the store that refuses writes ---------------------------------------------------------------


def test_a_query_only_connection_refuses_every_write(tmp_path):
    path = tmp_path / "w.db"
    connect(path).close()
    conn = connect(path, query_only=True)
    try:
        assert conn.execute("SELECT COUNT(*) FROM records").fetchone()[0] == 0
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("DELETE FROM records")
    finally:
        conn.close()


@contextmanager
def query_only_store(store: Store, cfg):
    """A second store on the same database whose every connection refuses writes (what a build-only helper holds)."""
    only = Store(store.path, cfg=cfg, query_only=True)
    try:
        yield only
    finally:
        only.close()


def built_both_ways(ws, cfg, store, request_id: str):
    """The packet and its reads on the ordinary store, then on a store that refuses writes."""
    known = store.version_snapshot()
    try:
        normal = packet.build(ws, store, cfg, request_id, TODAY)
        normal_reads = packet.reads_of(store, normal, known)
    finally:
        known.close()
    with query_only_store(store, cfg) as only:
        known = only.version_snapshot()
        try:
            held = packet.build(ws, only, cfg, request_id, TODAY)
            held_reads = packet.reads_of(only, held, known)
        finally:
            known.close()
    return normal, normal_reads, held, held_reads


def _kinds(env) -> list[str]:
    return sorted(env[2].plugins.tasks)


def test_every_task_kind_has_a_request_here_or_a_reason_it_builds_elsewhere(env):
    made = _requests(env)
    assert set(made) | set(OWN_PATH) == set(_kinds(env)), "a task kind was added: give it a request in `_requests`"
    assert not set(made) & set(OWN_PATH)


def test_every_packet_builds_the_same_on_a_store_that_refuses_writes(env):
    made = _requests(env)
    for kind, request_id in sorted(made.items()):
        normal, normal_reads, held, held_reads = built_both_ways(*env, request_id)
        assert held == normal, kind
        assert held_reads == normal_reads, kind


def test_every_packet_and_its_reads_survive_a_pickle_round_trip(env):
    made = _requests(env)
    for kind, request_id in sorted(made.items()):
        normal, reads, _, _ = built_both_ways(*env, request_id)
        assert pickle.loads(pickle.dumps(normal)) == normal, kind
        assert pickle.loads(pickle.dumps(reads)) == reads, kind


# ---- a pack's own packet function, and the replays -----------------------------------------------


@pytest.fixture
def pack_env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    plugin = ws.root / "plugins" / "p05"
    (plugin / "prompts").mkdir(parents=True)
    (plugin / "guidance").mkdir()
    (plugin / "prompts" / "review.md").write_text(
        "You review one chapter for {{assistant_name}}'s writer.", encoding="utf-8"
    )
    (plugin / "guidance" / "review.md").write_text("Point to the exact passage for every finding.", encoding="utf-8")
    manifest = {
        "name": "p05",
        "version": "0.1.0",
        "plugin_api": ">=0.3,<0.4",
        "description": "Plugin task kinds fixture",
        "entry": "fixture:register",
        "config_schema": "fixture:Config",
        "provides": {
            "record_types": ["p05/chapter", "p05/finding"],
            "ops": ["p05/add-chapter", "p05/add-finding"],
            "ai_task_kinds": ["p05/review", "p05/revise"],
        },
    }
    (plugin / "plugin.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
    (plugin / "fixture.py").write_text(PLUGIN_FIXTURE, encoding="utf-8")
    settings = yaml.safe_load((ws.config_dir / "workspace.yaml").read_text(encoding="utf-8"))
    settings["plugins"]["enabled"] = [*settings["plugins"]["enabled"], "p05"]
    (ws.config_dir / "workspace.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()


def test_a_packs_own_packet_function_builds_on_a_store_that_refuses_writes_and_pickles(pack_env):
    ws, cfg, store = pack_env
    chapter = make(store, "p05/chapter", title="One", text="The ferry left at dawn.")
    review = queued(store, "p05/review", about={"kind": "p05/chapter", "id": chapter})
    revise = queued(store, "p05/revise", about={"kind": "p05/chapter", "id": chapter}, note="Shorter.")
    for request_id in (review, revise):
        normal, reads, held, held_reads = built_both_ways(*pack_env, request_id)
        assert held == normal and held_reads == reads
        assert pickle.loads(pickle.dumps(normal)) == normal


@pytest.mark.parametrize("template", [DEMO_A, DEMO_B], ids=lambda p: p.name)
def test_every_packet_a_replay_builds_is_the_same_on_a_store_that_refuses_writes_and_pickles(monkeypatch, template):
    """Each replay runs through the screen's entry point as it always does; every packet the dispatcher builds for it
    is built again beside it on a query-only store and must be equal, and must pickle."""
    import engine.packet_helpers as dispatcher  # the dispatcher builds through `build_packet`, which calls its `build`

    original = dispatcher.build
    seen: list[str] = []

    def both(ws, store, cfg, request_id, today):
        built = original(ws, store, cfg, request_id, today)
        with query_only_store(store, cfg) as only:
            again = original(ws, only, cfg, request_id, today)
        assert again == built, request_id
        assert pickle.loads(pickle.dumps(built)) == built, request_id
        seen.append(store.read().get("request", request_id).data["task"])
        return built

    monkeypatch.setattr(dispatcher, "build", both)
    report = evaluate_replays(template, stub=True, runs=1, env={})
    assert report.pass_rate() == 1.0
    assert len(load_replays(template)) >= 5 and seen, "the replays built packets"
