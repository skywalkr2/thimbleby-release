"""The work of every published version opens in this one with everything in it, and a version before this one refuses
this one's work instead of half reading it (S-2966). `tests/fixtures/published/` holds, for each published version, a
made-up workspace its own program made and the fields its records have; a release adds its two files."""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import zipfile
from pathlib import Path

import pytest

from engine.records import REGISTRY
from engine.storage import Store, StoreError, migrations
from engine.storage.db import TABLES
from engine.workspace import resolve
from tests.test_api import TOKEN

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy" / "desktop" / "build_support"))

PUBLISHED = Path(__file__).parent / "fixtures" / "published"
VERSIONS = sorted(PUBLISHED.glob("*.zip"), key=lambda p: tuple(int(n) for n in p.stem.split(".")))
each = pytest.mark.parametrize("version", VERSIONS, ids=lambda p: p.stem)


@pytest.fixture
def work(version, tmp_path) -> Path:
    with zipfile.ZipFile(version) as kept:
        kept.extractall(tmp_path / "work")
    return tmp_path / "work"


def rows(db: Path) -> dict[tuple[str, str], dict]:
    conn = sqlite3.connect(db)
    try:
        return {(k, i): json.loads(d) for k, i, d in conn.execute("SELECT kind, id, data FROM records")}
    finally:
        conn.close()


@each
def test_the_work_settings_sign_ins_and_add_ons_of_a_published_version_are_all_there(work):
    ws = resolve(work)
    before = rows(ws.db_path)
    files = {p: p.read_bytes() for p in work.rglob("*") if p.is_file() and p != ws.db_path}
    store = Store(ws.db_path, cfg=ws.config())
    try:
        assert rows(ws.db_path) == before
        assert [a for a in store.read().list("action") if a.data["text"] == "Order the lamp for the hall"]
        assert [t.data["label"] for t in store.read().list("shelf/thing")] == ["Lamp"]
        assert store.plugins.status["shelf"].state == "enabled"
        assert ws.config().ui.list_rows == 40
        have = {r["name"] for r in store.read().sql("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert set(TABLES) <= have, "a table this version added is made in a workspace that has none"
    finally:
        store.close()
    assert {p: p.read_bytes() for p in files} == files
    assert (work / ".thimbleby" / "keys" / "mailbox" / "made-up.key").read_text(encoding="utf-8") == "made-up-sign-in"


#: Not a read of the work: a stream that never ends, and what goes out to the network.
NOT_ASKED = {"/api/events", "/api/update/look", "/api/ai/local"}


@each
def test_every_screen_reads_a_published_versions_work_after_a_hand_in_and_the_daily_look(work):
    from fastapi.testclient import TestClient
    from update_check import what_is_gone, whole_work

    from api.app import create_app
    from engine.intake import hand_in

    ws, held = resolve(work), whole_work(work)
    app = create_app(ws, ws.config(env={}), TOKEN, start_worker=False)
    with TestClient(app) as client:
        store = app.state.store
        hand_in(ws, store, note="The lamp for the hall has come.", cfg=ws.config(env={}))
        app.state.worker.settle_learned_if_due()
        broken = {}
        for path, ways in app.openapi()["paths"].items():
            asks = (ways.get("get") or {}).get("parameters", [])
            if "get" in ways and "{" not in path and path not in NOT_ASKED and not any(a.get("required") for a in asks):
                got = client.get(path, headers={"authorization": f"Bearer {TOKEN}"})
                if got.status_code not in (200, 204, 404):
                    broken[path] = (got.status_code, got.text[:200])
        assert what_is_gone(held, whole_work(work)) == [], "what a start settles by itself takes nothing away"
    assert broken == {}


def test_work_saved_by_a_newer_version_is_refused_in_plain_words_and_left_as_it_is(tmp_path):
    version = VERSIONS[-1]
    with zipfile.ZipFile(version) as kept:
        kept.extractall(tmp_path / "work")
    ws = resolve(tmp_path / "work")
    Store(ws.db_path, cfg=ws.config()).close()
    conn = sqlite3.connect(ws.db_path)
    conn.execute("UPDATE record_schema SET schema=schema+1 WHERE kind=?", (migrations.WORK,))
    conn.commit()
    conn.close()
    before = rows(ws.db_path)
    with pytest.raises(StoreError, match="newer version of the app"):
        Store(ws.db_path, cfg=ws.config())
    assert rows(ws.db_path) == before


def test_the_works_format_is_raised_when_its_records_can_hold_what_the_last_published_version_cannot_read():
    """Without that the older version opens the work and then fails on one record here and there."""
    last = json.loads((PUBLISHED / f"{VERSIONS[-1].stem}-fields.json").read_text(encoding="utf-8"))
    new = {
        f"{kind}.{name}"
        for kind, model in REGISTRY.items()
        if "/" not in kind
        for name in model.model_fields
        if name not in last["fields"].get(kind, ())
    }
    if new:
        assert last["work_format"] < migrations.WORK_FORMAT, sorted(new)


def test_a_copy_of_a_new_workspace_is_made_at_this_versions_format(tmp_path):
    from engine.workspace import init_workspace
    from tests.conftest import DEMO_A

    ws = init_workspace(tmp_path / "new", template=DEMO_A, git=False)
    shutil.copytree(ws.root, tmp_path / "copy")
    conn = sqlite3.connect(tmp_path / "copy" / ws.db_path.name)
    assert conn.execute("SELECT schema FROM record_schema WHERE kind=?", (migrations.WORK,)).fetchone() == (
        migrations.WORK_FORMAT,
    )
    conn.close()
