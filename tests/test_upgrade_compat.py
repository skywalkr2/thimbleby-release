"""Opening a workspace an earlier installer made (the configuration compatibility policy): known settings and renamed
settings load, a setting no version knows is refused and named on the start screen, and nothing the person has is
changed by opening it."""

import shutil
import sqlite3
from pathlib import Path

import pytest
import yaml

from engine import desktop
from engine.config import loader
from engine.config.loader import ConfigError
from engine.config.schema import FILES
from engine.storage import Store
from engine.storage.db import INDEXES, LATEST_BY, _make_indexes
from engine.storage.store import _FIND_INDEXES
from engine.workspace import init_workspace, resolve
from tests.conftest import DEMO_A
from tests.test_desktop import Shell, env_for

ALPHA_DATABASE = Path(__file__).parent / "fixtures" / "alpha_build" / "workspace.sqlite"


def previous_installer_workspace(tmp_path: Path) -> Path:
    """A workspace with records, a ledger and settings as the earlier installer wrote them, the setting that build
    added to the dispatch file included."""
    ws = init_workspace(tmp_path / "old", template=DEMO_A, git=False)
    path = ws.root / "config" / "dispatch.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    data = data or {}
    data.setdefault("knowledge", {})["apply_guesses"] = False
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return ws.root


def tables(db: Path) -> dict[str, list]:
    conn = sqlite3.connect(db)
    try:
        names = [
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        ]
        return {n: sorted(map(repr, conn.execute(f'SELECT * FROM "{n}"'))) for n in names}
    finally:
        conn.close()


def test_a_workspace_from_the_previous_installer_opens_with_its_settings_and_all_its_data(tmp_path):
    root = previous_installer_workspace(tmp_path)
    ws = resolve(root)
    before_files = {p: p.read_bytes() for p in (root / "config").rglob("*.yaml")}
    before_db = tables(ws.db_path)
    assert before_db["records"] and before_db["ledger"]
    cfg = ws.config()
    assert cfg.dispatch.knowledge.apply_guesses is False
    assert cfg.retired == [] and cfg.deprecated == {}
    store = Store(ws.db_path, cfg=cfg)
    store.close()
    assert tables(ws.db_path) == before_db
    assert {p: p.read_bytes() for p in (root / "config").rglob("*.yaml")} == before_files


def nothing_lost(before: dict[str, list], after: dict[str, list]) -> bool:
    """Whether every row is as it was. The tables this version added are made, empty, and the format the work is saved
    in is noted in `record_schema`."""
    new = {name for name in after if name not in before}
    same = {n: r for n, r in after.items() if n not in new and n != "record_schema"}
    return same == {n: r for n, r in before.items() if n != "record_schema"} and not any(after[n] for n in new)


def alpha_database(tmp_path: Path) -> Path:
    """The database of a workspace the first alpha build made, with one side, two to-dos and a waiting request."""
    path = tmp_path / "thimbleby.db"
    shutil.copy(ALPHA_DATABASE, path)
    return path


def kept_indexes(db: Path) -> dict[str, str]:
    conn = sqlite3.connect(db)
    try:
        return dict(conn.execute("SELECT name, sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL"))
    finally:
        conn.close()


def read_through_its_indexes(store: Store) -> tuple[int, int, int]:
    """What screens read by naming an index, which the database refuses when the index doesn't fit the read."""
    view = store.read()
    waiting = view.requests_unfinished()
    for kind, fields in _FIND_INDEXES:
        view.find(kind, dict.fromkeys(fields, "nothing"))
    for kind, group, time in LATEST_BY:
        view.latest_by(kind, group, time)
    return len(waiting), len(view.find("action", {"status": "open"})), len(view.list("project"))


def test_the_database_the_alpha_build_saved_opens_and_every_read_by_index_works(tmp_path):
    path = alpha_database(tmp_path)
    before = tables(path)
    store = Store(path)
    assert read_through_its_indexes(store) == (1, 2, 1)
    store.close()
    assert nothing_lost(before, tables(path))
    assert {n: s for n, s in kept_indexes(path).items() if n in INDEXES} == {
        n: f"CREATE INDEX {n} {d}" for n, d in INDEXES.items()
    }


