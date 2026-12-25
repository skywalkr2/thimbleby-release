"""Plugin API 0.3.108: the typed reads of the briefing's coverage and the sources' reading (declared in
`requires.reads`, built from the core's own functions, at the context's clock) and the review outcomes on
`changeset.applied` and `changeset.reviewed`. The plugin is a fixture written here; names and ids come from the
workspace's fixtures."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
import yaml

from engine.config import load_config
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace

NOW = datetime(2026, 10, 20, 9, 0, tzinfo=UTC)
CHECKED = NOW - timedelta(minutes=18)
_RULE = WriteContext(actor="engine", trust="untrusted", op="calendar.keep")
_TEST = WriteContext(actor="pm", trust="trusted", op="test.reads")

CODE = """
import json
from pathlib import Path
from typing import ClassVar, Literal
from engine.plugin_api import OpModel, PluginMisuse, Record, Settings, TodayLine

SEEN = Path(__file__).parent / "seen.jsonl"

class Config(Settings):
    pass

class Goal(Record):
    record_kind: ClassVar[str] = "p19/goal"
    prefix: ClassVar[str] = "GOL"
    title: str

class AddGoal(OpModel):
    op: Literal["p19/add-goal"] = "p19/add-goal"
    writes: ClassVar[dict] = {"p19/goal": ("*",)}
    title: str

def add_goal(op, writer, cfg):
    writer.create("p19/goal", {"title": op.title})

def note(kind, payload):
    with SEEN.open("a") as out:
        out.write(json.dumps({"kind": kind, **payload}) + chr(10))

def lines(view, settings):
    try:
        c = view.coverage()
        r = view.reading()
        one = view.reading(source=r.sources[0].source) if r.sources else None
        note("reads", {
            "coverage": {
                "state": c.state, "gaps": list(c.gaps), "checked_by": c.checked_by, "unprocessed": c.unprocessed,
                "sources": {s.source: [s.label, s.status, s.why, s.last_checked_at] for s in c.sources},
                "frozen": type(c).__dataclass_params__.frozen,
            },
            "reading": {
                "phase": r.phase, "held": [[h.source, h.why, h.until] for h in r.held],
                "last_read_at": r.last_read_at,
                "sources": {s.source: [s.label, s.phase, s.why, s.read_state, s.check] for s in r.sources},
                "one": one.source if one else None,
                "missing": view.reading(source="nope"),
            },
        })
    except PluginMisuse as err:
        note("refused", {"code": err.code})
    return [TodayLine("p19", "Look at the goals")]

def applied(payload, context):
    note("applied", payload)

def reviewed(payload, context):
    note("reviewed", payload)

def register(registrar):
    registrar.record_type(Goal)
    registrar.op(AddGoal, "data", add_goal)
    registrar.today("p19/goals", lines=lines)
    registrar.subscribe("changeset.applied", applied)
    registrar.subscribe("changeset.reviewed", reviewed)
