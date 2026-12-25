"""A note in the capture folder is known by its words, not only by its name (design 6.32, S-1913): renamed, or moved out
of the folder and back, it is the same note and its to-dos are made once; a copy the person then edits is a new note;
two notes with the same words are read once. Everything here is made up."""

from __future__ import annotations

import os
import shutil
from datetime import timedelta

import pytest

from engine.watch import refresh
from tests.test_folder_feed_intake import NOW, assistant_reads, folder_source, handed_text, make, snapshot_keys

WORDS = "Buy stamps.\nCall the dentist.\n"


class Drop:
    def __init__(self, tmp_path):
        self.folder = tmp_path / "drop"
        self.folder.mkdir()
        self.ws, self.cfg, self.store = make(tmp_path, [folder_source(self.folder)])
        self.hours = 0

    def note(self, name: str, words: str, *, hours: float | None = None):
        """Write a note, last changed `hours` after the first read (before it when not given)."""
        path = self.folder / name
        path.write_text(words, encoding="utf-8")
        when = (NOW + timedelta(hours=hours if hours is not None else -1)).timestamp()
        os.utime(path, (when, when))
        return path

    def read(self) -> list[str]:
        """Read the folder an hour later and let the assistant read what came in: the words of each input made."""
        result = refresh(self.ws, self.store, self.cfg, "drop", NOW + timedelta(hours=self.hours))
        assert result.outcome == "ok"
        self.hours += 1
        assistant_reads(self.store)
        return [handed_text(self.ws, self.store, r) for r in [*result.new, *result.changed]]


@pytest.fixture
def drop(tmp_path):
    made = Drop(tmp_path)
    yield made
    made.store.close()


def test_a_renamed_note_is_the_same_note_and_its_edits_are_still_followed(drop):
    drop.note("notes.txt", WORDS)
    assert len(drop.read()) == 1
    (drop.folder / "notes.txt").rename(drop.folder / "monday-notes.txt")
    assert drop.read() == []
    assert snapshot_keys(drop.store) == ["monday-notes.txt"]
    drop.note("monday-notes.txt", WORDS + "Book the car in.\n", hours=2)
    (update,) = drop.read()
    assert "Book the car in." in update and "updates an earlier version of the same note" in update, (
        "only the new line is new"
    )


def test_notes_moved_out_of_the_folder_and_back_are_not_read_again(drop, tmp_path):
    away = tmp_path / "away"
    away.mkdir()
    for n in range(6):
        drop.note(f"note {n}.txt", f"Call number {n}.\n")
    assert len(drop.read()) == 6
    for n in range(6):
        shutil.move(drop.folder / f"note {n}.txt", away / f"note {n}.txt")
    assert drop.read() == [] and snapshot_keys(drop.store) == []
    for n in range(6):
        shutil.move(away / f"note {n}.txt", drop.folder / f"{'back ' if n else ''}note {n}.txt")
    assert drop.read() == []
    assert len(snapshot_keys(drop.store)) == 6
    assert drop.read() == []


def test_a_copy_the_person_edits_is_a_new_note_and_the_first_one_stays(drop):
    drop.note("notes.txt", WORDS)
    drop.read()
    # Edited before the folder is read again.
    drop.note("other.txt", WORDS + "Book the car in.\n", hours=0.5)
    (new,) = drop.read()
    assert new.strip() == (WORDS + "Book the car in.").strip(), "a new note goes in whole"
    # Copied, read, and edited later.
    drop.note("third.txt", WORDS)
    assert drop.read() == []
    drop.note("third.txt", WORDS + "Water the plants.\n", hours=3)
    (new,) = drop.read()
    assert new.strip() == (WORDS + "Water the plants.").strip()
    assert snapshot_keys(drop.store) == ["notes.txt", "other.txt", "third.txt"]


def test_two_notes_with_the_same_words_are_read_once_and_stay_so_when_one_changes_or_goes(drop):
    drop.note("one.txt", WORDS)
    drop.note("two.txt", WORDS)
    assert len(drop.read()) == 1
    assert drop.read() == []
    drop.note("one.txt", WORDS + "Book the car in.\n", hours=2)
    (update,) = drop.read()
    assert "updates an earlier version of the same note" in update
    (drop.folder / "one.txt").unlink()
    assert drop.read() == [], "the copy's words were read before"


def test_the_same_words_written_again_after_the_note_was_deleted_are_a_new_note(drop):
    drop.note("shopping.txt", "Buy stamps.\n")
    drop.read()
    (drop.folder / "shopping.txt").unlink()
    drop.read()
    # Written after the first one was read: the person wants stamps again.
    drop.note("shopping.txt", "Buy stamps.\n", hours=1.5)
    assert [t.strip() for t in drop.read()] == ["Buy stamps."]


def test_notes_with_different_words_are_never_taken_as_one(drop):
    drop.note("one.txt", WORDS)
    drop.read()
    (drop.folder / "one.txt").unlink()
    drop.note("two.txt", "Buy stamps.\nCall the plumber.\n", hours=0.5)
    (new,) = drop.read()
    assert "Call the plumber." in new and "updates an earlier version" not in new
