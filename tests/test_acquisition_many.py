"""The snapshot of many sources reads each kind of record once (S-0886, S-1054): every source's progress equals the
one worked out for it alone, and the number of statements does not grow with the number of sources."""

from __future__ import annotations

import re
from dataclasses import asdict
from datetime import timedelta

from engine import acquisition
from tests.test_acquisition import _CTX, NOW, _make, _request, _run, _source

_SELECT = re.compile(r"^\s*(SELECT|WITH)\b", re.I)


def _healthy(tx, source: str) -> None:
    """A source that was taken in, read lately, and has work in several states."""
    _run(tx, source, reach=30)
    tx.create(
        "watch_run",
        {"source": source, "started_at": (NOW - timedelta(minutes=5)).isoformat(), "outcome": "ok"},
        _CTX,
    )
    for _ in range(2):
        _request(tx, "done", source=source, scope="reach")
    _request(tx, "queued", source=source, scope="reach")
    _request(tx, "running", source=source, scope="first_window")
    _request(tx, "done", source=source, scope="first_window")


def _odd(tx, source: str, kind: int) -> None:
    """A source in each of the states the cheap read cannot settle: a failing read, a throttled one, a read that
    served an older copy, mail waiting on the person's go, none read at all."""
    day = NOW - timedelta(days=2)
    if kind == 0:
        _run(tx, source, reach=30)
        for n in range(3):
            tx.create(
                "watch_run",
                {
                    "source": source,
                    "started_at": (day + timedelta(hours=n)).isoformat(),
                    "outcome": "failed",
                    "error_kind": "outage",
                },
                _CTX,
            )
    elif kind == 1:
        _run(tx, source, reach=30)
        tx.create(
            "watch_run",
            {
                "source": source,
                "started_at": (NOW - timedelta(days=3)).isoformat(),
                "outcome": "throttled",
                "retry_at": (NOW + timedelta(hours=1)).isoformat(),
            },
            _CTX,
        )
    elif kind == 2:
        _run(tx, source, reach=30)
        tx.create(
            "watch_run",
            {
                "source": source,
                "started_at": (NOW - timedelta(hours=1)).isoformat(),
                "outcome": "ok",
                "older_copy": True,
                "copy_made_at": (NOW - timedelta(days=9)).isoformat(),
            },
            _CTX,
        )
    elif kind == 3:
        _request(tx, "needs_you", source=source, scope="reach", approval="required")
        _request(tx, "failed", source=source, scope="look_back")
    else:
        _request(tx, "done", source=source, scope="first_window")


def _sources(count: int) -> list[dict]:
    return [_source(f"s{n:03d}", f"Source {n}") for n in range(count)]


def test_every_sources_progress_in_a_snapshot_is_the_one_worked_out_for_it_alone(tmp_path):
    sources = _sources(15)
    _ws, cfg, store = _make(tmp_path, sources)
    with store.transaction() as tx:
        for n, source in enumerate(sources):
            (_healthy(tx, source["id"]) if n % 3 == 0 else _odd(tx, source["id"], n % 5))
        for _ in range(4):
            _request(tx, "queued", source="not-a-source", scope="reach")
        _request(tx, "queued")
    found = acquisition.snapshot(store, cfg, NOW)
    assert len(found.sources) == len(sources)
    assert len({p.phase for p in found.sources}) > 2, "the sources are not all in one state"
    for progress, source in zip(found.sources, cfg.watch.sources, strict=True):
        assert asdict(progress) == asdict(acquisition.source_progress(store, cfg, source, NOW)), source.id
    store.close()


def _statements(store, cfg) -> int:
    seen: list[str] = []
    conn = store._conn
    conn.set_trace_callback(seen.append)
    try:
        acquisition.snapshot(store, cfg, NOW)
    finally:
        conn.set_trace_callback(None)
    return sum(1 for sql in seen if _SELECT.match(sql))


def test_the_statements_of_a_snapshot_do_not_grow_with_the_number_of_sources(tmp_path):
    counts = {}
    for count in (3, 40):
        _ws, cfg, store = _make(tmp_path / f"n{count}", _sources(count))
        with store.transaction() as tx:
            for source in cfg.watch.sources:
                _healthy(tx, source.id)
        counts[count] = _statements(store, cfg)
        store.close()
    assert counts[3] == counts[40] and counts[3] > 0, counts


def test_one_failing_source_adds_its_own_reads_and_no_source_adds_more_for_it(tmp_path):
    counts = {}
    for count in (3, 30):
        _ws, cfg, store = _make(tmp_path / f"n{count}", _sources(count))
        with store.transaction() as tx:
            for source in cfg.watch.sources[:-1]:
                _healthy(tx, source.id)
            _odd(tx, cfg.watch.sources[-1].id, 0)
        counts[count] = _statements(store, cfg)
        store.close()
    assert counts[3] == counts[30], counts
