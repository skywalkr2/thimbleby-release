"""Deterministic long-use workspaces: fresh, mature (twelve months of use) and twice mature.

A workspace is made the way a person's is (`init_workspace`, no template), then filled in one transaction: one record of
each kind goes through the store's own write path (so it is validated and logged), and the rest are validated copies of
it written in bulk inserts, the way `tests/test_scale_messages.py` writes its messages. A record written in bulk has
one ledger row naming its first field; the hot records' histories, written one row per change, make the ledger the exact
count the size names. The same seed gives the same counts, ids and texts every time.

    uv run python -m tools.perf.seed mature /path/to/new-folder
"""

from __future__ import annotations

import hashlib
import json
import random
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from api.app import create_app
from engine import add_todo
from engine.storage import WriteContext
from engine.storage.store import _validate, dumps
from engine.workspace import Workspace, init_workspace
from tests.free_space import refuse_when_low

SEED = 1050
_CTX = WriteContext(actor="pm", trust="trusted", op="perf.seed")
_BULK = "perf.seed"


@dataclass(frozen=True)
class Size:
    """What a workspace holds. `mail` items are each a saved input, its snapshot and a request; `finished` of them are
    done and have a run, the rest are the backlog. `reads` are the reads of the sources that found them, the first
    source's the most. Every count is exact."""

    name: str
    months: int = 12
    mail: int = 0
    finished: int = 0
    sources: int = 0
    control_sources: int = 8
    learnings: int = 0
    retired: int = 0
    facts: int = 0
    people: int = 0
    changesets: int = 0
    peak_day_changes: int = 0
    open_todos: int = 0
    hot_records: int = 0
    reads: int = 0
    ledger: int = 0


SIZES: dict[str, Size] = {
    "fresh": Size("fresh"),
    "mature": Size(
        "mature",
        mail=35_000,
        finished=30_000,
        sources=1_603,
        learnings=2_000,
        retired=300,
        facts=10_000,
        people=1_000,
        changesets=10_000,
        peak_day_changes=1_500,
        open_todos=300,
        hot_records=20,
        reads=10_000,
        ledger=200_000,
    ),
    "mature2x": Size(
        "mature2x",
        mail=70_000,
        finished=60_000,
        sources=3_206,
        learnings=4_000,
        retired=600,
        facts=20_000,
        people=2_000,
        changesets=20_000,
        peak_day_changes=3_000,
        open_todos=600,
        hot_records=40,
        reads=20_000,
        ledger=400_000,
    ),
    # A normal day's workspaces (S-1205): no backlog, every message handled. `year` holds what `mature` holds but with
    # nothing queued; `new` is a few weeks of use with the counts of `small`.
    "year": Size(
        "year",
        mail=35_000,
        finished=35_000,
        sources=1_603,
        learnings=2_000,
        retired=300,
        facts=10_000,
        people=1_000,
        changesets=10_000,
        peak_day_changes=1_500,
        open_todos=300,
        hot_records=20,
        reads=10_000,
        ledger=200_000,
    ),
    "new": Size(
        "new",
        months=1,
        mail=120,
        finished=120,
        sources=12,
        control_sources=3,
        learnings=20,
        retired=4,
        facts=40,
        people=15,
        changesets=30,
        peak_day_changes=6,
        open_todos=5,
        hot_records=3,
        reads=40,
        ledger=1_500,
    ),
    # A size for the test that checks the counts: the same shape in seconds.
    "small": Size(
        "small",
        mail=120,
        finished=100,
        sources=12,
        control_sources=3,
        learnings=20,
        retired=4,
        facts=40,
        people=15,
        changesets=30,
        peak_day_changes=6,
        open_todos=5,
        hot_records=3,
        reads=40,
        ledger=1_500,
    ),
}

