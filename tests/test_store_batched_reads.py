"""The store's heaviest reads fetch their rows in batches (S-1203): the same rows, order and value types as a plain
`execute(...).fetchall()`, and a whole-kind read beside a busy Python thread stays near its time alone."""

from __future__ import annotations

import json
import sqlite3
import threading
import time

import pytest

from engine.records import REGISTRY
from engine.storage import store as store_module
from engine.storage.db import SCHEMA
from engine.storage.store import _kind_rows, _rows

ODD_TEXT = [
    "quote \" and ' mixed",
    "back\\slash \\n not a newline \\u0041",
    "line\nbreak\r\nand\ttab",
    "control \x01\x02\x1f chars",
    "emoji \U0001f600 and \u4e2d\u6587 and \u0627\u0644\u0639\u0631\u0628\u064a\u0629",
    '{"looks": "like json", "n": [1, 2.5, null]}',
    '["r", "1.5"]',
    "",
    "   ",
    "nul \x00 inside",
]


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    yield c
    c.close()


def add_record(conn, kind, n, data, deleted=0):
    conn.execute(
        "INSERT INTO records (kind, id, version, deleted, data) VALUES (?, ?, ?, ?, ?)",
        (kind, f"{kind[:3].upper()}-{n}", n, deleted, json.dumps(data)),
    )


def add_ledger(conn, kind, n, before, after, evidence):
    conn.execute(
        "INSERT INTO ledger (at, changeset, request, op, kind, record_id, version, field, before, after, actor, trust,"
        " evidence) VALUES (?, ?, ?, 'op', ?, ?, ?, 'f', ?, ?, 'pm', 'trusted', ?)",
        ("2026-01-01T00:00:00Z", None if n % 2 else f"CS-{n}", None, kind, f"R-{n}", n, before, after, evidence),
    )


def same(conn, sql, args=()):
    old = conn.execute(sql, args).fetchall()
    new = _rows(conn, sql, args)
    assert len(new) == len(old)
    for a, b in zip(old, new, strict=True):
        assert isinstance(b, sqlite3.Row)
        assert list(a.keys()) == list(b.keys())
        assert tuple(a) == tuple(b)
        assert [type(x) for x in a] == [type(x) for x in b]
        assert dict(a) == dict(b)
        for key in list(a.keys()):
            assert a[key] == b[key] and type(a[key]) is type(b[key])
    return new


@pytest.mark.parametrize("kind", [*sorted(REGISTRY), "addon/thing"])
def test_a_whole_kind_comes_back_as_the_plain_read_gave_it(conn, kind):
    for n in range(1, 8):
        add_record(
            conn, kind, n, {"title": ODD_TEXT[n % len(ODD_TEXT)], "n": n, "tags": ["a", "b"]}, deleted=n % 3 == 0
        )
    add_record(conn, "other", 1, {"x": 1})
    rows = same(conn, "SELECT * FROM records WHERE kind=?", (kind,))
    assert len(rows) == 7
    assert all(isinstance(r["data"], str) for r in rows)


def test_an_empty_kind_gives_no_rows(conn):
    assert same(conn, "SELECT * FROM records WHERE kind=?", ("nothing",)) == []


@pytest.mark.parametrize("count", [1, 499, 500, 501, 1000, 1203])
def test_batch_edges_keep_every_row_in_order(conn, count):
    for n in range(1, count + 1):
        add_record(conn, "action", n, {"n": n})
    rows = same(conn, "SELECT * FROM records WHERE kind=?", ("action",))
    assert len(rows) == count


def test_unusual_text_comes_back_as_the_same_text(conn):
    for n, text in enumerate(ODD_TEXT, 1):
        add_record(conn, "note", n, {"text": text})
        add_ledger(conn, "note", n, json.dumps(text), json.dumps({"text": text}), json.dumps({"quote": text}))
    same(conn, "SELECT * FROM records WHERE kind=?", ("note",))
    rows = same(conn, "SELECT * FROM ledger WHERE kind=? ORDER BY seq", ("note",))
    assert all(isinstance(r["after"], str) for r in rows)
    assert rows[0]["changeset"] == "CS-" + "2" or rows[0]["changeset"] is None


