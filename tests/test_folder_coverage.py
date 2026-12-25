"""A watched folder says only what is known (S-0896): the three facts a read keeps apart, the words for a folder with no
new file, the setting that asks to be told, and removals that are held, never concluded from a doubtful read."""

from __future__ import annotations

import os
from datetime import timedelta

import pytest
import yaml

from engine import watch
from engine.config import load_config
from engine.storage import Store
from tests.test_watch import NOW, make, source_text


def touch(path, text, when):
    path.write_text(text, encoding="utf-8")
    stamp = when.timestamp()
    os.utime(path, (stamp, stamp))


def folder_world(tmp_path, count=1, **source):
    """A watched folder of `count` files, all changed an instant before NOW, read once."""
    folder = tmp_path / "drive"
    folder.mkdir()
    for n in range(count):
        touch(folder / f"note-{n}.md", f"Note {n}\n", NOW - timedelta(minutes=1))
    ws, cfg, store = make(
        tmp_path,
        [
            {
                "id": "drive",
                "connector": "folder",
                "label": "Cloud drive",
                "first_run": "baseline",
                "settings": {"path": str(folder)},
                **source,
            }
        ],
    )
    watch.refresh(ws, store, cfg, "drive", NOW)
    return ws, cfg, store, folder


def reload(ws, store, **changes):
    store.close()
    current = yaml.safe_load((ws.config_dir / "watch.yaml").read_text(encoding="utf-8"))
    for key, value in changes.items():
        current["sources"][0][key] = value
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump(current), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    return cfg, Store(ws.db_path, cfg=cfg)


# ---- V1: three facts, kept apart -------------------------------------------------------------------------------------