def test_an_index_kept_with_an_older_definition_is_made_again_and_the_reads_work(tmp_path):
    """S-1511: an index an earlier version made for another read under the same name can't answer today's read, and
    looking for its name alone left it in place, so the screen that names it failed in an upgraded workspace only."""
    path = alpha_database(tmp_path)
    conn = sqlite3.connect(path)
    conn.execute("DROP INDEX request_unfinished")
    conn.execute("CREATE INDEX request_unfinished ON records(kind) WHERE kind='request' AND deleted=1")
    conn.execute("DROP INDEX action_status")  # and one an earlier version didn't have
    conn.commit()
    conn.close()
    before = tables(path)
    store = Store(path)
    assert read_through_its_indexes(store) == (1, 2, 1)
    store.close()
    assert (
        kept_indexes(path)["request_unfinished"] == f"CREATE INDEX request_unfinished {INDEXES['request_unfinished']}"
    )
    assert nothing_lost(before, tables(path))


def test_a_workspace_whose_indexes_are_right_is_opened_without_the_write_lock(tmp_path):
    path = alpha_database(tmp_path)
    Store(path).close()
    writer = sqlite3.connect(path, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")
    try:
        conn = sqlite3.connect(path, isolation_level=None, timeout=0)
        _make_indexes(conn)  # with another process writing, this would be refused if it asked for the lock
        conn.close()
    finally:
        writer.execute("ROLLBACK")
        writer.close()


def test_a_stored_mail_reach_past_fourteen_days_is_kept_and_the_file_is_not_rewritten(tmp_path):
    root = previous_installer_workspace(tmp_path)
    path = root / "config" / "watch.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["look_back_choices"] = [30, 90, 365]
    data["full_read_choices"] = [14, 30, 90]
    data["first_headers_days"] = 365
    data["full_read_max_items"] = 5000
    source = data["sources"][0]
    source["first_run_days"] = 30
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    kept = path.read_bytes()
    cfg = resolve(root).config()
    assert cfg.watch.look_back_choices == [30, 90, 365]
    assert cfg.watch.full_read_choices == [14, 30, 90]
    assert cfg.watch.first_headers_days == 365
    assert cfg.watch.full_read_max_items == 5000
    assert cfg.watch.sources[0].first_run_days == 30
    assert not hasattr(cfg, "adjusted")
    assert path.read_bytes() == kept


def test_a_renamed_setting_is_read_under_its_new_name_and_reported(tmp_path):
    root = previous_installer_workspace(tmp_path)
    path = root / "config" / "ui.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    data = data or {}
    data.get("followups", {}).pop("question_after_days", None)
    data.setdefault("today", {})["nudge_after_days"] = 9
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    cfg = resolve(root).config()
    assert cfg.ui.followups.question_after_days == 9
    assert cfg.deprecated == {"ui.today.nudge_after_days": "ui.followups.question_after_days"}


def test_a_retired_setting_is_set_aside_and_listed_never_silently_dropped(tmp_path, monkeypatch):
    root = previous_installer_workspace(tmp_path)
    path = root / "config" / "dispatch.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["knowledge"]["gone_setting"] = True
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(ConfigError) as err:
        resolve(root).config()
    assert err.value.unknown == ["dispatch.knowledge.gone_setting"]
    monkeypatch.setattr(loader, "RETIRED_KEYS", ("dispatch.knowledge.gone_setting",))
    cfg = resolve(root).config()
    assert cfg.retired == ["dispatch.knowledge.gone_setting"]
    assert "gone_setting" in path.read_text(encoding="utf-8")


def test_no_setting_in_use_has_a_name_an_earlier_version_gave_up():
    """A reused name would be set aside at load, so what the person chose for it would never count."""
    reused = []
    for key in (*loader.RETIRED_KEYS, *loader.RENAMED_KEYS):
        file, *path = key.split(".")
        holder = FILES[file]()
        for part in path[:-1]:
            holder = getattr(holder, part, None)
        if path[-1] in getattr(type(holder), "model_fields", {}):
            reused.append(key)
    assert reused == []


def test_a_setting_no_version_knows_stops_the_start_with_a_screen_that_names_it_and_changes_nothing(tmp_path):
    root = previous_installer_workspace(tmp_path)
    path = root / "config" / "dispatch.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["knowledge"]["from_a_newer_version"] = 1
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    before_files = {p: p.read_bytes() for p in (root / "config").rglob("*.yaml")}
    before_db = tables(resolve(root).db_path)
    shell = Shell()
    env = env_for(tmp_path)
    assert desktop.run(root, tmp_path / "logs", shell, environ=env, launch=lambda *a, **k: None) == 1
    ((kind, _),) = shell.problems
    assert kind == "config"
    assert "dispatch.knowledge.from_a_newer_version" in shell.words["desktop.problem.config.text"].format(**shell.facts)
    assert {p: p.read_bytes() for p in (root / "config").rglob("*.yaml")} == before_files
    assert tables(resolve(root).db_path) == before_db