"""


def _manifest(reads):
    return {
        "name": "p19",
        "version": "0.1.0",
        "plugin_api": ">=0.3,<0.4",
        "description": "Reads and outcomes fixture",
        "entry": "fixture:register",
        "config_schema": "fixture:Config",
        "subscribes": ["changeset.applied", "changeset.reviewed"],
        "requires": {"reads": reads},
        "provides": {"record_types": ["p19/goal"], "ops": ["p19/add-goal"], "today": ["p19/goals"]},
    }


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> str:
        return self.now.isoformat(timespec="seconds")


def _source(source_id: str, label: str, connector: str = "mail") -> dict:
    return {
        "id": source_id,
        "connector": connector,
        "label": label,
        "enabled": True,
        "first_run": "all",
        "settings": {"items": []},
    }


def build(tmp_path, reads):
    ws = init_workspace(tmp_path / "ws", template=None, git=False)
    plugin = ws.root / "plugins" / "p19"
    plugin.mkdir(parents=True)
    (plugin / "fixture.py").write_text(CODE, encoding="utf-8")
    (plugin / "plugin.yaml").write_text(yaml.safe_dump(_manifest(reads)), encoding="utf-8")
    settings = yaml.safe_load((ws.config_dir / "workspace.yaml").read_text(encoding="utf-8"))
    shipped = load_config(ws.config_dir, env={}).workspace.plugins.enabled
    settings.setdefault("plugins", {})["enabled"] = [*shipped, "p19"]
    settings.setdefault("user", {})["timezone"] = "UTC"
    (ws.config_dir / "workspace.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    sources = [_source("mail", "Work mail"), _source("cal", "Work calendar", "calendar")]
    (ws.config_dir / "watch.yaml").write_text(
        yaml.safe_dump({"version": 1, "sources": sources, "sorting": "rules"}), encoding="utf-8"
    )
    cfg = load_config(ws.config_dir, env={})
    clock = Clock()
    return ws, cfg, Store(ws.db_path, cfg=cfg, clock=clock), clock, plugin / "seen.jsonl"


def make(store, kind, ctx=_TEST, **data) -> str:
    with store.transaction() as tx:
        return tx.create(kind, data, ctx).id


def two_sources(store):
    """Work mail is held (older mail waits on a spending limit); the work calendar was read and has an entry today."""
    make(store, "watch_run", _RULE, source="mail", started_at=CHECKED.isoformat(), outcome="ok")
    make(store, "watch_run", _RULE, source="cal", started_at=CHECKED.isoformat(), outcome="ok")
    day = NOW.date().isoformat()
    make(
        store,
        "event",
        _RULE,
        title="Standing check-in",
        start=f"{day}T16:00:00+00:00",
        end=f"{day}T16:30:00+00:00",
        source="cal",
        key="k1",
    )
    for _ in range(2):
        make(
            store,
            "request",
            _RULE,
            task="notes",
            origin="input",
            state="queued",
            created_at=NOW.isoformat(),
            intake="mail",
            scope="reach",
            cause={"kind": "budget", "period": "day", "until": (NOW + timedelta(hours=5)).isoformat()},
        )


def records(seen, kind):
    return [r for r in (json.loads(x) for x in seen.read_text(encoding="utf-8").splitlines()) if r["kind"] == kind]


def look(store):
    assert store.plugins.active("p19"), store.plugins.status["p19"].reason
    return store.plugins.today()


def test_declared_reads_return_typed_coverage_and_reading_for_two_sources(tmp_path):
    ws, cfg, store, _, seen = build(tmp_path, ["coverage", "reading"])
    try:
        two_sources(store)
        look(store)
        found = records(seen, "reads")[-1]
    finally:
        store.close()
    c, r = found["coverage"], found["reading"]
    assert c["frozen"] is True
    assert c["state"] == "ready" and c["gaps"] == []
    assert c["sources"]["mail"][:3] == ["Work mail", "current", None]
    assert c["sources"]["cal"][:2] == ["Work calendar", "current"]
    assert datetime.fromisoformat(c["checked_by"]) == CHECKED
    assert r["phase"] == "held" and [h[0] for h in r["held"]] == ["mail"] and r["held"][0][1] == "limit"
    assert r["sources"]["mail"][1] == "held" and r["sources"]["mail"][0] == "Work mail"
    assert r["sources"]["cal"][1] != "held" and r["sources"]["cal"][3] == "ok"
    assert r["one"] == "mail" and r["missing"] is None
    assert datetime.fromisoformat(r["last_read_at"]) == CHECKED


def test_the_context_clock_decides_the_day_coverage_is_worked_out_for(tmp_path):
    ws, cfg, store, clock, seen = build(tmp_path, ["coverage", "reading"])
    try:
        two_sources(store)
        look(store)
        clock.now = NOW + timedelta(days=2)
        look(store)
        first, later = records(seen, "reads")
    finally:
        store.close()
    assert first["coverage"]["sources"]["cal"][1] == "current"
    assert later["coverage"]["sources"].get("cal", [None, None])[1] != "current"
    assert later["coverage"]["sources"] != first["coverage"]["sources"]


@pytest.mark.parametrize("reads", [[], ["reading"], ["coverage"]])
def test_an_undeclared_read_is_refused(tmp_path, reads):
    ws, cfg, store, _, seen = build(tmp_path, reads)
    try:
        two_sources(store)
        look(store)
        refused = records(seen, "refused")
    finally:
        store.close()
    assert refused == [{"kind": "refused", "code": "undeclared_read"}]


def test_a_manifest_can_declare_only_the_reads_that_exist(tmp_path):
    from engine.plugin_manifest import Manifest

    with pytest.raises(ValueError):
        Manifest.model_validate({**_manifest(["everything"])})
    assert Manifest.model_validate(_manifest(["coverage", "reading"])).requires.reads == ["coverage", "reading"]


def test_pack_check_compares_the_declared_reads(tmp_path):
    from engine.pack_check import _declared

    assert _declared({"reads": ["reading", "coverage"]}) == _declared({"reads": ["coverage", "reading"]})
    assert _declared({"reads": ["coverage"]}) != _declared({"reads": []})


def test_changeset_applied_tells_its_outcome_and_who_reviewed(tmp_path):
    from engine.applier import apply_as_person

    ws, cfg, store, _, seen = build(tmp_path, [])
    try:
        apply_as_person(store, cfg, [{"op": "p19/add-goal", "title": "One"}], "Add a goal")
        found = records(seen, "applied")
    finally:
        store.close()
    assert found[0]["outcome"] == "applied" and found[0]["reviewed_by"] == "person"


def test_applied_outcome_covers_every_mix_of_op_statuses():
    from engine.review_batches import applied_outcome

    def of(*statuses):
        return applied_outcome({"ops": [{"status": s} for s in statuses]})

    assert applied_outcome(None) is None
    assert of() == "applied" and of("applied", "applied") == "applied"
    assert of("held", "held") == "held" and of("refused") == "refused"
    assert of("applied", "held") == "mixed" and of("refused", "held") == "mixed" and of("applied", "refused") == "mixed"


def test_reviewed_tells_who_reviewed_and_the_new_outcomes(tmp_path):
    from engine import review_batches
    from engine.dispatcher import looks_good, send_back

    ws, cfg, store, _, seen = build(tmp_path, [])
    try:

        def changeset(ops, status="applied", reviewed=False):
            request = make(
                store, "request", _TEST, task="notes", origin="pm", state="review", created_at=NOW.isoformat()
            )
            made = make(
                store,
                "changeset",
                _TEST,
                request=request,
                summary="s",
                ops=ops,
                status=status,
                trust="trusted",
                reviewed=reviewed,
                created_at=NOW.isoformat(),
            )
            with store.transaction() as tx:
                tx.update("request", request, {"changeset": made}, _TEST, read_version=1)
            return made

        def op(status):
            return {"index": 0, "op": {"op": "note"}, "status": status, "group": "g0"}

        accepted = changeset([op("applied")])
        looks_good(store, accepted)
        not_done = changeset([op("refused")])
        looks_good(store, not_done)
        dismissed = changeset([op("refused")])
        review_batches.dismiss(store, [dismissed])
        seen_by = changeset([{**op("applied"), "op": {"op": "action.add"}}])
        review_batches.shown(store)
        sent = changeset([op("applied")])
        send_back(store, sent, "Not like that.")
        got = {r["id"]: r for r in records(seen, "reviewed")}
    finally:
        store.close()
    assert (got[accepted]["outcome"], got[accepted]["reviewed_by"]) == ("accepted", "person")
    assert got[not_done]["outcome"] == "not_done" and got[not_done]["reviewed_by"] == "person"
    assert got[dismissed]["outcome"] == "dismissed" and got[dismissed]["reviewed_by"] == "person"
    # Opening a list that shows what was done is the app's mark, not the person's.
    assert (got[seen_by]["outcome"], got[seen_by]["reviewed_by"]) == ("accepted", "app")
    assert got[sent]["outcome"] == "sent_back" and "reviewed_by" in got[sent]