def test_a_folder_read_keeps_readable_last_change_and_verified_freshness_as_three_facts(tmp_path):
    ws, cfg, store, folder = folder_world(tmp_path, 2)
    try:
        touch(folder / "note-0.md", "Note 0, edited\n", NOW - timedelta(days=3))
        run = watch.refresh(ws, store, cfg, "drive", NOW + timedelta(hours=1))
        read = watch.last_read(store, "drive")
        assert run.outcome == "ok"
        assert read.data["readable"] is True
        assert str(read.data["last_change_seen"]).startswith((NOW - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M"))
        assert read.data["freshness_verified"] is False  # a plain folder never verifies it
    finally:
        store.close()


def test_a_source_that_gives_its_own_time_verifies_its_freshness_and_one_that_does_not_never_does(tmp_path):
    items = [{"key": "a", "title": "A", "text": "first"}]
    ws, cfg, store = make(
        tmp_path,
        [
            {
                "id": "own",
                "connector": "fake",
                "first_run": "all",
                "settings": {"items": items, "generated_at": (NOW - timedelta(hours=1)).isoformat()},
            }
        ],
    )
    try:
        watch.refresh(ws, store, cfg, "own", NOW)
        assert watch.last_read(store, "own").data["freshness_verified"] is True
    finally:
        store.close()


def test_forty_quiet_days_is_never_read_as_a_sync_failure_or_as_nothing_new(tmp_path):
    ws, cfg, store, _ = folder_world(tmp_path)
    try:
        later = NOW + timedelta(days=40)
        run = watch.refresh(ws, store, cfg, "drive", later)
        source = cfg.watch.sources[0]
        assert run.outcome == "ok" and (run.new, run.changed, run.removed) == ([], [], [])
        # not failing, not old data, not stale after a read: nothing is inferred from the age of the files
        assert watch.unread(store, cfg, source, later) is None and watch.old_data(store, cfg, source, later) is None
        assert watch.quiet_since(store, cfg, source, later) is not None
        assert watch.last_read(store, "drive").data["freshness_verified"] is False
    finally:
        store.close()


# ---- V2: the words ----------


def test_a_folder_changed_lately_is_not_quiet_and_one_not_changed_for_a_while_is(tmp_path):
    ws, cfg, store, folder = folder_world(tmp_path)
    try:
        source = cfg.watch.sources[0]
        assert watch.quiet_since(store, cfg, source, NOW + timedelta(minutes=5)) is None
        # Never quiet sooner than a day, however short the source's own interval.
        assert watch.quiet_since(store, cfg, source, NOW + timedelta(hours=2)) is None
        assert watch.quiet_since(store, cfg, source, NOW + timedelta(hours=cfg.watch.stale_after_hours + 1)) is not None
    finally:
        store.close()


def test_a_listing_cut_off_is_not_quiet_either(tmp_path, monkeypatch):
    ws, cfg, store, folder = folder_world(tmp_path)
    try:
        monkeypatch.setattr("engine.connectors._list_folder", lambda f, s: (sorted(folder.iterdir()), False))
        watch.refresh(ws, store, cfg, "drive", NOW + timedelta(days=2))
        assert watch.last_read(store, "drive").data["readable"] is False
        assert watch.quiet_since(store, cfg, cfg.watch.sources[0], NOW + timedelta(days=2)) is None
    finally:
        store.close()


def test_a_source_that_expects_change_says_so_only_after_those_days_and_one_that_doesnt_never_does(tmp_path):
    ws, cfg, store, _ = folder_world(tmp_path)
    try:
        cfg, store = reload(ws, store, expect_change_days=7)
        source = cfg.watch.sources[0]
        assert watch.expected_change_missing(store, cfg, source, NOW + timedelta(days=6)) is None
        assert watch.expected_change_missing(store, cfg, source, NOW + timedelta(days=9)) is not None
        cfg, store = reload(ws, store, expect_change_days=None)
        assert watch.expected_change_missing(store, cfg, cfg.watch.sources[0], NOW + timedelta(days=90)) is None
    finally:
        store.close()


def test_the_expect_change_setting_takes_one_to_three_hundred_sixty_five_days(tmp_path):
    from pydantic import ValidationError

    from engine.config.schema import WatchSource

    for bad in (0, 366, -1):
        with pytest.raises(ValidationError):
            WatchSource(id="x", connector="folder", expect_change_days=bad)
    assert WatchSource(id="x", connector="folder").expect_change_days is None
    assert WatchSource(id="x", connector="folder", expect_change_days=365).expect_change_days == 365


def test_today_has_a_line_for_a_folder_that_expects_change_and_got_none(tmp_path):
    from engine.today_queue import queue

    ws, cfg, store, _ = folder_world(tmp_path)
    try:
        cfg, store = reload(ws, store, expect_change_days=7)
        quiet = [
            line
            for line in queue(ws, store, cfg, NOW + timedelta(days=9))
            if line.kind == "source_unread" and line.problem_kind == "quiet"
        ]
        assert [line.source for line in quiet] == ["drive"]
        assert not [
            line
            for line in queue(ws, store, cfg, NOW + timedelta(days=3))
            if line.kind == "source_unread" and line.problem_kind == "quiet"
        ]
    finally:
        store.close()


# ---- V3: removals are held ----------


def empty(folder):
    for path in folder.iterdir():
        path.unlink()


@pytest.mark.parametrize("count", [1, 6])
def test_a_folder_that_empties_completely_is_held_at_any_size_and_hands_in_no_removal(tmp_path, count):
    ws, cfg, store, folder = folder_world(tmp_path, count)
    try:
        empty(folder)  # a drive that disconnected leaves an empty mount point
        result = watch.refresh(ws, store, cfg, "drive", NOW + timedelta(hours=1))
        assert result.removed == [] and result.outcome == "ok"
        assert all(not s.data["gone"] for s in store.read().find("snapshot", {"source": "drive"}))
        held = watch.removal_hold(store.read(), cfg.watch.sources[0])
        assert held is not None and held.count == count and held.known == count and not held.waiting
    finally:
        store.close()


def test_a_read_that_drops_half_of_ten_files_is_held_and_a_read_that_drops_four_is_not(tmp_path):
    ws, cfg, store, folder = folder_world(tmp_path, 10)
    try:
        for n in range(4):
            (folder / f"note-{n}.md").unlink()
        taken = watch.refresh(ws, store, cfg, "drive", NOW + timedelta(hours=1))
        assert watch.removal_hold(store.read(), cfg.watch.sources[0]) is None
        (request,) = taken.removed  # one input names all four
        text = source_text(ws, store, request)[1]
        assert [n for n in range(10) if f"note-{n}.md is no longer in Cloud drive." in text] == [0, 1, 2, 3]
        # five of the six left is more than half of what is known and at least five: held
        for n in range(4, 9):
            (folder / f"note-{n}.md").unlink()
        held = watch.refresh(ws, store, cfg, "drive", NOW + timedelta(hours=2))
        assert held.removed == [] and watch.removal_hold(store.read(), cfg.watch.sources[0]).count == 5
    finally:
        store.close()


def test_a_few_files_removed_from_a_big_folder_are_still_handed_in(tmp_path):
    ws, cfg, store, folder = folder_world(tmp_path, 3)
    try:
        (folder / "note-0.md").unlink()
        taken = watch.refresh(ws, store, cfg, "drive", NOW + timedelta(hours=1))
        assert len(taken.removed) == 1
    finally:
        store.close()


def test_files_that_come_back_clear_the_hold_with_no_removal_and_no_change(tmp_path):
    ws, cfg, store, folder = folder_world(tmp_path, 3)
    try:
        saved = {p.name: p.read_text(encoding="utf-8") for p in folder.iterdir()}
        empty(folder)
        watch.refresh(ws, store, cfg, "drive", NOW + timedelta(hours=1))
        for name, text in saved.items():
            touch(folder / name, text, NOW - timedelta(minutes=1))
        back = watch.refresh(ws, store, cfg, "drive", NOW + timedelta(hours=2))
        assert (back.new, back.changed, back.removed) == ([], [], [])
        assert watch.removal_hold(store.read(), cfg.watch.sources[0]) is None
        assert all(not s.data["gone"] for s in store.read().find("snapshot", {"source": "drive"}))
    finally:
        store.close()


def test_some_files_returning_keep_holding_what_is_still_missing_of_that_same_loss(tmp_path):
    ws, cfg, store, folder = folder_world(tmp_path, 10)
    try:
        saved = {p.name: p.read_text(encoding="utf-8") for p in folder.iterdir()}
        empty(folder)
        watch.refresh(ws, store, cfg, "drive", NOW + timedelta(hours=1))
        for name in list(saved)[:8]:
            touch(folder / name, saved[name], NOW - timedelta(minutes=1))
        part = watch.refresh(ws, store, cfg, "drive", NOW + timedelta(hours=2))
        assert part.removed == []  # two missing of ten is under the share, but they belong to the held loss
        assert watch.removal_hold(store.read(), cfg.watch.sources[0]).count == 2
    finally:
        store.close()


def test_a_listing_that_was_cut_off_concludes_no_deletion_at_any_size(tmp_path, monkeypatch):
    ws, cfg, store, folder = folder_world(tmp_path, 3)
    try:
        (folder / "note-0.md").unlink()
        listed = sorted(folder.iterdir())
        monkeypatch.setattr("engine.connectors._list_folder", lambda f, s: (listed, False))
        cut = watch.refresh(ws, store, cfg, "drive", NOW + timedelta(hours=1))
        assert cut.removed == []
        assert all(not s.data["gone"] for s in store.read().find("snapshot", {"source": "drive"}))
        assert watch.removal_hold(store.read(), cfg.watch.sources[0]) is None  # nothing was concluded or held
    finally:
        store.close()


def test_the_folder_reader_says_a_part_it_could_not_list_made_the_listing_incomplete(tmp_path, monkeypatch):
    from engine.connectors import _list_folder

    (tmp_path / "one.md").write_text("x", encoding="utf-8")
    names, whole = _list_folder(tmp_path, True)
    assert whole and [p.name for p in names] == ["one.md"]

    def walk(top, onerror=None, **kw):
        onerror(PermissionError("denied"))
        return iter(())

    monkeypatch.setattr("engine.connectors.os.walk", walk)
    assert _list_folder(tmp_path, True)[1] is False


def test_the_person_confirming_the_removal_hands_the_removals_in_once(tmp_path):
    ws, cfg, store, folder = folder_world(tmp_path, 2)
    try:
        empty(folder)
        watch.refresh(ws, store, cfg, "drive", NOW + timedelta(hours=1))
        made = watch.confirm_removals(ws, store, cfg, "drive", NOW + timedelta(hours=2))
        (request,) = made  # one input names both
        text = source_text(ws, store, request)[1]
        assert all(f"note-{n}.md is no longer in Cloud drive." in text for n in range(2))
        assert watch.removal_hold(store.read(), cfg.watch.sources[0]) is None
        assert watch.confirm_removals(ws, store, cfg, "drive", NOW + timedelta(hours=3)) == []
        again = watch.refresh(ws, store, cfg, "drive", NOW + timedelta(hours=4))
        assert again.removed == []  # nothing is known any more, so the empty folder removes nothing
    finally:
        store.close()


def test_waiting_for_the_files_keeps_the_hold_quiet_and_removes_nothing(tmp_path):
    ws, cfg, store, folder = folder_world(tmp_path, 2)
    try:
        empty(folder)
        watch.refresh(ws, store, cfg, "drive", NOW + timedelta(hours=1))
        assert watch.wait_for_files(store, cfg, "drive") is True
        watch.refresh(ws, store, cfg, "drive", NOW + timedelta(hours=2))
        held = watch.removal_hold(store.read(), cfg.watch.sources[0])
        assert held is not None and held.waiting and held.count == 2
        assert all(not s.data["gone"] for s in store.read().find("snapshot", {"source": "drive"}))
    finally:
        store.close()


def test_today_asks_once_with_two_answers_and_stops_asking_after_one(tmp_path):
    from engine.today_queue import queue

    ws, cfg, store, folder = folder_world(tmp_path, 2)
    try:
        empty(folder)
        watch.refresh(ws, store, cfg, "drive", NOW + timedelta(hours=1))
        watch.refresh(ws, store, cfg, "drive", NOW + timedelta(hours=2))
        lines = [line for line in queue(ws, store, cfg, NOW + timedelta(hours=3)) if line.kind == "source_gone"]
        assert len(lines) == 1 and lines[0].source == "drive" and lines[0].count == 2
        watch.wait_for_files(store, cfg, "drive")
        assert not [line for line in queue(ws, store, cfg, NOW + timedelta(hours=3)) if line.kind == "source_gone"]
    finally:
        store.close()


def test_the_share_is_a_setting_with_a_default_and_a_range():
    from engine.config.schema import WatchFile

    assert WatchFile().mass_removal_share == 0.5
    with pytest.raises(ValueError):
        WatchFile(mass_removal_share=0)
    with pytest.raises(ValueError):
        WatchFile(mass_removal_share=1.5)


def test_the_progress_snapshot_says_quiet_for_a_folder_with_no_new_file_and_not_ok(tmp_path):
    from engine.acquisition import snapshot

    ws, cfg, store, _ = folder_world(tmp_path)
    try:
        later = NOW + timedelta(hours=cfg.watch.stale_after_hours + 2)
        watch.refresh(ws, store, cfg, "drive", later)
        (progress,) = snapshot(store, cfg, later).sources
        assert progress.read_state == "quiet"
        (fresh,) = snapshot(store, cfg, NOW + timedelta(minutes=3)).sources
        assert fresh.read_state == "ok"
    finally:
        store.close()


def test_the_routes_answer_a_held_folder_and_an_older_copy_and_the_source_view_says_what_is_known(tmp_path):
    from fastapi.testclient import TestClient

    from api.app import create_app

    ws, cfg, store, folder = folder_world(tmp_path, 3)
    store.close()
    cfg = ws.config(env={}, flags={"server.base_path": "/", "storage.backups.automatic": False})
    app = create_app(ws, cfg, "token", ui_dist=tmp_path / "no-ui")
    with TestClient(app, headers={"Authorization": "Bearer token"}) as client:
        held_store = app.state.store
        empty(folder)
        watch.refresh(ws, held_store, cfg, "drive", NOW + timedelta(hours=1))
        (view,) = [v for v in client.get("/api/watch").json() if v["id"] == "drive"]
        assert view["quiet_since"] is None and view["serving_older_copy"] is None  # nothing listed, nothing to date
        assert client.post("/api/watch/nowhere/removals/wait").status_code == 404
        assert client.post("/api/watch/drive/removals/wait").json() == {"count": 0}
        assert watch.removal_hold(held_store.read(), cfg.watch.sources[0]).waiting
        assert client.post("/api/watch/drive/removals/confirm").json() == {"count": 3}
        assert watch.removal_hold(held_store.read(), cfg.watch.sources[0]) is None
        # nothing is serving an older copy, so accepting one is refused in plain words
        assert client.post("/api/watch/drive/accept-copy").status_code == 409