def test_the_ledger_keeps_nulls_and_text_that_holds_json(conn):
    add_ledger(conn, "note", 1, None, None, None)
    add_ledger(conn, "note", 2, "[1,2]", '{"a":1}', '{"q":"x"}')
    rows = same(conn, "SELECT * FROM ledger WHERE kind=? ORDER BY seq", ("note",))
    assert rows[0]["before"] is None and rows[1]["before"] == "[1,2]"


def _writes_whole(conn, number):
    """Whether this SQLite writes the number to 17 digits without rounding it; some round very large ones."""
    return float(conn.execute("SELECT printf('%!.17g', ?)", (number,)).fetchone()[0]) == number


def test_projected_json_values_keep_their_types(conn):
    # Every number a screen could hold must come back exactly; only a version that rounds 1e300 itself is let off it.
    assert all(_writes_whole(conn, number) for number in (2.5, 0.1, 1234567.89, 1e15))
    values = [
        {"v": {"a": [1, 2], "b": "x"}},
        {"v": [1, "two", None]},
        {"v": 2.5},
        {"v": 0.1},
        {"v": 1e300 if _writes_whole(conn, 1e300) else 1e15},
        {"v": 9007199254740993},
        {"v": 9223372036854775807},
        {"v": 4611686018427387903},
        {"v": True},
        {"v": False},
        {"v": "text"},
        {"v": '{"in": "string"}'},
        {"v": None},
        {"other": 1},
    ]
    for n, data in enumerate(values, 1):
        add_record(conn, "request", n, data)
    sql = "SELECT id, json_extract(data, '$.v'), json_type(data, '$.v') FROM records WHERE kind=?"
    rows = sorted(same(conn, sql, ("request",)), key=lambda r: int(r[0].split("-")[1]))
    assert rows[2][1] == 2.5 and isinstance(rows[2][1], float)
    assert rows[5][1] == 9007199254740993 and isinstance(rows[5][1], int)
    assert isinstance(rows[0][1], str)  # an object is text for the caller to parse, as the plain read gives it


def test_indexed_by_and_order_stay_inside_the_wrapped_read(conn):
    conn.execute("CREATE INDEX changeset_run ON records (json_extract(data, '$.run')) WHERE kind = 'changeset'")
    for n in range(1, 30):
        add_record(conn, "changeset", n, {"run": f"RUN-{30 - n}"})
    same(
        conn,
        "SELECT id, json_extract(data, '$.run') AS run FROM records INDEXED BY changeset_run"
        " WHERE kind = 'changeset' AND deleted = 0",
    )


def test_a_blob_is_read_row_by_row(conn):
    conn.execute("CREATE TABLE t (a, b)")
    conn.execute("INSERT INTO t VALUES (?, ?)", (b"\x00\x01", 1))
    conn.execute("INSERT INTO t VALUES (?, ?)", (None, 2))
    before = store_module.read_fallbacks()["rows"]
    same(conn, "SELECT a, b FROM t ORDER BY b")
    assert store_module.read_fallbacks()["rows"] == before + 1


def test_a_view_over_the_store_lists_what_a_plain_read_does(store):
    ctx = store_module.WriteContext("pm", "trusted", "test")
    with store.transaction() as tx:
        for n in range(12):
            tx.create("person", {"full_name": f"{n} " + ODD_TEXT[n % len(ODD_TEXT)] + f" {n}"}, ctx)
        gone = tx.create("person", {"full_name": "gone"}, ctx)
        tx.delete("person", gone.id, ctx, read_version=gone.version)
    tx = store.read()
    live = tx.list("person")
    assert len(live) == 12
    assert [p.data["full_name"] for p in live] == [f"{n} " + ODD_TEXT[n % len(ODD_TEXT)] + f" {n}" for n in range(12)]
    assert tx.list("person", include_deleted=True)[-1].deleted
    assert tx.list("action") == []
    assert len(tx.ledger()) >= 13


