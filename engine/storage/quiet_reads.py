"""Reads of a watched source that found nothing new: kept here, beside the records and never in the ledger, because
nothing about the person's work changed. A run record is made for a read that found or changed something; the reads
after it that say the same are one row, moved along at each read, with the time of the last and what the connector keeps
between reads. A stretch with no read for longer than `UNBROKEN` begins a row of its own, so the rows say when the
source was being read and when it was not. A readable export leaves them out: a workspace made from one reads its
sources at once, from their last run record."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

#: Two reads no further apart than this belong to one unbroken stretch.
UNBROKEN = timedelta(hours=24)


def keep(tx: Any, source: str, run: str, at: datetime, facts: dict[str, Any], *, worked: bool) -> None:
    """Note a read at `at` that found the same as the source's run record `run`. `facts` is what this read has of its
    own (see `engine.watch`). What earlier runs' reads kept between reads is dropped once a later run read the source
    (`worked`); a read that found no network leaves it, since the next read starts from it."""
    last = tx.sql(
        "SELECT first_at, last_at FROM quiet_reads WHERE source=? AND run=? ORDER BY first_at DESC LIMIT 1",
        (source, run),
    ).fetchone()
    stamp, kept = at.isoformat(), json.dumps(facts, ensure_ascii=False, sort_keys=True)
    if last is not None and at - datetime.fromisoformat(last["last_at"]) <= UNBROKEN:
        tx.sql(
            "UPDATE quiet_reads SET last_at=?, facts=? WHERE source=? AND run=? AND first_at=?",
            (stamp, kept, source, run, last["first_at"]),
        )
        return
    if worked:
        tx.sql("UPDATE quiet_reads SET facts=NULL WHERE source=? AND facts IS NOT NULL", (source,))
    tx.sql(
        "INSERT OR REPLACE INTO quiet_reads(source, run, first_at, last_at, facts) VALUES(?,?,?,?,?)",
        (source, run, stamp, stamp, kept),
    )


def latest(view: Any, runs: list[tuple[str, str]]) -> dict[str, tuple[str, dict[str, Any]]]:
    """For each of these run records, as (source, run), that was followed by reads that found the same, the time of the
    last of them and what it had of its own (nothing once a later run took over). Runs of many sources are read
    together, in as few statements as one source's."""
    found: dict[str, tuple[str, dict[str, Any]]] = {}
    for start in range(0, len(runs), 400):
        some = runs[start : start + 400]
        sources = sorted({source for source, _ in some})
        sql = (
            "SELECT run, MAX(first_at), last_at, facts FROM quiet_reads"
            f" WHERE source IN ({','.join('?' for _ in sources)}) AND run IN ({','.join('?' for _ in some)})"
            " GROUP BY source, run"
        )
        for r in view.sql(sql, (*sources, *(run for _, run in some))).fetchall():
            found[r["run"]] = (r["last_at"], json.loads(r["facts"]) if r["facts"] else {})
    return found


def stretches(view: Any, source: str) -> list[tuple[str, datetime, datetime]]:
    """The unbroken stretches of a source's reads that found nothing new: the run record they follow, and when the
    first and the last of them were."""
    rows = view.sql("SELECT run, first_at, last_at FROM quiet_reads WHERE source=? ORDER BY first_at", (source,))
    return [
        (r["run"], datetime.fromisoformat(r["first_at"]), datetime.fromisoformat(r["last_at"])) for r in rows.fetchall()
    ]


def position(view: Any) -> str | None:
    """When the last such read of any source was: it moves with every one, as the ledger's position does with a
    write."""
    return view.sql("SELECT MAX(last_at) FROM quiet_reads").fetchone()[0]


def forget_facts(tx: Any) -> None:
    """Give up what every such read kept between reads (it may hold names); the times stay."""
    tx.sql("UPDATE quiet_reads SET facts=NULL WHERE facts IS NOT NULL")
