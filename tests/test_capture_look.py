"""A file put in a capture folder is read within seconds, not at the folder's next turn (S-1936): a look at the
folder's list every few seconds finds a new file once it is whole, and reads the folder; an edit of a note already taken
in waits for the turn. What the person asked for doesn't wait out the quiet after a screen's read, so a page that keeps
reading never holds it back. The looks are made by the test; nothing is waited for."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

import pytest

from engine import screen_priority
from engine.intake import source_text
from engine.worker import Events, Worker
from tests.test_silent_stops import ANSWER, NOTE, Scripted, env, hand, set_responder, worker_of  # noqa: F401
from tests.test_watch import make as watched

NOW = datetime(2026, 10, 19, 9, 0, tzinfo=UTC)


@pytest.fixture
def folder(tmp_path):
    """A workspace with one capture folder that was read once, and a worker over it."""
    place = tmp_path / "notes"
    place.mkdir()
    (place / "first.txt").write_text("The first note.", encoding="utf-8")
    ws, cfg, store = watched(
        tmp_path, [{"id": "notes", "connector": "capture", "label": "Notes", "settings": {"path": str(place)}}]
    )
    clock = [NOW]
    worker = Worker(ws, store, cfg, Events(), router_factory=lambda: None, now=lambda: clock[0])
    worker.run_due_watches()
    assert notes_of(ws, store) == ["The first note."]
    clock[0] += timedelta(seconds=30)  # its next turn is minutes away
    yield worker, store, cfg, place
    store.close()


def notes_of(ws, store) -> list[str]:
    """What was handed to the assistant, in order."""
    return [source_text(ws, store, r.data["source"]).strip() for r in store.read().list("request")]


def looks(worker, count: int = 2) -> list[int]:
    return [worker.read_new_captures() for _ in range(count)]


def test_a_new_file_is_read_by_the_second_look_and_only_once(folder):
    worker, store, _cfg, place = folder
    assert looks(worker, 3) == [0, 0, 0], "what was taken in before is not new"
    (place / "second.txt").write_text("The second note.", encoding="utf-8")
    assert worker.run_due_watches() == 0, "the folder's own turn has not come"
    assert looks(worker, 4) == [0, 1, 0, 0]
    assert notes_of(worker.ws, store) == ["The first note.", "The second note."]
    assert worker._wake.is_set(), "the assistant starts on it at once"


def test_a_file_still_being_written_is_left_to_finish(folder):
    worker, store, _cfg, place = folder
    looks(worker)
    growing = place / "long.txt"
    for n in range(1, 4):
        growing.write_text("Words. " * n, encoding="utf-8")
        assert worker.read_new_captures() == 0
    assert worker.read_new_captures() == 1
    assert notes_of(worker.ws, store)[1:] == [("Words. " * 3).strip()]


def test_an_edit_of_a_note_already_taken_in_waits_for_the_folders_turn(folder):
    worker, _store, _cfg, place = folder
    looks(worker)
    for n in range(3):
        (place / "first.txt").write_text(f"The first note, and more {n}.", encoding="utf-8")
        assert looks(worker) == [0, 0]


def test_a_file_that_cannot_be_read_is_tried_once_not_every_few_seconds(folder):
    worker, _store, _cfg, place = folder
    looks(worker)
    (place / "picture.heic").write_bytes(b"\x00\x01")
    assert looks(worker, 5) == [0, 1, 0, 0, 0]


def test_a_file_taken_out_and_put_back_is_looked_at_again(folder):
    worker, _store, _cfg, place = folder
    looks(worker)
    (place / "again.txt").write_text("Once.", encoding="utf-8")
    assert looks(worker) == [0, 1]
    (place / "again.txt").unlink()
    looks(worker)
    (place / "again.txt").write_text("Twice, other words.", encoding="utf-8")
    assert worker.read_new_captures() == 0


@pytest.mark.parametrize("change", [{"enabled": False}, {"every_minutes": 60}])
def test_a_folder_that_is_off_or_has_an_interval_set_by_hand_keeps_it(folder, change):
    worker, _store, cfg, place = folder
    for key, value in change.items():
        setattr(cfg.watch.sources[0], key, value)
    (place / "second.txt").write_text("The second note.", encoding="utf-8")
    assert looks(worker, 3) == [0, 0, 0]


def test_a_folder_that_is_gone_is_left_to_its_own_read_to_tell(folder):
    worker, store, _cfg, place = folder
    before = store.read().ledger_position()
    os.rename(place, place.with_name("moved"))
    assert looks(worker, 3) == [0, 0, 0]
    assert store.read().ledger_position() == before


def test_a_look_opens_no_file_and_reads_none_of_the_folders_earlier_reads(folder, monkeypatch):
    worker, store, _cfg, _place = folder
    looks(worker)
    monkeypatch.setattr("pathlib.Path.read_text", lambda *a, **k: pytest.fail("a file was opened"))
    seen: list[str] = []
    store._conn.set_trace_callback(seen.append)
    try:
        assert worker.read_new_captures() == 0
    finally:
        store._conn.set_trace_callback(None)
    assert len(seen) <= 3, seen


# ---- a page that keeps reading ------------------------------------------------------------------------------------


def test_what_the_person_asked_for_does_not_wait_out_the_quiet_after_a_screens_read(env, monkeypatch):  # noqa: F811
    set_responder(Scripted(ANSWER))
    asked: list[float] = []
    monkeypatch.setattr(
        screen_priority, "wait_for_screens", lambda cap, stopped, quiet_seconds=0.0: asked.append(quiet_seconds) or 0.0
    )
    worker = worker_of(env)
    quiet = env[1].steward.screen_quiet_seconds
    assert quiet > 0
    request = hand(env, NOTE)
    worker.run_pending()
    assert asked and asked[0] == 0.0, "a note the person put in only waits while a screen is being answered"
    assert env[2].read().get("request", request).data["state"] in ("review", "done")
    asked.clear()
    other = hand(env, NOTE + " Other words.")
    with env[2].transaction() as tx:
        tx.update("request", other, {"origin": "input"}, worker_ctx(), read_version=tx.get("request", other).version)
    worker.run_pending()
    assert asked and asked[0] == quiet, "everything else still lets a screen finish its reads first"


def worker_ctx():
    from engine.storage import WriteContext

    return WriteContext("engine", "trusted", "test.capture-look")
