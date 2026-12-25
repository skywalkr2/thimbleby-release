"""The files made to be read outside the app hold no password, no code and no account number (design 5.0): the export in
`data/` and every readable file of the synced folder show a marker, and what is there already is never replaced by one.
Every value is made up."""

# ruff: noqa: F811

from __future__ import annotations

import json
import shutil

import pytest

from engine.cli import main
from engine.config import load_config
from engine.storage import Store, WriteContext
from engine.storage.export import export_data, import_data, values_left_out
from tests.roundtrip import _contents
from tests.test_outside import apply, body_of, book, env, page, pick_up, write  # noqa: F401  (env is a fixture)

CODE, PASSWORD = "90417", "Blue-Kettle-93"
MARK = "[left out of this file]"
_PM = WriteContext("pm", "trusted", "note")


def _hold(store) -> None:
    """What a used workspace holds: a fact the person typed, a to-do with the bare value, and a project's summary."""
    with store.transaction() as tx:
        tx.create("fact", {"text": f"The studio's alarm code is {CODE}", "basis": "person"}, _PM)
        made = tx.create("action", {"text": f"Use {CODE} at the side door", "owners": [{"person": "PER-1"}]}, _PM)
        tx.create("fact", {"text": CODE, "basis": "person"}, _PM)  # the value by itself
        tx.update("action", made.id, {"notes": f"Mailbox password: {PASSWORD}"}, _PM, read_version=made.version)


def _bytes(folder, *values) -> list[str]:
    return [
        f"{path.relative_to(folder).as_posix()}: {value}"
        for path in sorted(folder.rglob("*"))
        if path.is_file()
        for value in values
        if value.encode() in path.read_bytes() or value in path.name
    ]


@pytest.fixture
def used(demo, tmp_path):
    cfg = load_config(demo / "config", env={})
    store = Store(tmp_path / "a.db", cfg=cfg)
    import_data(store, demo / "data")
    _hold(store)
    yield store, cfg, tmp_path
    store.close()


def test_a_runs_own_id_loads_back_as_it_was_though_it_passes_an_account_numbers_check_digits(used):
    store, cfg, tmp_path = used
    run = {"task": "extract", "provider": "made-up", "model": "made-up", "tier": "routine", "outcome": "ok"}
    with store.transaction() as tx:
        started = "2026-10-05T09:00:00+00:00"
        made = tx.create("run", {**run, "started_at": started, "call": "db894ede05514e6aa9be5be7878829eb"}, _PM)
    export_data(store, tmp_path / "export")
    fresh = Store(tmp_path / "fresh.db", cfg=cfg)
    import_data(fresh, tmp_path / "export")
    assert fresh.read().get("run", made.id).data == store.read().get("run", made.id).data
    fresh.close()


def test_no_byte_of_the_export_holds_one_and_it_loads_back_as_it_is(used):
    store, cfg, tmp_path = used
    said = f"The studio's alarm code is {CODE} and the lamps come on Friday"
    with store.transaction() as tx:  # the words a change was made from are kept beside it
        told = WriteContext("assistant", "trusted", "note", evidence={"quote": said, "source": "note"})
        tx.create("fact", {"text": "The lamps come on Friday", "basis": "person"}, told)
    export_data(store, tmp_path / "e1")
    assert _bytes(tmp_path / "e1", CODE, PASSWORD) == []
    facts = json.loads((tmp_path / "e1" / "fact.json").read_text(encoding="utf-8"))
    assert any(f["text"] == f"The studio's alarm code is {MARK}" for f in facts)
    assert any(f["text"].endswith(CODE) for f in (r.data for r in store.read().list("fact"))), "the database keeps it"

    fresh = Store(tmp_path / "b.db", cfg=cfg)
    try:
        import_data(fresh, tmp_path / "e1")
        assert values_left_out(fresh) == 4
        export_data(fresh, tmp_path / "e2")
        assert _contents(tmp_path / "e1") == _contents(tmp_path / "e2")
        assert len(fresh.read().ledger()) == len(store.read().ledger())
    finally:
        fresh.close()


