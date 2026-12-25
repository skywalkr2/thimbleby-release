"""Cleaning an input's quoted history reads a bounded set of other saved inputs (S-1051), never every one.

A quoted earlier message is compared with the saved inputs of the same subject first (the rest of its thread), then
those from the same sender, then the newest, at most `cleaning.compare_sources`. The cleaned text is the same as the
one made by reading every saved input whenever the quoted message is among them; a quote nothing among them holds is
kept and marked as quoted, never removed. The counts are source files read, never times.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from engine import cleaning, intake, packet
from engine.cleaning import clean, normalize
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

NOW = datetime(2026, 6, 1, 9, 0, tzinfo=UTC)
TODAY = date(2026, 6, 1)
ORIGINAL = "Order 77 delay\nThe harbor pallets for order 77 will reach the depot on Thursday, not Tuesday."
SAID = "The harbor pallets for order 77 will reach the depot on Thursday, not Tuesday."
QUOTING = f"Order 77 delay\nThanks.\n> {SAID}\nSee you."


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    """The saved texts kept between inputs start empty, so a test counts its own reads."""
    monkeypatch.setattr(packet, "_KNOWN", cleaning.NormalizedFiles(packet._KNOWN_CHARS))


def _workspace(tmp_path, unrelated: int, limit: int):
    """A workspace whose oldest saved input is the thread's first message, then `unrelated` more, newest last."""
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={})
    cfg.dispatch.cleaning.compare_sources = limit
    store = Store(ws.db_path, cfg=cfg)
    intake.hand_in(ws, store, pasted=ORIGINAL, now=NOW)
    for n in range(unrelated):
        intake.hand_in(
            ws, store, pasted=f"Note {n}\nThe stock count {n:04d} is done.", now=NOW + timedelta(minutes=n + 1)
        )
    return ws, cfg, store


def _reads(ws, monkeypatch):
    """The saved input files read while it is on, in a list."""
    read: list[str] = []
    real = Path.read_text

    def read_text(path, *args, **kwargs):
        if Path(path).parent == ws.sources_dir:
            read.append(Path(path).name)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    return read


def _all_saved(ws, store, exclude: str):
    return [
        normalize((ws.sources_dir / f"{s.data['content_hash']}.txt").read_text(encoding="utf-8"))
        for s in store.read().list("source")
        if s.id != exclude
    ]


def test_a_reply_in_a_thread_is_cleaned_as_if_every_saved_input_had_been_read(tmp_path):
    ws, cfg, store = _workspace(tmp_path, unrelated=40, limit=5)
    try:
        handed = intake.hand_in(ws, store, pasted=QUOTING.replace("Order 77 delay", "Re: Order 77 delay", 1), now=NOW)
        built = packet.build(ws, store, cfg, handed.request, TODAY)
        source = store.read().get("request", handed.request).data["source"]
        reference = clean(
            (ws.sources_dir / f"{store.read().get('source', source).data['content_hash']}.txt").read_text(
                encoding="utf-8"
            ),
            cfg.dispatch.cleaning,
            known_normalized=_all_saved(ws, store, source),
        )
        assert built.cleaned == reference
        assert "[quoted]" not in built.cleaned.text and built.cleaned.removed_quoted_lines == 1
    finally:
        store.close()


def test_a_quote_of_one_of_the_newest_inputs_is_found_without_its_subject(tmp_path):
    ws, cfg, store = _workspace(tmp_path, unrelated=40, limit=5)
    try:
        newest = "Another subject\n> The stock count 0039 is done.\nThanks."
        handed = intake.hand_in(ws, store, pasted=newest, now=NOW + timedelta(hours=2))
        built = packet.build(ws, store, cfg, handed.request, TODAY)
        assert "[quoted]" not in built.cleaned.text and built.cleaned.removed_quoted_lines == 1
    finally:
        store.close()


def test_a_quote_that_matches_nothing_reads_at_most_the_limit_not_every_saved_input(tmp_path, monkeypatch):
    ws, cfg, store = _workspace(tmp_path, unrelated=60, limit=5)
    try:
        handed = intake.hand_in(ws, store, pasted="Hello.\n> A sentence no saved message holds.\nBye.", now=NOW)
        read = _reads(ws, monkeypatch)
        built = packet.build(ws, store, cfg, handed.request, TODAY)
        assert len(read) <= 5 + 1, f"{len(read)} files read for a limit of 5"  # the input's own file, then the limit
        assert "[quoted] A sentence no saved message holds." in built.cleaned.text
    finally:
        store.close()


def test_a_quote_of_an_input_beyond_the_limit_is_kept_and_marked_never_removed(tmp_path):
    ws, cfg, store = _workspace(tmp_path, unrelated=40, limit=5)
    try:
        # The oldest input is not the newest five and shares no subject with this message.
        handed = intake.hand_in(
            ws,
            store,
            pasted=f"Different subject\n> {SAID}",
            now=NOW + timedelta(hours=2),
        )
        built = packet.build(ws, store, cfg, handed.request, TODAY)
        assert "[quoted] The harbor pallets for order 77" in built.cleaned.text
        assert built.cleaned.removed_quoted_lines == 0
    finally:
        store.close()


def test_no_comparison_at_all_when_the_setting_is_zero(tmp_path, monkeypatch):
    ws, cfg, store = _workspace(tmp_path, unrelated=5, limit=0)
    try:
        handed = intake.hand_in(ws, store, pasted=QUOTING, now=NOW)
        read = _reads(ws, monkeypatch)
        built = packet.build(ws, store, cfg, handed.request, TODAY)
        assert len(read) == 1 and "[quoted]" in built.cleaned.text
    finally:
        store.close()


def test_the_candidates_are_the_same_subject_first_then_the_newest_and_never_the_input_itself(tmp_path):
    ws, cfg, store = _workspace(tmp_path, unrelated=10, limit=4)
    try:
        handed = intake.hand_in(ws, store, pasted="Re: Order 77 delay\nOk.", now=NOW + timedelta(hours=3))
        own = store.read().get("request", handed.request).data["source"]
        found = packet._compare_with(store, own, store.read().get("source", own), 4)
        titles = [store.read().get("source", i).data["title"] for i, _ in found]
        assert titles[0] == "Order 77 delay" and len(found) == 4 and own not in [i for i, _ in found]
        assert titles[1:] == ["Note 9", "Note 8", "Note 7"]
    finally:
        store.close()
