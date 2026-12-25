"""Plugin API 0.3.111: `text.copy` copies a long text, or passages of it, between records with each passage keeping its
author, and the assistant's never-across-sides rule holds for an add-on's own ops as it does for the core's."""

import pytest
import yaml

from engine.applier import Context, Inputs, apply_changeset, undo
from engine.config import load_config
from engine.names import People
from engine.ops import CHANGESET
from engine.plugin_api import ReadView
from engine.storage import Store, WriteContext
from engine.texts import current, read_text, unit_authors, units_of
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_many_sides import add_side
from tests.test_sides import PERSONAL_ID, make_project

FIXTURE = """
from typing import Annotated, ClassVar, Literal
from engine.plugin_api import LongText, OpModel, Record, RefTo, Settings

class Config(Settings):
    pass

class Chapter(Record):
    record_kind: ClassVar[str] = "p91/chapter"
    prefix: ClassVar[str] = "CHA"
    title: str
    body: Annotated[str | None, LongText("plain")] = None

class Note(Record):
    record_kind: ClassVar[str] = "p91/note"
    prefix: ClassVar[str] = "NOT"
    title: str
    text: Annotated[str | None, LongText("plain")] = None

class Pin(Record):
    record_kind: ClassVar[str] = "p91/pin"
    prefix: ClassVar[str] = "PIN"
    title: str
    project: Annotated[str | None, RefTo("project")] = None

class CopyOver(OpModel):
    op: Literal["p91/copy-over"] = "p91/copy-over"
    writes: ClassVar[dict] = {"p91/chapter": ("body",)}
    source: str
    target: str
    source_version: int
    passages: list[str] = []

class CopyToNote(OpModel):
    op: Literal["p91/copy-to-note"] = "p91/copy-to-note"
    writes: ClassVar[dict] = {"p91/chapter": ("body",)}
    source: str
    target: str
    source_version: int

class PinTo(OpModel):
    op: Literal["p91/pin-to"] = "p91/pin-to"
    writes: ClassVar[dict] = {"p91/pin": ("*",)}
    title: str
    project: Annotated[str, RefTo("project")]

class PinNamed(OpModel):
    op: Literal["p91/pin-named"] = "p91/pin-named"
    writes: ClassVar[dict] = {"p91/pin": ("*",)}
    title: str
    where: str

def copy_over(op, writer, cfg):
    writer.copy_text(
        ("p91/chapter", op.source, "body"), ("p91/chapter", op.target, "body"),
        source_version=op.source_version, passages=op.passages,
    )

def copy_to_note(op, writer, cfg):
    writer.copy_text(
        ("p91/chapter", op.source, "body"), ("p91/note", op.target, "text"), source_version=op.source_version
    )

def pin_to(op, writer, cfg):
    writer.create("p91/pin", {"title": op.title, "project": op.project})

def pin_named(op, writer, cfg):
    writer.create("p91/pin", {"title": op.title, "project": op.where})

def register(registrar):
    registrar.record_type(Chapter)
    registrar.record_type(Note)
    registrar.record_type(Pin)
    registrar.op(CopyOver, "data", copy_over)
    registrar.op(CopyToNote, "data", copy_to_note)
    registrar.op(PinTo, "data", pin_to)
    registrar.op(PinNamed, "data", pin_named)
"""

