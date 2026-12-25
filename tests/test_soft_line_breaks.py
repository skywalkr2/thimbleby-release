"""A soft line break in any stored text (U+2028, U+2029, U+0085, as some apps paste them) never breaks the ledger's
JSON lines (S-1504): an export imports back whole, the synced folder loads it, and a history line that can't be read is
a plain refusal that names it, never a crash; the app's start opens on this computer's copy instead (S-1664)."""

import pytest

from engine.storage import Store
from engine.storage.export import LEDGER_FILE, export_data, import_data
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_handover import change, projects, set_folder, write

SOFT = "Pasted\u2028from an app\u2029with every\u0085soft break"


def _note_with_soft_breaks(ws, cfg) -> str:
    from engine.applier import apply_as_person

    store = Store(ws.db_path, cfg=cfg)
    try:
        apply_as_person(store, cfg, [{"op": "project.add", "name": "Soft breaks", "summary": SOFT}], "Test change")
        return next(p.id for p in store.read().list("project") if p.data["name"] == "Soft breaks")
    finally:
        store.close()


def test_an_export_holding_soft_line_breaks_imports_back_whole(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    project = _note_with_soft_breaks(ws, cfg)
    store = Store(ws.db_path, cfg=cfg)
    try:
        export_data(store, tmp_path / "out")
        rows = store.read().ledger()
    finally:
        store.close()
    assert "\u2028" in (tmp_path / "out" / LEDGER_FILE).read_text(encoding="utf-8")
    again = Store(tmp_path / "again.db", cfg=cfg)
    try:
        import_data(again, tmp_path / "out")
        assert again.read().get("project", project).data["summary"] == SOFT
        assert again.read().ledger() == rows
    finally:
        again.close()


def test_the_synced_folder_loads_a_history_holding_soft_line_breaks(tmp_path):
    from engine.handover import _folder_ledger, _local_ledger, compare, open_workspace, release

    folder = tmp_path / "synced"
    folder.mkdir()
    a = init_workspace(tmp_path / "a", template=DEMO_B, git=False)
    b = init_workspace(tmp_path / "b", git=False, personal=False)
    cfg_a, cfg_b = set_folder(a, folder), set_folder(b, folder)
    open_workspace(a, cfg_a)
    project = _note_with_soft_breaks(a, cfg_a)
    write(a, cfg_a)
    assert compare(_local_ledger(a), _folder_ledger(folder, cfg_a)) == "same"
    release(a, cfg_a)
    assert open_workspace(b, cfg_b).action == "loaded"
    store = Store(b.db_path, cfg=cfg_b)
    try:
        assert store.read().get("project", project).data["summary"] == SOFT
    finally:
        store.close()


def _files(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def test_a_start_whose_folder_history_line_cant_be_read_opens_held_on_this_computers_copy(tmp_path, monkeypatch):
    from engine import handover

    folder = tmp_path / "synced"
    folder.mkdir()
    a = init_workspace(tmp_path / "a", template=DEMO_B, git=False)
    b = init_workspace(tmp_path / "b", git=False, personal=False)
    cfg_a, cfg_b = set_folder(a, folder), set_folder(b, folder)
    handover.open_workspace(a, cfg_a)
    change(a, cfg_a, "Harbor Survey")
    write(a, cfg_a)
    handover.release(a, cfg_a)
    # A history whose bytes the folder's checks accept but one of whose lines isn't a whole entry (a writer's fault).
    real = handover._verified

    def broken(where, prefix):
        files = real(where, prefix)
        if "ledger.jsonl" in files:
            damaged = tmp_path / "damaged.jsonl"
            damaged.write_bytes(b'{"kind": "project", "record_id": \n')
            files = {**files, "ledger.jsonl": damaged}
        return files

    with monkeypatch.context() as m:
        m.setattr(handover, "_verified", broken)
        m.setattr(handover.sync_lock, "sealer_for", lambda folder, cfg: None)
        with pytest.raises(handover.Unreadable, match="history can't be read"):
            handover.open_workspace(b, cfg_b)  # the command line's own refusal is unchanged
        before, lease = _files(folder), handover.read_lease(folder)
        opened = handover.open_or_hold(b, cfg_b)
        assert opened.action == "held" and opened.held == "unreadable"
        assert "history can't be read" in opened.problem and opened.problem in opened.message
        assert _files(folder) == before and handover.read_lease(folder) == lease  # no lease, nothing written
        assert "Harbor Survey" not in projects(b, cfg_b)  # nothing loaded
        assert handover.situation(b, cfg_b) is None
    # The next start reads the folder again and carries on once it reads cleanly.
    assert handover.open_or_hold(b, cfg_b).action == "loaded"
    assert "Harbor Survey" in projects(b, cfg_b)