_WORDS = [
    "harbor",
    "lantern",
    "ledger",
    "orchard",
    "copper",
    "kettle",
    "meadow",
    "quarry",
    "timber",
    "velvet",
    "saffron",
    "anchor",
    "willow",
    "marble",
    "garnet",
    "thistle",
    "cobalt",
    "juniper",
    "pewter",
    "maple",
    "ember",
    "fjord",
    "cinder",
    "bramble",
    "tallow",
    "granite",
    "mosaic",
    "wicker",
    "sorrel",
    "nectar",
    "parcel",
    "invoice",
    "schedule",
    "proof",
    "printer",
    "shipment",
    "deposit",
    "quarter",
    "budget",
    "sample",
    "review",
    "approval",
    "draft",
    "revision",
    "contract",
    "delivery",
    "pallet",
    "booking",
    "venue",
    "catering",
    "badge",
    "rehearsal",
    "itinerary",
    "estimate",
    "warranty",
    "renewal",
    "deadline",
    "agenda",
    "minutes",
    "handover",
    "checklist",
    "supplier",
    "courier",
    "forecast",
    "stock",
    "reprint",
    "layout",
    "caption",
    "cover",
    "spine",
]
_FIRST = [
    "Avery",
    "Blake",
    "Cameron",
    "Dana",
    "Ellis",
    "Finley",
    "Gray",
    "Harper",
    "Indigo",
    "Jules",
    "Kendall",
    "Lane",
    "Morgan",
    "Noel",
    "Oakley",
    "Parker",
]
_LAST = [
    "Ashby",
    "Bellamy",
    "Carver",
    "Dunmore",
    "Ellery",
    "Fairchild",
    "Garrick",
    "Holloway",
    "Ingram",
    "Jessop",
    "Kinsley",
    "Lowell",
    "Marsden",
]
_SIGNATURE = (
    "\n\n--\nThe Example Press team\nexample.com | Tel 555-0100\nThis message and any files are for the person "
    "named above."
)


def _sentence(rng: random.Random, low: int = 6, high: int = 14) -> str:
    words = [rng.choice(_WORDS) for _ in range(rng.randint(low, high))]
    return words[0].capitalize() + " " + " ".join(words[1:]) + "."


def _mail_text(rng: random.Random, number: int, quoted: str | None) -> tuple[str, str]:
    title = f"Re: {rng.choice(_WORDS)} {rng.choice(_WORDS)} {number}"
    body = " ".join(_sentence(rng) for _ in range(rng.randint(3, 9)))
    text = f"Subject: {title}\n\n{body}"
    if quoted:
        text += "\n\n> " + quoted.replace("\n", "\n> ")
    return title, text + _SIGNATURE


@dataclass
class Report:
    size: str
    path: Path
    anchor: str
    counts: dict[str, int]
    seconds: float = 0.0


def counts_of(store) -> dict[str, int]:
    """The rows the workspace holds, by record kind, and the ledger."""
    view = store.read()
    out = {
        row["kind"]: row["n"]
        for row in view.sql("SELECT kind, COUNT(*) AS n FROM records WHERE deleted=0 GROUP BY kind").fetchall()
    }
    out["ledger"] = view.sql("SELECT COUNT(*) AS n FROM ledger").fetchone()["n"]
    return out


class _Ids:
    """Hands out the ids of a kind past the ones the store already has, and writes the sequence back at the end."""

    def __init__(self, tx) -> None:
        self.tx = tx
        self.next: dict[str, int] = {}

    def block(self, kind: str, count: int) -> list[str]:
        if kind not in self.next:
            row = self.tx._c.execute("SELECT next FROM sequences WHERE kind=?", (kind,)).fetchone()
            self.next[kind] = row["next"] if row else 1
        prefix = self.tx.models[kind].prefix
        first = self.next[kind]
        self.next[kind] += count
        return [f"{prefix}-{n}" for n in range(first, first + count)]

    def save(self) -> None:
        for kind, value in self.next.items():
            self.tx._c.execute(
                "INSERT INTO sequences(kind, next) VALUES(?, ?) ON CONFLICT(kind) DO UPDATE SET next=excluded.next",
                (kind, value),
            )