def test_a_whole_kind_read_beside_a_busy_thread_stays_near_its_time_alone(conn):
    for n in range(1, 4001):
        add_record(conn, "action", n, {"title": f"item {n}", "n": n})
    sql = "SELECT * FROM records WHERE kind=?"
    _rows(conn, sql, ("action",))
    start = time.perf_counter()
    _rows(conn, sql, ("action",))
    alone = max(time.perf_counter() - start, 0.002)

    stop = threading.Event()
    spinner = threading.Thread(target=lambda: [None for _ in iter(stop.is_set, True)], daemon=True)
    spinner.start()
    took = []
    try:
        for _ in range(3):  # a read that gives way row by row is slow every time; a busy computer isn't
            start = time.perf_counter()
            _rows(conn, sql, ("action",))
            took.append(time.perf_counter() - start)
    finally:
        stop.set()
        spinner.join()
    assert min(took) <= 20 * alone + 0.1


def test_the_grouped_and_listed_reads_of_the_store_give_what_the_plain_reads_give(store):
    ctx = store_module.WriteContext("pm", "trusted", "test")
    with store.transaction() as tx:
        for n in range(5):
            p = tx.create("person", {"full_name": f"P{n}"}, ctx)
            tx.update("person", p.id, {"full_name": f"Q{n}"}, ctx, read_version=p.version)
    view = store.read()
    conn = store._conn
    assert view.creators("person") == {
        r["record_id"]: (r["actor"], str(r["at"]))
        for r in conn.execute(
            "SELECT record_id, actor, at FROM ledger WHERE kind=? AND seq IN "
            "(SELECT MIN(seq) FROM ledger WHERE kind=? GROUP BY record_id)",
            ("person", "person"),
        )
    }
    assert view.last_changes("person") == {
        r["record_id"]: str(r["at"])
        for r in conn.execute(
            "SELECT record_id, MAX(at) AS at FROM ledger WHERE kind=? GROUP BY record_id", ("person",)
        )
    }
    assert len(view.creations("person")) == 5
    assert view.ids_with_run() == []


def test_a_joined_whole_kind_read_beside_a_busy_thread_stays_near_its_time_alone(conn):
    for n in range(1, 4001):
        add_record(conn, "action", n, {"title": f"item {n}", "n": n})
    _kind_rows(conn, "action")
    start = time.perf_counter()
    _kind_rows(conn, "action")
    alone = max(time.perf_counter() - start, 0.002)

    stop = threading.Event()
    spinner = threading.Thread(target=lambda: [None for _ in iter(stop.is_set, True)], daemon=True)
    spinner.start()
    took = []
    try:
        for _ in range(3):  # a read that gives way row by row is slow every time; a busy computer isn't
            start = time.perf_counter()
            _kind_rows(conn, "action")
            took.append(time.perf_counter() - start)
    finally:
        stop.set()
        spinner.join()
    assert min(took) <= 20 * alone + 0.1


def same_kind(conn, kind):
    old = conn.execute("SELECT * FROM records WHERE kind=?", (kind,)).fetchall()
    new = _kind_rows(conn, kind)
    assert [tuple(r) for r in old] == [tuple(r) for r in new]
    assert [[type(x) for x in r] for r in old] == [[type(x) for x in r] for r in new]
    assert [dict(r) for r in old] == [dict(r) for r in new]
    return new


@pytest.mark.parametrize("kind", [*sorted(REGISTRY), "addon/thing"])
def test_joined_whole_kind_read_matches_the_plain_read_for_every_kind(conn, kind):
    for n in range(1, 9):
        add_record(conn, kind, n, {"title": ODD_TEXT[n % len(ODD_TEXT)], "n": n}, deleted=n % 3 == 0)
    add_record(conn, "other", 1, {"x": 1})
    assert len(same_kind(conn, kind)) == 8


def test_joined_read_of_an_empty_kind_and_of_batch_edges(conn, monkeypatch):
    monkeypatch.setattr(store_module, "_KIND_BATCH", 500)
    assert same_kind(conn, "nothing") == []
    for count in (1, 499, 500, 501, 1000, 1203):
        conn.execute("DELETE FROM records")
        for n in range(1, count + 1):
            add_record(conn, "action", n, {"n": n})
        assert len(same_kind(conn, "action")) == count