THREE = "The ferry left at dawn.\n\nNobody on the pier waved.\n\nThe gulls followed it out.\n"
KINDS = [
    {"kind": "person", "run": None},
    {"kind": "assistant", "run": "RUN-1"},
    {"kind": "assistant_edit", "run": "RUN-2"},
]
_PM = WriteContext(actor="pm", trust="trusted", op="test.setup")


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    plugin = ws.root / "plugins" / "p91"
    plugin.mkdir(parents=True)
    (plugin / "fixture.py").write_text(FIXTURE, encoding="utf-8")
    manifest = {
        "name": "p91",
        "version": "0.1.0",
        "plugin_api": ">=0.3,<0.4",
        "description": "Text copy and sides fixture",
        "entry": "fixture:register",
        "config_schema": "fixture:Config",
        "provides": {
            "record_types": ["p91/chapter", "p91/note", "p91/pin"],
            "ops": ["p91/copy-over", "p91/copy-to-note", "p91/pin-to", "p91/pin-named"],
        },
    }
    (plugin / "plugin.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
    settings = yaml.safe_load((ws.config_dir / "workspace.yaml").read_text(encoding="utf-8"))
    settings["plugins"]["enabled"] = [*settings["plugins"]["enabled"], "p91"]
    (ws.config_dir / "workspace.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    store = Store(ws.db_path, cfg=cfg)
    assert store.plugins.active("p91"), store.plugins.status["p91"].reason
    yield ws, cfg, store
    store.close()


def apply(env, ops, *, person=True, request=None):
    _, cfg, store = env
    cs = CHANGESET.validate_python({"ops": ops}, context={"op_models": store.plugins.ops})
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        tuple(store.plugins.ops),
        Inputs(request or "REQ-1", None, "", "", "trusted"),
        confirmed_by_pm=person,
        actor="pm" if person else "assistant",
    )
    cs_id = apply_changeset(cs, [], ctx, run=None)
    return cs_id, store.read().get("changeset", cs_id).data["ops"]


def statuses(env, ops, **kw):
    return [o["status"] for o in apply(env, ops, **kw)[1]]


def make(env, kind, **data):
    with env[2].transaction() as tx:
        return tx.create(kind, data, _PM).id


def write_text(env, kind, record_id, field, text, authors):
    """Give a record's long text field a version whose passages have the given authors."""
    from engine.texts import new_version

    store = env[2]
    with store.transaction() as tx:
        new_version(
            store, tx, _PM, kind, record_id, field, text, source="edit", by="person", accept=True, authors=authors
        )


def ref(kind, record_id):
    return {"kind": kind, "id": record_id}


def text_of(env, kind, record_id, field):
    return view_text(env, kind, record_id, field)[0]


def view_text(env, kind, record_id, field):
    store = env[2]
    version = current(store.read(), kind, record_id, field)
    text = read_text(store, version.data["sha256"])
    return text, unit_authors(version.data["authorship"], units_of(store, "plain", text))


@pytest.fixture
def chapters(env):
    source = make(env, "p91/chapter", title="Source")
    write_text(env, "p91/chapter", source, "body", THREE, KINDS)
    target = make(env, "p91/chapter", title="Target")
    return env, source, target


def copy_op(source, target, version, passages=(), **more):
    return {
        "op": "text.copy",
        "source": ref("p91/chapter", source),
        "source_field": "body",
        "source_version": version,
        "passages": list(passages),
        "record": ref("p91/chapter", target),
        "field": "body",
        **more,
    }


# ---- text.copy -------------------------------------------------------------------------------------------------------


def test_a_span_copied_keeps_each_passages_author(chapters):
    env, source, target = chapters
    version = env[2].read().get("p91/chapter", source).version
    assert statuses(env, [copy_op(source, target, version, ["p2", "p3"])]) == ["applied"]
    text, authors = view_text(env, "p91/chapter", target, "body")
    assert text == "Nobody on the pier waved.\n\nThe gulls followed it out.\n"
    assert authors == KINDS[1:]


def test_a_whole_copy_after_text_already_there_keeps_the_text_and_its_authors(chapters):
    env, source, target = chapters
    write_text(env, "p91/chapter", target, "body", "Already here.\n", [{"kind": "person", "run": None}])
    version = env[2].read().get("p91/chapter", source).version
    assert statuses(env, [copy_op(source, target, version)]) == ["applied"]
    text, authors = view_text(env, "p91/chapter", target, "body")
    assert text == "Already here.\n\n" + THREE
    assert authors == [{"kind": "person", "run": None}, *KINDS]


def test_a_copy_that_replaces_puts_the_copied_text_in_its_place(chapters):
    env, source, target = chapters
    write_text(env, "p91/chapter", target, "body", "Old words.\n", [{"kind": "person", "run": None}])
    version = env[2].read().get("p91/chapter", source).version
    assert statuses(env, [copy_op(source, target, version, ["p3"], place="replace")]) == ["applied"]
    text, authors = view_text(env, "p91/chapter", target, "body")
    assert text == "The gulls followed it out.\n" and authors == [KINDS[2]]


def test_undo_restores_the_target_exactly(chapters):
    env, source, target = chapters
    store = env[2]
    write_text(env, "p91/chapter", target, "body", "Old words.\n", [{"kind": "person", "run": None}])
    before = (text_of(env, "p91/chapter", target, "body"), store.read().get("p91/chapter", target).data["body"])
    versions_before = len([v for v in store.read().list("text_version") if v.data["owner_id"] == target])
    version = store.read().get("p91/chapter", source).version
    cs_id, _ = apply(env, [copy_op(source, target, version, ["p1", "p2"])])
    assert text_of(env, "p91/chapter", target, "body") != before[0]
    undo(store, cs_id)
    after = store.read().get("p91/chapter", target).data["body"]
    assert (text_of(env, "p91/chapter", target, "body"), after) == before
    versions_after = len([v for v in store.read().list("text_version") if v.data["owner_id"] == target])
    assert versions_after == versions_before


def test_a_copy_from_a_source_that_changed_since_it_was_read_is_refused(chapters):
    env, source, target = chapters
    stale = env[2].read().get("p91/chapter", source).version
    write_text(env, "p91/chapter", source, "body", "Rewritten.\n", [{"kind": "person", "run": None}])
    assert statuses(env, [copy_op(source, target, stale)]) == ["refused"]
    assert env[2].read().get("p91/chapter", target).data.get("body") is None


def test_a_copy_to_a_field_that_is_not_long_text_or_of_a_passage_that_is_not_there_is_refused(chapters):
    env, source, target = chapters
    version = env[2].read().get("p91/chapter", source).version
    assert statuses(env, [copy_op(source, target, version, field="title")]) == ["refused"]
    assert statuses(env, [copy_op(source, target, version, ["p9"])]) == ["refused"]
    assert statuses(env, [copy_op(source, target, version, ["p1", "p1"])]) == ["refused"]
    assert env[2].read().get("p91/chapter", target).data.get("body") is None


def test_only_the_person_copies_text(chapters):
    env, source, target = chapters
    version = env[2].read().get("p91/chapter", source).version
    assert statuses(env, [copy_op(source, target, version)], person=False) == ["refused"]


# ---- the writer's copy, inside the add-on's write scope ------------------------------------------------


def test_an_add_ons_op_copies_text_into_a_field_it_declares_and_authors_are_kept(chapters):
    env, source, target = chapters
    version = env[2].read().get("p91/chapter", source).version
    op = {"op": "p91/copy-over", "source": source, "target": target, "source_version": version, "passages": ["p1"]}
    assert statuses(env, [op]) == ["applied"]
    assert view_text(env, "p91/chapter", target, "body")[1] == [KINDS[0]]


def test_an_add_ons_op_copying_into_a_field_outside_its_scope_is_refused_and_writes_nothing(chapters):
    env, source, _ = chapters
    note = make(env, "p91/note", title="A note")
    version = env[2].read().get("p91/chapter", source).version
    op = {"op": "p91/copy-to-note", "source": source, "target": note, "source_version": version}
    assert statuses(env, [op]) == ["refused"]
    assert env[2].read().get("p91/note", note).data.get("text") is None


def test_the_kit_reads_the_copy_back(chapters):
    env, source, target = chapters
    version = env[2].read().get("p91/chapter", source).version
    apply(env, [copy_op(source, target, version, ["p1"])])
    store = env[2]
    read = store.plugins._with_files(ReadView(store.read(), "p91"))
    assert read.text(store.read().get("p91/chapter", target), "body") == "The ferry left at dawn.\n"


# ---- an add-on's ops and the sides ------------------------------------------------------------------


@pytest.fixture
def sides(env):
    job = add_side(env, "Day Job", "job")
    loose = make_project(env[2], "Loose Project")
    return env, job, loose


def request_on(env, side=None):
    data = {"task": "notes", "note": "a note", "origin": "pm", "state": "queued", "created_at": "2026-10-19T09:00:00Z"}
    if side:
        data["side"] = side
    return make(env, "request", **data)


PIN_TO = "p91/pin-to"
PIN_NAMED = "p91/pin-named"


def pin(op, project):
    return {"op": op, "title": "A pin", **({"project": project} if op == PIN_TO else {"where": project})}


@pytest.mark.parametrize("op", [PIN_TO, PIN_NAMED])
def test_an_add_on_answer_linking_to_a_record_on_another_side_is_refused_naming_both_sides(sides, op):
    env, job, _ = sides
    request = request_on(env, PERSONAL_ID)
    outcome = apply(env, [pin(op, job)], person=False, request=request)[1][0]
    assert outcome["status"] == "refused"
    assert env[2].read().list("p91/pin") == []
    reason = outcome["reason"] or " ".join(p["message"] for p in outcome.get("problems") or [])
    assert "Day Job" in reason and "across sides" in reason


@pytest.mark.parametrize("op", [PIN_TO, PIN_NAMED])
def test_the_same_link_from_the_persons_own_action_applies(sides, op):
    env, job, _ = sides
    request = request_on(env, PERSONAL_ID)
    assert statuses(env, [pin(op, job)], request=request) == ["applied"]
    assert env[2].read().list("p91/pin")[0].data["project"] == job


@pytest.mark.parametrize("op", [PIN_TO, PIN_NAMED])
def test_a_link_to_a_record_on_no_side_applies(sides, op):
    env, _, loose = sides
    request = request_on(env, PERSONAL_ID)
    assert statuses(env, [pin(op, loose)], person=False, request=request) == ["applied"]


@pytest.mark.parametrize("op", [PIN_TO, PIN_NAMED])
def test_a_link_on_the_runs_own_side_applies(sides, op):
    env, _, _ = sides
    request = request_on(env, PERSONAL_ID)
    assert statuses(env, [pin(op, PERSONAL_ID)], person=False, request=request) == ["applied"]


@pytest.mark.parametrize("op", [PIN_TO, PIN_NAMED])
def test_a_run_on_no_side_in_a_workspace_with_two_sides_waits_for_the_pick(sides, op):
    env, job, _ = sides
    request = request_on(env)
    outcome = apply(env, [pin(op, job)], person=False, request=request)[1][0]
    assert outcome["status"] == "held"
    assert env[2].read().list("p91/pin") == []