def test_a_value_after_a_sharp_s_or_spaced_another_way_is_covered_whole(used):
    store, _, tmp_path = used
    with store.transaction() as tx:
        tx.create("note", {"text": f"Straße, Spaß: use {CODE} now"}, _PM)
        tx.create("note", {"text": f"Weiß, heiß, Spaß, Fuß, groß: use {CODE} now, or 90-417 or 90 417"}, _PM)
        tx.create("note", {"text": "**Password:** Grey-Tent-12, pw: Red-Lamp-77"}, _PM)
    export_data(store, tmp_path / "e1")
    texts = [n["text"] for n in json.loads((tmp_path / "e1" / "note.json").read_text(encoding="utf-8"))]
    assert f"Straße, Spaß: use {MARK} now" in texts
    assert f"Weiß, heiß, Spaß, Fuß, groß: use {MARK} now, or {MARK} or {MARK}" in texts
    assert _bytes(tmp_path / "e1", CODE, "90-417", "90 417", "Grey-Tent-12", "Red-Lamp-77") == []


def test_asking_for_them_writes_them_and_the_next_export_takes_them_out_again(used):
    store, _, tmp_path = used
    export_data(store, tmp_path / "e1", with_secrets=True)
    assert _bytes(tmp_path / "e1", CODE) and _bytes(tmp_path / "e1", PASSWORD)
    export_data(store, tmp_path / "e1")
    assert _bytes(tmp_path / "e1", CODE, PASSWORD) == []


def test_loading_says_how_many_were_left_out(used, demo, tmp_path, capsys):
    store, _, _ = used
    export_data(store, tmp_path / "e1")
    assert main(["init", str(tmp_path / "new")]) == 0
    from engine.workspace import resolve

    ws = resolve(tmp_path / "new")
    ws.db_path.unlink()
    shutil.copytree(demo / "config", ws.config_dir, dirs_exist_ok=True)
    capsys.readouterr()
    assert main(["import", "-w", str(ws.root), str(tmp_path / "e1")]) == 0
    assert "account numbers): 4" in capsys.readouterr().out


def test_no_readable_file_of_the_synced_folder_holds_one_and_a_load_keeps_them(env, tmp_path):
    from engine.sync import load_folder

    ws, cfg, store, folder = env
    _, section = book(env)
    _hold(store)
    apply(env, [{"op": "project.add", "name": f"Studio, alarm code {CODE}", "summary": f"The password is {PASSWORD}"}])
    text = f"The gate password is {PASSWORD}. The ferry left at dawn."
    edit = {"op": "text.edit", "record": {"kind": section.kind, "id": section.id}, "field": "body", "text": text}
    apply(env, [edit])
    write(env)
    assert _bytes(folder, CODE, PASSWORD) == []
    assert MARK in page(folder).read_text(encoding="utf-8")

    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "plugins").symlink_to(ws.root / "plugins")
    other = Store(tmp_path / "other" / "thimbleby.db", cfg=cfg)
    try:
        load_folder(other, folder, cfg)
        for kind in ("fact", "action", "project"):
            assert [r.data for r in other.read().list(kind)] == [r.data for r in store.read().list(kind)]
    finally:
        other.close()


def test_an_edit_in_the_folder_never_writes_the_marker_over_a_value(env):
    _, _, store, folder = env
    _, section = book(env)
    text = f"The gate password is {PASSWORD}. The ferry left at dawn."
    edit = {"op": "text.edit", "record": {"kind": section.kind, "id": section.id}, "field": "body", "text": text}
    apply(env, [edit])
    write(env)
    assert pick_up(env) == [], "the marker alone is no change"
    page(folder).write_text(
        page(folder).read_text(encoding="utf-8").replace("at dawn", "before dawn"), encoding="utf-8"
    )
    pick_up(env)
    assert body_of(store, section).strip() == text.replace("at dawn", "before dawn")