def test_joined_read_reads_a_batch_row_by_row_when_it_does_not_split_exactly(conn):
    for n in range(1, 6):
        add_record(conn, "action", n, {"n": n})
    # An id holding the control characters, and a kind of its own, are never mistaken for the joins.
    conn.execute("INSERT INTO records VALUES ('action', 'ACT-\x1f9', 9, 0, '{}')")
    conn.execute("INSERT INTO records VALUES ('action', 'ACT-\x1e10', 10, 1, '{\"a\": 1}')")
    rows = same_kind(conn, "action")
    assert {r["id"] for r in rows} >= {"ACT-\x1f9", "ACT-\x1e10"}


def test_a_batch_that_goes_back_to_row_by_row_is_counted_and_the_first_is_logged(conn, caplog, monkeypatch):
    monkeypatch.setattr(store_module, "_FALLBACKS", {"rows": 0, "joined": 0})
    for n in range(1, 4):
        add_record(conn, "action", n, {"n": n})
    conn.execute("INSERT INTO records VALUES ('action', 'ACT-\x1e9', 9, 0, '{}')")
    with caplog.at_level("WARNING", logger=store_module.__name__):
        same_kind(conn, "action")
        same_kind(conn, "action")
    assert store_module.read_fallbacks() == {"rows": 0, "joined": 2}
    assert len([r for r in caplog.records if "row by row" in r.getMessage()]) == 1


def test_a_traced_whole_kind_read_is_recognized_in_every_form_the_store_reads_it(conn, monkeypatch):
    monkeypatch.setattr(store_module, "_KIND_BATCH", 500)
    for n in range(1, 1203):
        add_record(conn, "source", n, {"n": n})
    seen: list[str] = []
    conn.set_trace_callback(seen.append)
    try:
        _kind_rows(conn, "source")
        conn.execute("SELECT * FROM records WHERE kind='source'").fetchall()
        conn.execute("SELECT * FROM records WHERE kind='source' AND id='SRC-1'").fetchall()
        conn.execute("SELECT COUNT(*) FROM records WHERE kind='source'").fetchall()
    finally:
        conn.set_trace_callback(None)
    kinds = [store_module.whole_kind_read(s) for s in seen if s.strip().upper() not in ("BEGIN", "COMMIT")]
    # Three batches of the joined read, the plain read, and the two that read no kind whole (and the names lookup).
    assert kinds.count("source") == 4
    assert all(k in ("source", None) for k in kinds)


def test_joined_read_keeps_one_moment_while_a_write_lands_between_batches(tmp_path, monkeypatch):
    path = tmp_path / "w.db"
    reader = sqlite3.connect(path, isolation_level=None)
    reader.row_factory = sqlite3.Row
    reader.execute("PRAGMA journal_mode=WAL")
    reader.executescript(SCHEMA)
    monkeypatch.setattr(store_module, "_KIND_BATCH", 10)
    for n in range(1, 31):
        add_record(reader, "action", n, {"n": n})
    writer = sqlite3.connect(path, isolation_level=None)
    original = reader.execute
    seen = []

    class Spy:
        def __getattr__(self, name):
            return getattr(reader, name)

        def execute(self, sql, *a):
            if sql.startswith("SELECT group_concat") and not seen:
                seen.append(1)
                original("SELECT 1").fetchall()
            out = original(sql, *a)
            if len(seen) == 1:
                seen.append(2)
                writer.execute("INSERT INTO records VALUES ('action', 'ACT-99', 99, 0, '{}')")
            return out

    spy = Spy()
    rows = _kind_rows(spy, "action")
    assert len(rows) == 30 and "ACT-99" not in {r["id"] for r in rows}


def test_joined_read_keeps_a_record_whose_id_is_empty_text(conn):
    conn.execute("INSERT INTO records VALUES ('action', '', 1, 0, '{}')")
    for n in range(1, 4):
        add_record(conn, "action", n, {"n": n})
    rows = same_kind(conn, "action")
    assert [r["id"] for r in rows][0] == ""
    assert len(rows) == 4