class _Bulk:
    """Rows to insert, per table, checked against the record models first."""

    def __init__(self, tx) -> None:
        self.tx = tx
        self.records: list[tuple[str, str, str]] = []
        self.ledger: list[tuple] = []

    def add(self, kind: str, data: dict[str, Any], at: str, field: str) -> None:
        clean = _validate(self.tx.models[kind], data)
        self.records.append((kind, clean["id"], dumps(clean)))
        self.ledger.append((at, _BULK, kind, clean["id"], field, dumps(clean[field])))

    def flush(self) -> None:
        c = self.tx._c
        c.executemany("INSERT INTO records(kind, id, version, deleted, data) VALUES(?, ?, 1, 0, ?)", self.records)
        c.executemany(
            "INSERT INTO ledger(at, op, kind, record_id, version, field, after, actor, trust) "
            "VALUES(?,?,?,?,1,?,?,'pm','trusted')",
            self.ledger,
        )
        self.records, self.ledger = [], []


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def seed_workspace(
    path: Path, size: str | Size = "mature", *, anchor: datetime | None = None, seed: int = SEED
) -> Report:
    """Make the workspace at `path` (a new folder) with what `size` names, ending at `anchor` (now by default)."""
    import time

    started = time.perf_counter()
    spec = SIZES[size] if isinstance(size, str) else size
    anchor = (anchor or datetime.now(UTC)).replace(microsecond=0)
    rng = random.Random(seed)
    ws = init_workspace(Path(path), you="Avery Lane", git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    app = create_app(ws, cfg, "perf-seed", ui_dist=Path(path) / "no-ui")
    store = app.state.store
    try:
        if spec.mail or spec.people:
            business = _fill(ws, cfg, store, spec, anchor, rng)
            _write_sources(ws, spec, rng)
            _write_sides(ws, business)
        report = Report(spec.name, Path(path), _iso(anchor), counts_of(store))
    finally:
        store.close()
    report.seconds = round(time.perf_counter() - started, 1)
    (Path(path) / "seed-report.json").write_text(
        json.dumps({"size": spec.name, "anchor": report.anchor, "seed": seed, "counts": report.counts}, indent=1),
        encoding="utf-8",
    )
    return report


def source_ids(count: int) -> list[str]:
    return [f"feed-{n:04d}" for n in range(1, count + 1)]


def _write_sources(ws: Workspace, spec: Size, rng: random.Random) -> None:
    """The watch settings with `sources` places to read (and, beside it, the normal count the control run uses)."""
    path = ws.config_dir / "watch.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}

    def entries(count: int) -> list[dict]:
        return [
            {
                "id": sid,
                "connector": "folder",
                "label": f"Folder {sid[-4:]}",
                "every_minutes": 30,
                "settings": {"path": f"inbox/{sid}", "patterns": ["*.txt"]},
            }
            for sid in source_ids(count)
        ]

    path.with_name("watch.normal.yaml.off").write_text(
        yaml.safe_dump({**document, "sources": entries(spec.control_sources)}, sort_keys=False), encoding="utf-8"
    )
    path.write_text(yaml.safe_dump({**document, "sources": entries(spec.sources)}, sort_keys=False), encoding="utf-8")
    # Each folder is there, and empty: one that is missing fails its reads, and Today would name every one of them.
    for sid in source_ids(max(spec.sources, spec.control_sources)):
        (ws.root / "inbox" / sid).mkdir(parents=True, exist_ok=True)


def _write_sides(ws: Workspace, projects: list[str]) -> None:
    """Register the business projects as sides of the person's work (the settings, not a record, say what a side is)."""
    path = ws.config_dir / "workspace.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    document.setdefault("project", {})["sides"] = [{"project": p, "kind": "business"} for p in projects]
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def _fill(ws: Workspace, cfg, store, spec: Size, anchor: datetime, rng: random.Random) -> list[str]:
    sides = ["PRJ-1"]  # the Personal project every new workspace has
    with store.transaction(notify=False) as tx:
        for name in ("Harbor Works", "Orchard Press", "Cobalt Studio"):
            sides.append(tx.create("project", {"name": name}, _CTX).id)
    # One real action and its change, to copy the shape of every later one.
    todo, made = add_todo.add(store, cfg, text="Send the sample", when=None, owners=["PER-1"], project=sides[1])
    with store.transaction(notify=False) as tx:
        ids = _Ids(tx)
        bulk = _Bulk(tx)
        proto_action = tx.get("action", todo.id).data if hasattr(todo, "id") else tx.get("action", todo).data
        proto_cs = tx.get("changeset", made[0] if isinstance(made[0], str) else made[0].id).data
        _people(bulk, ids, spec, sides, anchor, rng)
        lesson_ids = _knowledge(bulk, ids, spec, sides, anchor, rng)
        _facts(bulk, ids, spec, sides, anchor, rng)
        _mail(ws, bulk, ids, spec, sides, anchor, rng, lesson_ids, proto_action, proto_cs)
        _reads(bulk, ids, spec, anchor)
        bulk.flush()
        ids.save()
        _hot(tx, spec, anchor)
    return sides[1:]


def _people(bulk: _Bulk, ids: _Ids, spec: Size, sides: list[str], anchor: datetime, rng: random.Random) -> None:
    for pid in ids.block("person", spec.people - 1):
        count = 1 if rng.random() < 0.6 else (2 if rng.random() < 0.75 else 3)
        chosen = rng.sample(sides, count)
        name = f"{rng.choice(_FIRST)} {rng.choice(_LAST)} {pid.split('-')[1]}"
        data = {
            "id": pid,
            "full_name": name,
            "sides": chosen,
            "memberships": [
                {"side": s, "why_they_matter": _sentence(rng, 5, 9), "stance": rng.choice(["alongside", "watch"])}
                for s in chosen
            ],
            "how_to_reach": {"email": [f"p{pid.split('-')[1]}@example.com"]},
        }
        bulk.add("person", data, _iso(anchor - timedelta(days=rng.randint(30, 360))), "full_name")


def _knowledge(bulk: _Bulk, ids: _Ids, spec: Size, sides: list[str], anchor: datetime, rng: random.Random) -> list[str]:
    block = ids.block("lesson", spec.learnings)
    for number, lid in enumerate(block):
        retired = number < spec.retired
        learned = anchor - timedelta(days=rng.randint(1, 360))
        data = {
            "id": lid,
            "text": _sentence(rng, 10, 24),
            "origin": rng.choice(["person", "input", "assistant"]),
            "learned_at": _iso(learned),
            "status": "retired" if retired else "active",
            "kept_by": "PER-1",
            "kept_at": _iso(learned),
            "activated": "correction",
            "applies_to": {"scope": "workspace"}
            if number % 4
            else {"scope": "projects", "projects": [rng.choice(sides)]},
        }
        bulk.add("lesson", data, _iso(learned), "text")
    return [x for number, x in enumerate(block) if number >= spec.retired]


def _facts(bulk: _Bulk, ids: _Ids, spec: Size, sides: list[str], anchor: datetime, rng: random.Random) -> None:
    for fid in ids.block("fact", spec.facts):
        at = anchor - timedelta(days=rng.randint(1, 360))
        data = {
            "id": fid,
            "text": _sentence(rng, 8, 20),
            "project": rng.choice(sides),
            "key": rng.random() < 0.05,
            "as_of": at.date().isoformat(),
        }
        bulk.add("fact", data, _iso(at), "text")


def _mail(
    ws: Workspace,
    bulk: _Bulk,
    ids: _Ids,
    spec: Size,
    sides: list[str],
    anchor: datetime,
    rng: random.Random,
    lessons: list[str],
    proto_action: dict,
    proto_cs: dict,
) -> None:
    if not spec.mail:
        return
    ws.sources_dir.mkdir(parents=True, exist_ok=True)
    src = ids.block("source", spec.mail)
    snap = ids.block("snapshot", spec.mail)
    req = ids.block("request", spec.mail)
    run = ids.block("run", spec.finished)
    cs = ids.block("changeset", spec.changesets)
    act = ids.block("action", spec.changesets)
    feeds = source_ids(max(spec.sources, 1))
    span = timedelta(days=30 * spec.months)
    step = span / spec.mail
    every = max(spec.finished // max(spec.changesets, 1), 1)
    handled_with_change = [n for n in range(spec.finished) if n % every == 0][: spec.changesets]
    change_of = {n: i for i, n in enumerate(handled_with_change)}
    peak_from = len(handled_with_change) - spec.peak_day_changes
    last_text = None
    for n in range(spec.mail):
        when = anchor - span + step * (n + 1)
        title, text = _mail_text(rng, n, last_text if n % 5 == 0 else None)
        last_text = text.split("\n\n")[1] if "\n\n" in text else text
        digest = hashlib.sha256(text.encode()).hexdigest()
        (ws.sources_dir / f"{digest}.txt").write_text(text, encoding="utf-8")
        feed = feeds[int(rng.paretovariate(1.2)) % len(feeds)] if n % 7 else feeds[0]
        key = f"message-{n}"
        finished = n < spec.finished
        in_peak = False
        if finished and n in change_of and change_of[n] >= peak_from >= 0:
            when = anchor - timedelta(minutes=rng.randint(1, 600))
            in_peak = True
        stamp = _iso(when)
        bulk.add(
            "source",
            {
                "id": src[n],
                "received_at": stamp,
                "kind": "watched:mailbox",
                "title": title,
                "content_hash": digest,
                "trust": "untrusted",
                "watched": {"source": feed, "key": key, "change": "new", "author": f"sender{n % 400}@example.com"},
            },
            stamp,
            "title",
        )
        bulk.add(
            "snapshot",
            {
                "id": snap[n],
                "source": feed,
                "key": key,
                "title": title,
                "content_hash": digest,
                "seen_at": stamp,
                "message": {
                    "sender": f"sender{n % 400}@example.com",
                    "received": stamp,
                    "unread": False,
                    "participants": [f"sender{n % 400}@example.com"],
                    "message_id": f"<m{n}@example.com>",
                },
            },
            stamp,
            "key",
        )
        request: dict[str, Any] = {
            "id": req[n],
            "task": "notes",
            "origin": "input",
            "state": "done" if finished else "queued",
            "created_at": stamp,
            "source": src[n],
            "intake": src[n],
        }
        if not finished:
            request["waiting"] = "Waiting for its turn"
        if finished:
            given = rng.sample(lessons, min(len(lessons), rng.randint(3, 12))) if lessons else []
            left_out = rng.sample(lessons, min(len(lessons), rng.randint(0, 40))) if lessons else []
            bulk.add(
                "run",
                {
                    "id": run[n],
                    "request": req[n],
                    "task": "notes",
                    "provider": "stand-in",
                    "model": "stand-in-model",
                    "tier": "fast",
                    "input_chars": len(text) + 6000,
                    "output_chars": rng.randint(200, 1200),
                    "input_tokens": 1800 + len(text) // 4,
                    "output_tokens": rng.randint(60, 300),
                    "seconds": round(rng.uniform(0.4, 3.0), 2),
                    "outcome": "ok",
                    "started_at": stamp,
                    "knowledge": {"given": given, "left_out_by_scope": left_out, "stable_chars": 4000},
                },
                stamp,
                "outcome",
            )
            if n in change_of:
                i = change_of[n]
                action = {**proto_action, "id": act[i], "text": f"Send the sample {i}", "project": rng.choice(sides)}
                if i >= spec.open_todos:
                    action["status"] = "done"
                action["due"] = (when + timedelta(days=rng.randint(-20, 30))).date().isoformat()
                bulk.add("action", action, stamp, "text")
                ops = json.loads(json.dumps(proto_cs["ops"]))
                for op in ops:
                    op["records"] = [{"id": act[i], "kind": "action"}]
                    op["op"]["text"] = action["text"]
                bulk.add(
                    "changeset",
                    {
                        **proto_cs,
                        "id": cs[i],
                        "request": req[n],
                        "run": run[n],
                        "created_at": stamp,
                        "summary": f"Added a to-do: {action['text']}",
                        "ops": ops,
                        "trust": "untrusted",
                        "reviewed": True,
                        "reviewed_by": "app",
                    },
                    stamp,
                    "summary",
                )
                request["changeset"] = cs[i]
        _ = in_peak
        bulk.add("request", request, stamp, "state")
        if (n + 1) % 5000 == 0:
            bulk.flush()


def _reads(bulk: _Bulk, ids: _Ids, spec: Size, anchor: datetime) -> None:
    """The reads of the sources over the time the workspace covers: half of them the first source's (a mailbox read
    every few minutes), the rest spread over all."""
    feeds = source_ids(max(spec.sources, 1))
    step = timedelta(days=30 * spec.months) / max(spec.reads, 1)
    for n, rid in enumerate(ids.block("watch_run", spec.reads)):
        at = _iso(anchor - step * (spec.reads - n))
        feed = feeds[0] if n % 2 == 0 else feeds[(n // 2) % len(feeds)]
        data = {"id": rid, "source": feed, "started_at": at, "seconds": 0.4, "outcome": "ok", "new": int(n % 3 == 0)}
        bulk.add("watch_run", data, at, "outcome")


def grow_queue(store: Any, count: int, source: str = "feed-0001") -> list[str]:
    """Add `count` messages of one source to the line of waiting work, as a mailbox does that is read faster than the
    assistant works: each a saved input, its snapshot and a queued request held for no go. Returns the requests."""
    at = _iso(datetime.now(UTC))
    with store.transaction(notify=False) as tx:
        ids = _Ids(tx)
        bulk = _Bulk(tx)
        blocks = [ids.block(kind, count) for kind in ("source", "snapshot", "request")]
        for sid, nid, rid in zip(*blocks, strict=True):
            key, digest = f"queued-{sid}", hashlib.sha256(sid.encode()).hexdigest()
            message = {"sender": "sender1@example.com", "received": at, "message_id": f"<{key}@example.com>"}
            watched = {"source": source, "key": key, "change": "new", "author": "sender1@example.com"}
            saved = {"id": sid, "received_at": at, "kind": "watched:mailbox", "title": key, "content_hash": digest}
            bulk.add("source", {**saved, "trust": "untrusted", "watched": watched}, at, "title")
            seen = {"id": nid, "source": source, "key": key, "title": key, "content_hash": digest, "seen_at": at}
            bulk.add("snapshot", {**seen, "message": message}, at, "key")
            asked = {"id": rid, "task": "notes", "origin": "input", "state": "queued", "created_at": at, "source": sid}
            bulk.add("request", {**asked, "intake": source, "waiting": "Waiting for its turn"}, at, "state")
        bulk.flush()
        ids.save()
    return blocks[2]


def _hot(tx, spec: Size, anchor: datetime) -> None:
    """Deep histories on a few records, one ledger row per change, sized so the ledger is exactly `spec.ledger` rows."""
    have = tx._c.execute("SELECT COUNT(*) FROM ledger").fetchone()[0]
    if not spec.hot_records:
        return
    missing = spec.ledger - have
    if missing < spec.hot_records:
        raise ValueError(f"{spec.name}: the ledger already holds {have} rows, the size asks for {spec.ledger}")
    hot_ids = [
        row["id"]
        for row in tx._c.execute(
            "SELECT id FROM records WHERE kind='action' AND deleted=0 AND json_extract(data,'$.status')='open' "
            "ORDER BY id LIMIT ?",
            (spec.hot_records,),
        )
    ]
    each, extra = divmod(missing, len(hot_ids))
    rows: list[tuple] = []
    for number, hid in enumerate(hot_ids):
        depth = each + (extra if number == len(hot_ids) - 1 else 0)
        row = tx._c.execute("SELECT version, data FROM records WHERE kind='action' AND id=?", (hid,)).fetchone()
        data, version = json.loads(row["data"]), row["version"]
        before = data["text"]
        for revision in range(depth):
            version += 1
            after = f"Hot item {number}, revision {revision}"
            moment = _iso(anchor - timedelta(minutes=(depth - revision) * 7))
            rows.append((moment, _BULK, "action", hid, version, "text", dumps(before), dumps(after)))
            before = after
        data["text"] = before
        tx._c.execute("UPDATE records SET version=?, data=? WHERE kind='action' AND id=?", (version, dumps(data), hid))
    tx._c.executemany(
        "INSERT INTO ledger(at, op, kind, record_id, version, field, before, after, actor, trust) "
        "VALUES(?,?,?,?,?,?,?,?,'pm','trusted')",
        rows,
    )


if __name__ == "__main__":
    refuse_when_low("Making the workspace")
    if len(sys.argv) != 3 or sys.argv[1] not in SIZES:
        raise SystemExit(f"usage: python -m tools.perf.seed {{{'|'.join(SIZES)}}} <new folder>")
    done = seed_workspace(Path(sys.argv[2]), sys.argv[1])
    print(
        json.dumps({"size": done.size, "anchor": done.anchor, "seconds": done.seconds, "counts": done.counts}, indent=1)
    )
