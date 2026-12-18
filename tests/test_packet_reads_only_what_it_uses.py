"""A request's packet reads only what it uses (S-1171): the saved items it compares an input's quote with are read only
when the input quotes something, and not again for the next input; the runs it counts are found without parsing every
request. The counts are rows parsed and files read, never times, so a small machine cannot fail them, and a packet
that reads every saved item for each request would."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from engine import cleaning, intake, packet, refusals
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

NOW = datetime(2026, 6, 1, 9, 0, tzinfo=UTC)
TODAY = date(2026, 6, 1)


@pytest.fixture
def fresh_cache(monkeypatch):
    """The saved texts kept between inputs start empty, so a test counts its own reads."""
    monkeypatch.setattr(packet, "_KNOWN", cleaning.NormalizedFiles(packet._KNOWN_CHARS))


def _workspace(tmp_path, saved: int):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={})
    store = Store(ws.db_path, cfg=cfg)
    for n in range(saved):
        intake.hand_in(ws, store, pasted=f"Saved message number {n}.\nThe order {n:04d} ships on a Tuesday.", now=NOW)
    return ws, cfg, store


class _Counted:
    """The source files read and the JSON texts parsed while it is on."""

    def __init__(self, ws, monkeypatch):
        self.files = 0
        self.parses = 0
        real_read = Path.read_text
        real_loads = json.loads
        sources = ws.sources_dir

        def read_text(path, *args, **kwargs):
            if Path(path).parent == sources:
                self.files += 1
            return real_read(path, *args, **kwargs)

        def loads(*args, **kwargs):
            self.parses += 1
            return real_loads(*args, **kwargs)

        monkeypatch.setattr(Path, "read_text", read_text)
        monkeypatch.setattr(json, "loads", loads)

    def reset(self):
        self.files = self.parses = 0


def _build_for(ws, cfg, store, counted, pasted: str) -> tuple[int, int]:
    handed = intake.hand_in(ws, store, pasted=pasted, now=NOW)
    counted.reset()
    packet.build(ws, store, cfg, handed.request, TODAY)
    return counted.files, counted.parses


def test_an_input_that_quotes_nothing_reads_none_of_the_saved_items(tmp_path, monkeypatch, fresh_cache):
    reads = {}
    for saved in (5, 40):
        ws, cfg, store = _workspace(tmp_path / f"s{saved}", saved)
        try:
            counted = _Counted(ws, monkeypatch)
            reads[saved] = _build_for(ws, cfg, store, counted, "A new message.\nPlease confirm the delivery date.")
        finally:
            store.close()
            monkeypatch.undo()
            monkeypatch.setattr(packet, "_KNOWN", cleaning.NormalizedFiles(packet._KNOWN_CHARS))
    (few_files, few_parses), (many_files, many_parses) = reads[5], reads[40]
    assert few_files == many_files == 1  # only the input's own file
    # Eight times the saved items may cost a few more parses (the people, the open items), never eight times as many.
    assert many_parses <= few_parses + 40, f"{few_parses} parses with 5 saved items, {many_parses} with 40"


def test_a_quote_is_compared_with_the_saved_items_only_as_far_as_it_is_found(tmp_path, monkeypatch, fresh_cache):
    ws, cfg, store = _workspace(tmp_path, 30)
    try:
        counted = _Counted(ws, monkeypatch)
        quoting = "Thanks.\n> The order 0029 ships on a Tuesday.\nSee you."
        files, _ = _build_for(ws, cfg, store, counted, quoting)
        # The newest saved item holds the quote (candidates are read newest first): the input's own file and
        # the one item are read, not all thirty.
        assert files <= 3, files
    finally:
        store.close()


def test_a_quote_nobody_saved_reads_the_saved_items_once_for_all_inputs(tmp_path, monkeypatch, fresh_cache):
    ws, cfg, store = _workspace(tmp_path, 30)
    try:
        counted = _Counted(ws, monkeypatch)
        unknown = "Hello.\n> A sentence that no saved message holds.\nBye."
        first, _ = _build_for(ws, cfg, store, counted, unknown)
        second, _ = _build_for(ws, cfg, store, counted, unknown.replace("Hello", "Hi"))
        assert first >= 30
        assert second <= 2, f"{first} files read for the first input, {second} for the next"
    finally:
        store.close()


def test_a_saved_item_that_changed_is_never_answered_from_memory(tmp_path, monkeypatch, fresh_cache):
    ws, cfg, store = _workspace(tmp_path, 3)
    try:
        handed = intake.hand_in(ws, store, pasted="Thanks.\n> The order 0001 ships on a Tuesday.\nSee you.", now=NOW)
        assert "[quoted]" not in packet.build(ws, store, cfg, handed.request, TODAY).cleaned.text  # found: removed
        for path in ws.sources_dir.glob("*.txt"):  # every saved item that held it is rewritten
            if "order 0001" in path.read_text(encoding="utf-8"):
                path.write_text("Redacted.", encoding="utf-8")
        again = intake.hand_in(ws, store, pasted="Cheers.\n> The order 0001 ships on a Tuesday.\nBye.", now=NOW)
        assert "[quoted]" in packet.build(ws, store, cfg, again.request, TODAY).cleaned.text  # not found: kept
    finally:
        store.close()


def test_counting_a_task_kinds_runs_parses_only_the_requests_that_made_a_changeset(tmp_path, monkeypatch):
    parses = {}
    for queued in (10, 60):
        ws, cfg, store = _workspace(tmp_path / f"r{queued}", queued)
        try:
            counted = _Counted(ws, monkeypatch)
            counted.reset()
            with store.read_scope():
                assert refusals.recent_runs(store.read(), "notes", 5) == []
            parses[queued] = counted.parses
        finally:
            store.close()
            monkeypatch.undo()
    assert parses[10] == parses[60] == 0, parses
