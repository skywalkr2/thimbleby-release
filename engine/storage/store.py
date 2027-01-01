"""The record store.

Every write happens in a transaction, states the record version it read, and writes one ledger entry per field it
changes in the same transaction. A write against an older version is merged field by field when the fields differ and
refused when the same field changed in between. Ids come from per-kind sequences and are never reused.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import sqlite3
import threading
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from engine.records import REGISTRY
from engine.storage import frozen
from engine.storage.db import (
    FLAGGED,
    HAVING,
    LATEST_BY,
    MADE_FROM,
    MADE_KINDS,
    MARKED,
    REFERRING,
    connect,
    having_condition,
    referring_condition,
)

log = logging.getLogger(__name__)

Trust = Literal["trusted", "untrusted"]
_ID = re.compile(r"^(?P<prefix>[A-Z]+)-(?P<n>[1-9][0-9]*)$")


#: The ops by which the person edits a record's fields on screen; an edit of a field the assistant set is a correction.
PERSON_EDIT_OPS = ("record.edit", "record.set", "event.set", "action.move")


class StoreError(Exception):
    """A write can't be made as asked. A failure the plugin API raises carries a stable `code` (the plugin guide's
    table of failure codes); callers and tests match the code, never the text, which keeps being reworded. A failure
    with no code has an empty one."""

    code: str = ""

    def __init__(self, *args: object, code: str | None = None) -> None:
        super().__init__(*args)
        if code is not None:
            self.code = code


#: What a person is told when what they acted on had changed since the screen read it (their own second press, or
#: another writer): plain words, never the record's id or fields. The API sends it with the `look-again` need.
CONFLICT_WORDS = "That changed since you last looked. It is up to date now, so look again and choose again."


class ConflictError(StoreError):
    """Another write changed the same field since this one read the record."""

    code = "conflict"

    def __init__(self, kind: str, record_id: str, fields: list[str]):
        self.kind, self.record_id, self.fields = kind, record_id, fields
        super().__init__(CONFLICT_WORDS)


class InvalidRecord(StoreError):
    """The record would not be valid for its kind."""

    code = "invalid_record"


@dataclass(frozen=True)
class Stored:
    """A record as read: its kind, id, current version (state it when updating), whether it is deleted, and its
    fields in `data`."""

    kind: str
    id: str
    version: int
    deleted: bool
    data: dict[str, Any]


@dataclass(frozen=True)
class WriteContext:
    """Who is writing and on what grounds; copied into every ledger entry."""

    actor: str
    trust: Trust
    op: str
    changeset: str | None = None
    request: str | None = None
    evidence: dict[str, Any] | None = None


#: What takes the place of an evidence quote in the ledger once it was given up.
FORGOTTEN_QUOTE = "quote forgotten"


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def json_lines(text: str) -> list[str]:
    """The entries of a JSON-lines text (one `dumps` per line), blank lines left out. Split at line feeds only: a stored
    text may hold U+2028, U+2029 or U+0085 inside a value, which `str.splitlines` would also split at."""
    return [line for line in text.split("\n") if line.strip()]


@lru_cache(maxsize=1 << 18)
def id_number(record_id: str) -> int | None:
    match = _ID.match(record_id)
    return int(match["n"]) if match else None


class _Tried(Exception):
    """Ends a write made only to see what it would do (`Store.tried`)."""


class ReadMemo:
    """What one read scope has already read, so a request that asks for the same record or list again gets it without
    another query. It holds the rows as the database returned them, never the parsed records, so every caller still gets
    a record of its own; the one exception is what a caller asks to be shared (`Tx.shared_list`, `Tx.derived`), which no
    caller may change. It is emptied the moment this thread begins or ends a transaction of its own, so it never answers
    from before its own write; a write by another thread cannot reach it, because a scope reads one database snapshot.
    It lives for one scope, which is one request."""

    def __init__(self, writes: Callable[[], int]):
        self._writes = writes
        self._seen = writes()
        self._rows: dict[Any, Any] = {}

    def table(self) -> dict[Any, Any]:
        """The rows read so far; empty again when a write has happened since they were read."""
        now = self._writes()
        if now != self._seen:
            self._rows.clear()
            self._seen = now
        return self._rows


class Versions:
    """The versions of the live records as one moment of the database held them, looked up one record at a time:
    `(kind, id) in versions` and `versions[(kind, id)]` read the one record, never every record. One made by
    `Store.version_snapshot` has a read connection of its own that keeps the moment it was made at until `close()`."""

    def __init__(self, conn: sqlite3.Connection, close: Callable[[], None] | None = None):
        self._c = conn
        self._close = close

    def get(self, key: tuple[str | None, str], default: int | None = None) -> int | None:
        kind, record_id = key
        if kind is None:
            return default
        row = self._c.execute(
            "SELECT version FROM records WHERE kind=? AND id=? AND deleted=0", (kind, record_id)
        ).fetchone()
        return default if row is None else row[0]

    def __contains__(self, key: tuple[str | None, str]) -> bool:
        return self.get(key) is not None

    def __getitem__(self, key: tuple[str | None, str]) -> int:
        found = self.get(key)
        if found is None:
            raise KeyError(key)
        return found

    def close(self) -> None:
        close, self._close = self._close, None
        if close is not None:
            close()

    def __enter__(self) -> Versions:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class Store:
    """Access to a workspace's records, sequences and ledger.

    Each thread gets its own connection, so a reader sees committed data only, never another thread's open
    transaction. Writes from one Store are serialized; SQLite serializes writes between processes."""

    def __init__(self, path: Path, *, clock: Callable[[], str] = utc_now, cfg: Any = None, query_only: bool = False):
        self.path = path
        #: Every connection refuses writes, and the open carries no migration forward: a reader of a workspace the
        #: server has already opened (a helper that only builds what a run is shown).
        self.query_only = query_only
        self.clock = clock
        self._lock = threading.RLock()
        #: Called before every write begins (not for writes it makes itself); it may raise to refuse the write.
        self.write_guard: Callable[[], None] | None = None
        # The list of open connections has its own lock, so a thread opening its first connection while another holds
        # a transaction (a plugin's validator reading during an apply) never waits on that transaction.
        self._conns_lock = threading.Lock()
        self._local = threading.local()
        self._all: list[sqlite3.Connection] = []
        # Which thread each connection belongs to: a thread's connection lives in its thread-local storage, and once the
        # thread has ended nothing can use it again, so it is closed (`_close_orphans`).
        self._owned: list[tuple[threading.Thread, sqlite3.Connection]] = []
        self._closed = False
        _ = self._conn  # open the first connection now so a bad path fails here
        try:
            from engine.storage import migrations

            if not self.query_only:
                migrations.run(self)  # records saved by an earlier build are carried forward before anything reads them
        except BaseException:
            for conn in self._all:
                conn.close()
            self._all.clear()
            self._closed = True
            raise
        from engine.config import load_config
        from engine.plugin_host import PluginHost

        try:
            self.plugins = PluginHost(self, cfg or load_config(path.parent / "config"))
        except BaseException:
            for conn in self._all:
                conn.close()
            self._all.clear()
            self._closed = True
            raise

    @property
    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            if self._closed:
                raise StoreError("the store is closed")
            conn = connect(self.path, query_only=self.query_only)
            self._local.conn = conn
            with self._conns_lock:
                self._close_orphans()
                self._all.append(conn)
                self._owned.append((threading.current_thread(), conn))
        return conn

    def _close_orphans(self) -> None:
        """Close the connections whose thread has ended. The server's worker threads come and go (an idle one retires),
        and each opened its own connection; without this every retired thread left its database and WAL files open for
        the life of the app. A connection inside a transaction is never closed, and neither is a living thread's. A
        read view (`read()`) belongs to the thread that made it and is not carried to another thread. Called with
        `_conns_lock` held, when a thread opens its first connection."""
        kept: list[tuple[threading.Thread, sqlite3.Connection]] = []
        for thread, conn in self._owned:
            if thread.is_alive() or conn.in_transaction:
                kept.append((thread, conn))
                continue
            try:
                conn.close()
            except sqlite3.Error:
                log.warning("a connection left by an ended thread could not be closed", exc_info=True)
            if conn in self._all:
                self._all.remove(conn)
        self._owned = kept

    def close(self) -> None:
        with self._lock:
            self.plugins.close()
            with self._conns_lock:
                self._closed = True
                for conn in self._all:
                    conn.close()
                self._all.clear()
                self._owned.clear()

    def _thread_writes(self) -> int:
        """How many transactions this thread has begun and ended; a read scope's memo is only good while it holds."""
        return getattr(self._local, "writes", 0)

    def _in_write(self) -> bool:
        """Whether this thread is inside a transaction of its own that may write (not a read scope's snapshot)."""
        return bool(getattr(self._local, "writing", 0)) or (
            self._conn.in_transaction and not getattr(self._local, "snapshot", False)
        )

    def writing(self) -> bool:
        """Whether this thread is inside a save that isn't finished, so what it reads may still be taken back."""
        return self._in_write()

    def _open_snapshot(self) -> None:
        """Begin the read snapshot of this thread's read scope. The database fixes it at the first read, so what the
        scope reads is one moment of the database whatever other threads write meanwhile."""
        conn = self._conn
        if not conn.in_transaction:
            conn.execute("BEGIN")
            self._local.snapshot = True

    def _close_snapshot(self) -> None:
        if getattr(self._local, "snapshot", False):
            self._local.snapshot = False
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK")

    @contextmanager
    def read_scope(self) -> Iterator[None]:
        """Reads made with `read()` on this thread inside the block share one memo, and see one snapshot of the
        database: the same record, list or lookup is read from the database once, and another thread's write never
        changes what the scope has read. A write made on this thread inside the block ends the snapshot and empties the
        memo (the next read sees the write and starts a new snapshot), and a thread inside a transaction of its own
        reads without it, so a scope never answers from before its own write. Use it around one request's reads."""
        if getattr(self._local, "memo", None) is not None:
            yield
            return
        self._local.memo = ReadMemo(self._thread_writes)
        try:
            self._open_snapshot()
            yield
        finally:
            self._close_snapshot()
            self._local.memo = None

    @contextmanager
    def leaving_out(self, records: Collection[tuple[str, str]]) -> Iterator[None]:
        """Reads made on this thread inside the block see these records, each a (kind, id), as deleted. Nothing is
        written: the marks are made in a transaction that is only ever rolled back, so no other reader sees them and a
        stop halfway leaves nothing. The block is a read scope of its own, and a write made inside it ends the marks
        first and is saved without them."""
        if self._in_write():
            raise StoreError("records can't be left out of the reads of a write")
        outer = getattr(self._local, "memo", None)
        self._close_snapshot()
        self._local.memo = ReadMemo(self._thread_writes)
        try:
            self._conn.execute("BEGIN IMMEDIATE")
            self._local.snapshot = True
            self._conn.executemany("UPDATE records SET deleted=1 WHERE kind=? AND id=?", list(records))
            yield
        finally:
            self._close_snapshot()
            self._local.memo = None
            if outer is not None:
                self._local.memo = ReadMemo(self._thread_writes)
                self._open_snapshot()

    @contextmanager
    def showing(self, words: Mapping[tuple[str, str], Mapping[str, Any]]) -> Iterator[None]:
        """Reads made on this thread inside the block get these fields in place of a record's own, by (kind, id).
        Nothing is written, and a write made inside the block reads and changes the records as they are. A block inside
        another adds to what that one shows, never takes from it. What the read scope had already read is put aside for
        the block, so neither answers from the other."""
        if not words:
            yield
            return
        shown, memo = getattr(self._local, "words", None), getattr(self._local, "memo", None)
        self._local.words = {**(shown or {}), **{k: {**(shown or {}).get(k, {}), **v} for k, v in words.items()}}
        if memo is not None:
            self._local.memo = ReadMemo(self._thread_writes)
        try:
            yield
        finally:
            self._local.words = shown
            if memo is not None:
                self._local.memo = memo

    @contextmanager
    def unguarded(self) -> Iterator[None]:
        """Writes made on this thread inside the block skip `write_guard` (the guard's own renewal, and closing)."""
        before = getattr(self._local, "guarding", False)
        self._local.guarding = True
        try:
            yield
        finally:
            self._local.guarding = before

    @contextmanager
    def transaction(self, *, notify: bool = True) -> Iterator[Tx]:
        with self._lock:
            # A write is under way: this thread's read scope gives up its snapshot (a write cannot begin inside one) and
            # its memo, which is emptied again once the transaction has ended.
            self._local.depth = getattr(self._local, "depth", 0) + 1
            self._close_snapshot()
            self._local.writes = self._thread_writes() + 1
            try:
                guard = self.write_guard
                if guard is not None and not getattr(self._local, "guarding", False):
                    self._local.guarding = True
                    try:
                        guard()
                    finally:
                        self._local.guarding = False
                self._local.writing = getattr(self._local, "writing", 0) + 1
                try:
                    self._conn.execute("BEGIN IMMEDIATE")
                    tx = Tx(self._conn, self.clock, self.plugins.records)
                    try:
                        yield tx
                        cfg = getattr(getattr(self, "plugins", None), "cfg", None)
                        if cfg is not None:
                            if tx.person_edits:
                                from engine import learn

                                learn.record_edits(tx, cfg, self.clock())
                            if tx.pending:
                                from engine import follow_on, guess_fit

                                follow_on.queue(tx, cfg, self.clock())
                                guess_fit.queue(tx, cfg, self.clock())
                    except BaseException:
                        self._conn.execute("ROLLBACK")
                        raise
                    else:
                        self._conn.execute("COMMIT")
                finally:
                    self._local.writing -= 1
            finally:
                self._local.writes = self._thread_writes() + 1
                self._local.depth -= 1
                if not self._local.depth and getattr(self._local, "memo", None) is not None:
                    self._open_snapshot()  # the scope goes on reading, from a new snapshot that holds this write
        if notify:
            for event, payload in tx.events():
                self.plugins.publish(event, payload, follows=tx.changeset)

    @contextmanager
    def tried(self) -> Iterator[Tx]:
        """Writes made only to see what they would do: they are taken back when the block ends, however it ends, and no
        event goes out. Inside a transaction of this thread's own, what that one wrote is seen, and is kept."""
        if not self._in_write():
            try:
                with self.transaction(notify=False) as tx:
                    yield tx
                    raise _Tried
            except _Tried:
                return
        self._conn.execute("SAVEPOINT tried")
        try:
            yield Tx(self._conn, self.clock, self.plugins.records)
        finally:
            self._conn.execute("ROLLBACK TO tried")
            self._conn.execute("RELEASE tried")

    @contextmanager
    def snapshot(self) -> Iterator[Tx]:
        """A consistent read-only view: every read on this thread inside the block sees the database as it was when
        the first one ran, whatever other threads write meanwhile."""
        conn = self._conn
        if getattr(self._local, "snapshot", False):
            yield Tx(conn, self.clock, self.plugins.records)  # a read scope's snapshot already holds this thread
            return
        conn.execute("BEGIN")
        try:
            yield Tx(conn, self.clock, self.plugins.records)
        finally:
            conn.execute("ROLLBACK")

    @contextmanager
    def wiping(self) -> Iterator[None]:
        """Writes made inside the block overwrite what they delete or replace with zeros, on this thread's connection,
        and the write-ahead log is folded into the database file when it ends, so no earlier value stays behind in
        freed space or in an old page of the log. Used where a person asked for something to be forgotten."""
        conn = self._conn
        conn.execute("PRAGMA secure_delete=ON")
        try:
            yield
        finally:
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                # Pages freed before the block, by edits made without the wipe, are cleared too: the file is rebuilt.
                try:
                    conn.execute("VACUUM")
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.OperationalError as err:
                    log.warning("the database couldn't be compacted after a forget: %s", err)
            finally:
                conn.execute("PRAGMA secure_delete=OFF")

    def version_snapshot(self) -> Versions:
        """The versions of every live record as they stand now, held: a lookup made later, whatever was written
        meanwhile (by this thread or another), answers from this moment. It reads on a connection of its own, which
        the caller closes (`close()`, or `with`); no record is read until it is looked up, and then only that one."""
        conn = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False, timeout=30)
        try:
            conn.execute("PRAGMA busy_timeout=30000")
            conn.execute("BEGIN")
            conn.execute("SELECT 1 FROM records LIMIT 1").fetchall()  # the database fixes the moment at the first read
        except BaseException:
            conn.close()
            raise
        return Versions(conn, conn.close)

    def read(self) -> Tx:
        """A read-only view outside a transaction, for simple lookups. While the plugins are still loading it sees
        only the core's record kinds."""
        plugins = getattr(self, "plugins", None)
        memo = None if getattr(self._local, "writing", 0) else getattr(self._local, "memo", None)
        words = None if getattr(self._local, "writing", 0) else getattr(self._local, "words", None)
        return Tx(self._conn, self.clock, plugins.records if plugins is not None else None, memo=memo, words=words)


def _own(value: Any) -> Any:
    """A value a caller may change: dictionaries and lists are copied, everything else is unchangeable already."""
    return copy.deepcopy(value) if isinstance(value, dict | list) else value


class Tx:
    """Operations inside one transaction."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        clock: Callable[[], str],
        models: dict | None = None,
        memo: ReadMemo | None = None,
        words: Mapping[tuple[str, str], Mapping[str, Any]] | None = None,
    ):
        self._c = conn
        self._words = words  # set only on a read view made inside `Store.showing`
        self._memo = memo  # set only on a read view made inside a read scope
        self._clock = clock
        self.models = REGISTRY if models is None else models
        self.pending: list[tuple] = []
        self.emitted: list[tuple[str, dict[str, Any]]] = []  # interface events raised by ops in this transaction
        self.changeset: str | None = None  # the changeset whose ops this transaction wrote, if any
        #: The person's edits of fields the assistant had set: (kind, id, field, before, after, the setter's change).
        self.person_edits: list[tuple[str, str, str, Any, Any, str | None]] = []
        # How many `edited` signals the person's edits in this transaction write: "each", "one" or "none".
        self.edit_signals = "each"
        #: The records a signal written in this transaction names.
        self.signalled: set[str] = set()
        #: How the person let a changeset go when this transaction marks it reviewed (`dismissed`); one not named here
        #: is reported by what it holds (`accepted`, or `not_done` when every item was refused).
        self.review_outcomes: dict[str, str] = {}
        #: Every (kind, record id, field) whose earlier ledger values this transaction gave up, in the order given. A
        #: field named "evidence quote" (no record has one) stands for the evidence quotes of the record's entries; a
        #: "source" record with the field "quoted from" stands for every entry whose evidence quotes that source.
        self.redactions: list[tuple[str, str, str]] = []
        #: When set, every ledger entry whose values are given up also loses its evidence quote.
        self.blank_evidence = False

    @property
    def path(self) -> str:
        """The database file this transaction is on, the same for every connection to it."""
        return str(self._c.execute("PRAGMA database_list").fetchone()[2])

    @contextmanager
    def part(self) -> Iterator[None]:
        """Writes that hold together or not at all inside a transaction that goes on either way: an error in the block
        takes back what the block wrote, and nothing written before it, and is raised for the caller to decide."""
        kept = (self.pending[:], self.emitted[:], self.person_edits[:], set(self.signalled), self.redactions[:])
        reviewed, changeset = dict(self.review_outcomes), self.changeset
        self._c.execute("SAVEPOINT part")
        try:
            yield
        except BaseException:
            self._c.execute("ROLLBACK TO part")
            self._c.execute("RELEASE part")
            self.pending, self.emitted, self.person_edits, self.signalled, self.redactions = kept
            self.review_outcomes, self.changeset = reviewed, changeset
            raise
        self._c.execute("RELEASE part")

    def events(self) -> list[tuple[str, dict[str, Any]]]:
        grouped = {}
        special = []
        for kind, rid, version, field, before, after, op in self.pending:
            key = kind, rid, version, op
            data = grouped.setdefault(key, {"kind": kind, "id": rid, "version": version, "op": op, "fields": []})
            data["fields"].append(field or "_deleted")
            if field == "stage" and before != after:
                special.append(
                    (
                        "stage.moved",
                        {"kind": kind, "id": rid, "version": version, "from": before, "to": after, "op": op},
                    )
                )
            if kind == "request" and field == "state" and after == "queued" and before != after:
                special.append(("request.queued", {"id": rid}))
            if kind == "question" and field == "status" and after == "answered" and before != after:
                special.append(("question.answered", {"id": rid}))
            if kind == "file" and field == "file_kind" and version == 1:
                special.append(("file.added", {"id": rid, "kind": after}))
            if kind == "changeset" and field == "reviewed" and after is True and before is False:
                special.append(("changeset.reviewed", _reviewed(rid, self.review_outcomes.get(rid), self)))
            if kind == "signal" and field == "kind" and after == "sent_back" and version == 1:
                sent = self.get("signal", rid)
                for cs_id in (sent.data.get("refs") or [])[:1] if sent is not None else []:
                    special.append(("changeset.reviewed", _reviewed(cs_id, "sent_back", self)))
            if kind == "text_version" and field == "status" and after == "accepted" and before != after:
                accepted = self.get("text_version", rid)
                if accepted is not None:
                    special.append(("text.accepted", _text_accepted(accepted, self)))
        return [("record.changed", data) for data in grouped.values()] + special + list(self.emitted)

    def sql(self, query: str, args: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        """Run a statement in this transaction, for storage modules that own their own tables (leases)."""
        return self._c.execute(query, args)

    # ---- reading -----------------------------------------------------------------------------------------------------

    def derived(self, key: Any, build: Callable[[], Any]) -> Any:
        """What `build()` returns, built once for a whole read scope and given to every caller in it (outside a scope it
        is built each time). For what is made from many records and used by several parts of one request: the shared
        people, the maps of who made what. Every caller gets the same object, so none may change it."""
        if self._memo is None:
            return build()
        table = self._memo.table()
        slot = ("derived", key)
        if slot not in table:
            table[slot] = build()
        return table[slot]

    def get(self, kind: str, record_id: str, *, include_deleted: bool = False) -> Stored | None:
        row = self._remembered_row(kind, record_id)
        if row is None or (row["deleted"] and not include_deleted):
            return None
        return self._parsed(row)

    def _stored(self, row: sqlite3.Row) -> Stored:
        """The record of a row, with the words this view shows in place of its own (`Store.showing`)."""
        found = _stored(row)
        if self._words and (shown := self._words.get((found.kind, found.id))):
            found.data.update(copy.deepcopy(dict(shown)))
        return found

    def _parsed(self, row: sqlite3.Row) -> Stored:
        """The record of a row, parsed. Inside a read scope each record is parsed once and every read that shares
        records (`get`, `get_many`, `marked`, `flagged`, `shared_list` and the others that say so) gets that same
        record, so none of them may change what it gets (copy it first); outside a scope the record is the caller's
        own, parsed each time."""
        return self._parsed_rows([row])[0]

    def _parsed_rows(self, rows: Iterable[sqlite3.Row]) -> list[Stored]:
        """`_parsed` for each of the rows, in their order."""
        if self._memo is None:
            return [self._stored(row) for row in rows]
        table = self._memo.table()
        out = []
        for row in rows:
            key = ("parsed", row["kind"], row["id"])
            found = table.get(key)
            if found is None:
                found = self._stored(row)
                if frozen.FREEZE_SHARED:
                    found = Stored(found.kind, found.id, found.version, found.deleted, frozen.freeze(found.data))
                table[key] = found
            out.append(found)
        return out

    def versions_of(self) -> Versions:
        """The versions of the live records as this connection reads them now, looked up one record at a time (what
        `versions()` returns, without reading every record)."""
        return Versions(self._c)

    def versions(self) -> dict[tuple[str, str], int]:
        """The version of every live record, in one read: what a run's packet is later held against."""
        rows = self._c.execute("SELECT kind, id, version FROM records WHERE deleted=0").fetchall()
        return {(r["kind"], r["id"]): r["version"] for r in rows}

    def _remembered_row(self, kind: str, record_id: str) -> sqlite3.Row | None:
        """The stored row of one record. A kind the read scope has already listed is answered from that list."""
        if self._memo is None:
            return self._c.execute("SELECT * FROM records WHERE kind=? AND id=?", (kind, record_id)).fetchone()
        table = self._memo.table()
        if (listed := table.get(("list", kind))) is not None:
            if (index := table.get(("by id", kind))) is None:
                index = table[("by id", kind)] = {r["id"]: r for r in listed}
            return index.get(record_id)
        if kind in _LISTED_ON_GET:
            # A kind few enough and looked up often enough is listed whole once, and every lookup is answered from it.
            self.list(kind, include_deleted=True)
            return self._remembered_row(kind, record_id)
        seen = table.get(("seen", kind))
        if seen is not None and record_id in seen:
            return seen[record_id]
        return self._remembered(
            ("get", kind, record_id),
            lambda: self._c.execute("SELECT * FROM records WHERE kind=? AND id=?", (kind, record_id)).fetchone(),
        )

    def _seen(self, kind: str, rows: Iterable[sqlite3.Row]) -> None:
        """Note rows a narrow read returned, so a read of one of them by id, in the same read scope, needs no query."""
        if self._memo is not None:
            seen = self._memo.table().setdefault(("seen", kind), {})
            for row in rows:
                seen[row["id"]] = row

    def _remembered(self, key: Any, read: Callable[[], Any]) -> Any:
        """What `read` returns, from the read scope's memo when this view has one and it already holds the key."""
        if self._memo is None:
            return read()
        table = self._memo.table()
        if key not in table:
            table[key] = read()
        return table[key]

    def list(self, kind: str, *, include_deleted: bool = False) -> list[Stored]:
        rows = self._remembered(("list", kind), lambda: _kind_rows(self._c, kind))
        items = [self._stored(r) for r in rows if include_deleted or not r["deleted"]]
        return sorted(items, key=lambda s: (id_number(s.id) or 0, s.id))

    def shared_list(self, kind: str) -> list[Stored]:
        """The live records of a kind, like `list`, but read from the file once for a whole read scope: every caller in
        the scope gets the same records, so none of them may change what it gets. For the kinds whose records are big
        (a change holds every op it made) and are read by several parts of one screen. Outside a read scope it is
        `list`."""
        if self._memo is None:
            return self.list(kind)
        table = self._memo.table()
        key = ("shared", kind)
        if key not in table:
            rows = self._remembered(("list", kind), lambda: _kind_rows(self._c, kind))
            records = sorted(
                self._parsed_rows([r for r in rows if not r["deleted"]]), key=lambda s: (id_number(s.id) or 0, s.id)
            )
            table[key] = records
        return table[key]

    def shared_having(self, kind: str, fields: tuple[str, ...]) -> list[Stored]:
        """The live records of a kind that may hold a value in one of these top-level fields, read like
        `shared_list` (the same one read of the kind, and records shared by the read scope, so none of them may be
        changed): a record whose stored text has each of the fields empty, or has none of them, is never parsed. One
        that passes can still be empty (a name inside a nested record), so the caller checks the value as it would on
        any record. Outside a read scope the records are the caller's own."""
        marks = tuple(f'"{name}":' for name in fields)

        if kind in HAVING and all(name in HAVING[kind] for name in fields) and not self.listed_whole(kind):
            # The kind's records with a value in one of its `HAVING` fields are found through an index, once for a read
            # scope whichever of the fields is asked: no other record of the kind is read or scanned. Only the records
            # with a value in the field at the top level are given (a nested one of the same name is not). A kind the
            # scope has already read whole is scanned from that read instead.
            def read_having() -> list[Stored]:
                rows = self._remembered(
                    ("having rows", kind),
                    lambda: self._c.execute(
                        f"SELECT * FROM records INDEXED BY having_{kind} WHERE {having_condition(kind)}"
                    ).fetchall(),
                )
                held = self._parsed_rows(rows)
                return sorted(
                    (r for r in held if any(r.data.get(name) is not None for name in fields)),
                    key=lambda s: (id_number(s.id) or 0, s.id),
                )

            return list(self._remembered(("having", kind, marks), read_having))

        def read() -> list[Stored]:
            rows = self._remembered(("list", kind), lambda: _kind_rows(self._c, kind))
            chosen = [r for r in rows if not r["deleted"] and any(_may_hold(r["data"], m) for m in marks)]
            return sorted(self._parsed_rows(chosen), key=lambda s: (id_number(s.id) or 0, s.id))

        # The same question is asked by several parts of one request: it is answered once for a read scope, and each
        # caller gets a list of its own (the records in it are shared).
        return list(self._remembered(("having", kind, marks), read))

    def ids_valued(self, kind: str, field: str, values: Iterable[str]) -> list[str]:
        """The ids of the live records of a kind whose top-level text field is one of these values, in id order, found
        through an index on the field (only the pairs in `_ID_INDEXES`; any other is refused, never answered with a
        scan). No record is read or parsed."""
        index = _ID_INDEXES.get((kind, field))
        if index is None:
            raise StoreError(f"{kind}.{field} has no index to look up ids by")
        wanted = tuple(sorted(set(values)))
        marks = ",".join("?" for _ in wanted)
        if self.shared_loaded(kind):
            return [r.id for r in self.shared_list(kind) if r.data.get(field) in wanted]

        def read() -> list[str]:
            rows = self._c.execute(
                f"SELECT id FROM records INDEXED BY {index} WHERE kind = '{kind}' AND deleted = 0"
                f" AND json_extract(data, '$.{field}') IN ({marks})",
                wanted,
            ).fetchall()
            return sorted((r["id"] for r in rows), key=lambda i: (id_number(i) or 0, i))

        return list(self._remembered(("ids valued", kind, field, wanted), read))

    def ids_with_run(self) -> list[str]:
        """The ids of the live changes an AI run made (a change with a run named), in id order, read from the index
        that holds each change's run, with no change read or parsed (a scope that already has the changes parsed whole
        answers from them)."""
        if self.shared_loaded("changeset"):
            return [r.id for r in self.shared_list("changeset") if r.data.get("run")]

        def read() -> list[str]:
            rows = _rows(
                self._c,
                "SELECT id, json_extract(data, '$.run') AS run FROM records INDEXED BY changeset_run"
                " WHERE kind = 'changeset' AND deleted = 0",
            )
            return sorted((r["id"] for r in rows if r["run"]), key=lambda i: (id_number(i) or 0, i))

        return list(self._remembered(("ids with run",), read))

    def shared_except(self, kind: str, field: str, values: Iterable[str]) -> list[Stored]:
        """The live records of a kind whose top-level field is not one of these text values (a record without the
        field is one of them), in id order, records shared by the read scope like `shared_list` (so none of them may be
        changed). The database leaves out the records that have a value, and they are never read or parsed."""
        wanted = tuple(values)
        path = "$." + field

        def read() -> list[Any]:
            marks = ",".join("?" for _ in wanted)
            return self._c.execute(
                "SELECT * FROM records WHERE kind = ? AND deleted = 0"
                f" AND (json_extract(data, ?) IS NULL OR json_extract(data, ?) NOT IN ({marks}))",
                (kind, path, path, *wanted),
            ).fetchall()

        rows = self._remembered(("except", kind, field, wanted), read)
        return sorted(self._parsed_rows(rows), key=lambda s: (id_number(s.id) or 0, s.id))

    def made_since(self, kind: str, day: str) -> list[Stored]:
        """The live records of a kind (changes or requests) whose `created_at` is written with a date on or after `day`
        (`YYYY-MM-DD`), in id order, found through the index on the day they were made and shared by the read scope
        like `shared_list` (so none may be changed): the records made before are never read. A caller that needs a
        moment keeps its own margin of a day or two for the zone a stamp is written in, and checks the moment."""
        index = _MADE_ON.get(kind)
        if index is None:
            raise StoreError(f"{kind} has no index to look up records by the day they were made")
        rows = self._remembered(
            ("made since", kind, day),
            lambda: self._c.execute(
                f"SELECT * FROM records INDEXED BY {index} WHERE kind = '{kind}' AND deleted = 0"
                " AND substr(json_extract(data, '$.created_at'), 1, 10) >= ?",
                (day,),
            ).fetchall(),
        )
        return sorted(self._parsed_rows(rows), key=lambda s: (id_number(s.id) or 0, s.id))

    def run_pairs(self, task_kind: str) -> list[tuple[str, str, Any]]:
        """Each run of the task kind that produced a changeset, oldest first: the request's id, the changeset's id and
        the moment the changeset was made. A run is a live request of the task kind that names a live changeset, and
        the changeset names the run that made it. The database finds them and no record is parsed: the caller reads the
        few it needs (`get`). Once for a read scope, so none may change what it gets."""

        def read() -> list[tuple[str, str, Any]]:
            rows = self._c.execute(
                "SELECT r.id AS request, c.id AS changeset, c.at AS at, c.run AS run FROM"
                " (SELECT id, json_extract(data, '$.changeset') AS changeset FROM records"
                "  INDEXED BY request_task_changeset WHERE kind = 'request' AND deleted = 0"
                "  AND json_extract(data, '$.task') = ? AND json_extract(data, '$.changeset') IS NOT NULL) r"
                " JOIN (SELECT id, json_extract(data, '$.run') AS run, json_extract(data, '$.created_at') AS at"
                "  FROM records INDEXED BY changeset_run WHERE kind = 'changeset' AND deleted = 0) c"
                " ON c.id = r.changeset",
                (task_kind,),
            ).fetchall()
            ordered = sorted((r for r in rows if r["run"]), key=lambda r: (id_number(r["request"]) or 0, r["request"]))
            return [(r["request"], r["changeset"], r["at"]) for r in ordered]

        return self._remembered(("run pairs", task_kind), read)

    def shared_valued(self, kind: str, field: str, values: Iterable[str | bool]) -> list[Stored]:
        """The live records of a kind whose top-level text field is one of these values, read like `shared_list` (the
        same one read of the kind, records shared by the read scope, so none of them may be changed): a record whose
        stored text does not have the field with one of the values is never parsed. One that passes can still hold the
        value in a nested record, so the caller checks the field as it would on any record."""
        marks = tuple(f'"{field}":{dumps(value)}' for value in values)

        def read() -> list[Stored]:
            rows = self._remembered(("list", kind), lambda: _kind_rows(self._c, kind))
            chosen = [r for r in rows if not r["deleted"] and any(m in r["data"] for m in marks)]
            return sorted(self._parsed_rows(chosen), key=lambda s: (id_number(s.id) or 0, s.id))

        # As `shared_having`: answered once for a read scope, a list of its own for each caller.
        return list(self._remembered(("valued", kind, marks), read))

    def shared_among(self, kind: str, ids: Iterable[str]) -> list[Stored]:
        """The live records of a kind with these ids, in id order, read like `shared_list` (the same one read of the
        kind when this scope has read it, records shared by the read scope, so none of them may be changed): the
        others are never parsed, and a kind not yet read whole is not read whole for them."""
        wanted = set(ids)
        if self._memo is not None and ("list", kind) not in self._memo.table():
            # The kind has not been read whole in this scope: ask for these records alone, by id, and read no other.
            found = self.get_many(kind, wanted)
            return sorted(found.values(), key=lambda s: (id_number(s.id) or 0, s.id))
        rows = self._remembered(("list", kind), lambda: _kind_rows(self._c, kind))
        chosen = [r for r in rows if not r["deleted"] and r["id"] in wanted]
        return sorted(self._parsed_rows(chosen), key=lambda s: (id_number(s.id) or 0, s.id))

    def shared_loaded(self, kind: str) -> bool:
        """Whether this read scope has already read the kind whole for `shared_list`, so a narrower read of the same
        records would be one more query for nothing."""
        return self._memo is not None and ("shared", kind) in self._memo.table()

    def listed_whole(self, kind: str) -> bool:
        """Whether this read scope has already read every record of the kind (parsed or not), so a narrower read of
        some of them would be one more query for nothing."""
        return self._memo is not None and ("list", kind) in self._memo.table()

    def newest_first(self, kind: str, field: str) -> Iterator[Stored]:
        """The live records of a kind by a time field, newest first, read from one query as far as the caller goes and
        no further (through the index on the time where there is one): for a caller that stops at the first record
        older than what it wants. Nothing is kept for the read scope."""
        self._timestamp_field(kind, field)
        named = _LATEST_INDEXES.get((kind, field))
        index = f" INDEXED BY {named}" if named else ""
        cursor = self._c.execute(
            f"SELECT * FROM records{index} WHERE kind={_literal(kind)} AND deleted=0 "
            f"ORDER BY json_extract(data, '$.{field}') DESC, id DESC"
        )
        for row in cursor:
            yield self._stored(row)

    def get_many(self, kind: str, ids: Iterable[str]) -> dict[str, Stored]:
        """The live records of a kind with these ids, by id, in a few reads however many ids there are (ids no record
        has are left out). Later `get`s of them in the same read scope are answered from here."""
        wanted = sorted(set(ids))
        found: dict[str, Stored] = {}
        for start in range(0, len(wanted), 500):
            chunk = wanted[start : start + 500]
            marks = ",".join("?" for _ in chunk)
            rows = self._remembered(
                ("get many", kind, tuple(chunk)),
                lambda marks=marks, chunk=chunk: self._c.execute(
                    f"SELECT * FROM records WHERE kind=? AND deleted=0 AND id IN ({marks})", (kind, *chunk)
                ).fetchall(),
            )
            self._seen(kind, rows)
            found.update({r.id: r for r in self._parsed_rows(rows)})
        return found

    def values_of(self, kind: str, field: str, ids: Iterable[str]) -> dict[str, Any]:
        """One top-level text field of the live records of a kind with these ids, by id (ids no record has, and records
        without the field, are left out): read in the database in a few statements however many ids there are, with no
        record read into memory or parsed. For a caller that needs one value of many records."""
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", field):
            raise StoreError(f"{kind} has no field {field!r} to look up by")
        wanted = sorted(set(ids))
        found: dict[str, Any] = {}
        for start in range(0, len(wanted), 500):
            chunk = wanted[start : start + 500]
            marks = ",".join("?" for _ in chunk)
            rows = self._remembered(
                ("values of", kind, field, tuple(chunk)),
                lambda marks=marks, chunk=chunk: self._c.execute(
                    f"SELECT id, json_extract(data, '$.{field}') AS value FROM records"
                    f" WHERE kind=? AND deleted=0 AND id IN ({marks})",
                    (kind, *chunk),
                ).fetchall(),
            )
            found.update({r["id"]: r["value"] for r in rows if r["value"] is not None})
        return found

    def runs_of(self, request_ids: Iterable[str]) -> dict[str, list[Stored]]:
        """The live runs of each of these requests, by request id, in a few reads however many requests there are
        (through the index on a run's request)."""
        wanted = sorted(set(request_ids))
        found: dict[str, list[Stored]] = {}
        for start in range(0, len(wanted), 500):
            chunk = wanted[start : start + 500]
            marks = ",".join("?" for _ in chunk)
            rows = self._remembered(
                ("runs of", tuple(chunk)),
                lambda marks=marks, chunk=chunk: self._c.execute(
                    "SELECT * FROM records INDEXED BY run_request WHERE kind='run' AND deleted=0 "
                    f"AND json_extract(data, '$.request') IN ({marks})",
                    chunk,
                ).fetchall(),
            )
            self._seen("run", rows)
            for stored in sorted((self._stored(r) for r in rows), key=lambda s: (id_number(s.id) or 0, s.id)):
                found.setdefault(stored.data["request"], []).append(stored)
        return found

    def snapshots_by_key(self, pairs: Iterable[tuple[str, str]]) -> dict[tuple[str, str], list[Stored]]:
        """The live snapshots of each (source, key) pair, in a few reads however many pairs there are (through the
        index on a snapshot's source and key). A pair no snapshot has is left out."""
        by_source: dict[str, list[str]] = {}
        for source, key in set(pairs):
            by_source.setdefault(source, []).append(key)
        found: dict[tuple[str, str], list[Stored]] = {}
        for source, keys in sorted(by_source.items()):
            keys.sort()
            for start in range(0, len(keys), 500):
                chunk = keys[start : start + 500]
                marks = ",".join("?" for _ in chunk)
                rows = self._remembered(
                    ("snapshots by key", source, tuple(chunk)),
                    lambda marks=marks, chunk=chunk, source=source: self._c.execute(
                        "SELECT * FROM records INDEXED BY snapshot_key WHERE kind='snapshot' AND deleted=0 "
                        f"AND json_extract(data, '$.source') = ? AND json_extract(data, '$.key') IN ({marks})",
                        [source, *chunk],
                    ).fetchall(),
                )
                self._seen("snapshot", rows)
                for stored in sorted((self._stored(r) for r in rows), key=lambda s: (id_number(s.id) or 0, s.id)):
                    found.setdefault((source, stored.data["key"]), []).append(stored)
        return found

    def snapshot_marks_by_key(self, pairs: Iterable[tuple[str, str]]) -> dict[tuple[str, str], list[Stored]]:
        """`snapshots_by_key`, with only what a row of a list asks of a snapshot: each snapshot's `message`, `event`,
        `deleted` and `gone` as whether it holds a value (true or false) and its `link`, worked out in the database so
        no snapshot is parsed. The records are made for those reads alone: they hold no other field."""
        by_source: dict[str, list[str]] = {}
        for source, key in set(pairs):
            by_source.setdefault(source, []).append(key)

        def has(path: str) -> str:
            value = f"json_extract(data, '$.{path}')"
            return (
                f"(CASE json_type(data, '$.{path}') WHEN 'object' THEN {value} != '{{}}' "
                f"WHEN 'array' THEN {value} != '[]' WHEN 'text' THEN {value} != '' "
                f"WHEN 'integer' THEN {value} != 0 WHEN 'real' THEN {value} != 0 WHEN 'true' THEN 1 ELSE 0 END)"
            )

        found: dict[tuple[str, str], list[Stored]] = {}
        for source, keys in sorted(by_source.items()):
            keys.sort()
            for start in range(0, len(keys), 500):
                chunk = keys[start : start + 500]
                marks = ",".join("?" for _ in chunk)
                rows = self._remembered(
                    ("snapshot marks by key", source, tuple(chunk)),
                    lambda marks=marks, chunk=chunk, source=source: self._c.execute(
                        f"SELECT id, version, json_extract(data, '$.key') AS key, {has('message')} AS message, "
                        f"{has('event')} AS event, {has('deleted')} AS deleted, {has('gone')} AS gone, "
                        "json_extract(data, '$.link') AS link "
                        "FROM records INDEXED BY snapshot_key WHERE kind='snapshot' AND deleted=0 "
                        f"AND json_extract(data, '$.source') = ? AND json_extract(data, '$.key') IN ({marks})",
                        [source, *chunk],
                    ).fetchall(),
                )
                for row in sorted(rows, key=lambda r: (id_number(r["id"]) or 0, r["id"])):
                    data = {
                        "source": source,
                        "key": row["key"],
                        "message": bool(row["message"]),
                        "event": bool(row["event"]),
                        "deleted": bool(row["deleted"]),
                        "gone": bool(row["gone"]),
                        "link": row["link"],
                    }
                    found.setdefault((source, row["key"]), []).append(
                        Stored("snapshot", row["id"], row["version"], False, data)
                    )
        return found

    def last_watch_run(self, source: str) -> Stored | None:
        """A watched source's latest read, whatever came of it: one step on the index of its reads, however many it
        has."""
        rows = self._remembered(
            ("last watch run", source),
            lambda: self._c.execute(
                "SELECT * FROM records INDEXED BY watch_run_source_number WHERE kind='watch_run' AND deleted=0 "
                "AND json_extract(data, '$.source') = ? "
                "ORDER BY CAST(substr(id, instr(id, '-') + 1) AS INTEGER) DESC, id DESC LIMIT 1",
                (source,),
            ).fetchall(),
        )
        self._seen("watch_run", rows)
        return self._stored(rows[0]) if rows else None

    def watched_keys(self, source: str) -> set[str]:
        """The keys of a watched source's items that were handed in (a saved input names each), read from the index on
        them alone: no saved input is read or parsed."""
        rows = self._remembered(
            ("watched keys", source),
            lambda: self._c.execute(
                "SELECT DISTINCT json_extract(data, '$.watched.key') FROM records INDEXED BY source_watched "
                "WHERE kind='source' AND deleted=0 AND json_extract(data, '$.watched.source') = ? "
                "AND json_extract(data, '$.watched.key') IS NOT NULL",
                (source,),
            ).fetchall(),
        )
        return {row[0] for row in rows}

    def watched_levels(self, source: str) -> dict[str, str]:
        """How private the inputs of a watched source were kept, each level with the kind of source written on them,
        read from the index on their source: what is still known of a source that isn't set up any more."""
        rows = self._remembered(
            ("watched levels", source),
            lambda: self._c.execute(
                "SELECT DISTINCT json_extract(data, '$.sensitivity') AS level, json_extract(data, '$.kind') AS kind "
                "FROM records INDEXED BY source_watched WHERE kind='source' AND deleted=0 "
                "AND json_extract(data, '$.watched.source') = ?",
                (source,),
            ).fetchall(),
        )
        self._seen("source", rows)
        return {row["level"]: row["kind"] for row in rows if row["level"]}

    def watched_handed_in(self, source: str, key: str) -> bool:
        """Whether a watched source's item was handed in (a saved input names it), by the index on its source and
        key."""
        row = self._remembered(
            ("watched handed in", source, key),
            lambda: self._c.execute(
                "SELECT 1 FROM records INDEXED BY source_watched WHERE kind='source' AND deleted=0 "
                "AND json_extract(data, '$.watched.source') = ? AND json_extract(data, '$.watched.key') = ? LIMIT 1",
                (source, key),
            ).fetchone(),
        )
        return row is not None

    def snapshots_not_handed_in(self, source: str) -> list[Stored]:
        """The live snapshots of a source whose item was never handed in (no saved input names it), in id order. The
        two indexes on the source and the key decide, so what was handed in already, nearly all of a mailbox that is
        being read, is never read or parsed."""
        rows = self._remembered(
            ("snapshots not handed in", source),
            lambda: self._c.execute(
                "SELECT * FROM records AS n INDEXED BY snapshot_key WHERE n.kind='snapshot' AND n.deleted=0 "
                "AND json_extract(n.data, '$.source') = ? AND NOT EXISTS (SELECT 1 FROM records AS s "
                "INDEXED BY source_watched WHERE s.kind='source' AND s.deleted=0 "
                "AND json_extract(s.data, '$.watched.source') = json_extract(n.data, '$.source') "
                "AND json_extract(s.data, '$.watched.key') = json_extract(n.data, '$.key'))",
                (source,),
            ).fetchall(),
        )
        self._seen("snapshot", rows)
        return sorted(self._parsed_rows(rows), key=lambda s: (id_number(s.id) or 0, s.id))

    def sorted_and_kept(self, source: str) -> int:
        """How many requests for a watched source's items the assistant's sorting gave a kind of mail and didn't set
        aside, counted in the database from the source's own inputs, through the indexes on them."""
        row = self._remembered(
            ("sorted and kept", source),
            lambda: self._c.execute(
                "SELECT COUNT(*) FROM records AS s INDEXED BY source_watched CROSS JOIN records AS r "
                "INDEXED BY request_source ON r.kind='request' AND r.deleted=0 "
                "AND json_extract(r.data, '$.source') = s.id "
                "WHERE s.kind='source' AND s.deleted=0 AND json_extract(s.data, '$.watched.source') = ? "
                "AND json_extract(r.data, '$.mail_kind') IS NOT NULL "
                "AND COALESCE(json_extract(r.data, '$.set_aside'), '{}') = '{}'",
                (source,),
            ).fetchone(),
        )
        return row[0]

    def snapshots_of_message(self, message_id: str) -> list[Stored]:
        """The live snapshots, of any source, that hold a message with this Message-ID, in id order, found through the
        index on it."""
        rows = self._remembered(
            ("snapshots of message", message_id),
            lambda: self._c.execute(
                "SELECT * FROM records INDEXED BY snapshot_message_id WHERE kind='snapshot' AND deleted=0 "
                "AND json_extract(data, '$.message.message_id') = ?",
                (message_id,),
            ).fetchall(),
        )
        self._seen("snapshot", rows)
        return sorted(self._parsed_rows(rows), key=lambda s: (id_number(s.id) or 0, s.id))

    def message_held_apart_from(self, message_id: str, source: str) -> bool:
        """Whether a live saved item of a source other than this one holds a message with this Message-ID, found through
        the index on a saved item's Message-ID."""
        row = self._remembered(
            ("message held", message_id, source),
            lambda: self._c.execute(
                "SELECT 1 FROM records INDEXED BY snapshot_message_id WHERE kind='snapshot' AND deleted=0 "
                "AND json_extract(data, '$.message.message_id') = ? "
                "AND json_extract(data, '$.source') IS NOT ? LIMIT 1",
                (message_id, source),
            ).fetchone(),
        )
        return row is not None

    def has(self, kind: str) -> bool:
        """Whether any live record of the kind exists."""
        row = self._remembered(
            ("has", kind),
            lambda: self._c.execute("SELECT 1 FROM records WHERE kind=? AND deleted=0 LIMIT 1", (kind,)).fetchone(),
        )
        return row is not None

    def _equals_sql(self, kind: str, equals: dict[str, Any]) -> tuple[str, list[Any]]:
        """The condition and arguments that match live records of a kind whose top-level fields equal the values."""
        sql = f" WHERE kind={_literal(kind)} AND deleted=0"
        args: list[Any] = []
        model = self.models.get(kind)
        for field, value in equals.items():
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", field) or (
                model is not None and field not in model.model_fields
            ):
                raise StoreError(f"{kind} has no field {field!r} to look up by")
            if isinstance(value, (list, tuple, set, dict)):
                raise StoreError(f"look up {field!r} by one value, not a list")
            if value is None:
                sql += f" AND json_extract(data, '$.{field}') IS NULL"
            else:
                sql += f" AND json_extract(data, '$.{field}') = ?"
                args.append(int(value) if isinstance(value, bool) else value)
        return sql, args

    def find(self, kind: str, equals: dict[str, Any]) -> list[Stored]:
        """Live records of a kind whose top-level fields equal the given values, matched in the database."""
        index = _FIND_INDEXES.get((kind, frozenset(equals))) if None not in equals.values() else None
        where, args = self._equals_sql(kind, equals)
        sql = f"SELECT * FROM records{f' INDEXED BY {index}' if index else ''}{where}"
        rows = self._remembered(("find", sql, tuple(args)), lambda: _rows(self._c, sql, args))
        self._seen(kind, rows)
        return sorted((self._stored(r) for r in rows), key=lambda s: (id_number(s.id) or 0, s.id))

    def find_any(self, kind: str, field: str, values: Iterable[str]) -> list[Stored]:
        """Live records of a kind whose top-level text field is one of these values, in id order, in one statement
        through the field's index (only the pairs `find` has an index for: `_FIND_INDEXES`; any other is refused, never
        answered with a scan)."""
        index = _FIND_INDEXES.get((kind, frozenset({field})))
        if index is None:
            raise StoreError(f"{kind}.{field} has no index to look up records by")
        wanted = tuple(sorted(set(values)))
        marks = ",".join("?" for _ in wanted)
        sql = (
            f"SELECT * FROM records INDEXED BY {index} WHERE kind={_literal(kind)} AND deleted=0"
            f" AND json_extract(data, '$.{field}') IN ({marks})"
        )
        rows = self._remembered(("find any", sql, wanted), lambda: self._c.execute(sql, wanted).fetchall())
        self._seen(kind, rows)
        return sorted((self._stored(r) for r in rows), key=lambda s: (id_number(s.id) or 0, s.id))

    def titled(self, words: Iterable[str]) -> list[Stored]:
        """The live snapshots whose title holds one of these words, in any case and also inside a longer word, in id
        order: found among the titles in their index, so only those that match are opened."""
        wanted = tuple(sorted({form for w in words if w.strip() for form in (w.lower(), w.upper(), w.capitalize())}))
        if not wanted:
            return []
        title = "json_extract(data, '$.title')"
        holds = " OR ".join(f"instr({title}, ?) > 0 OR instr(lower({title}), ?) > 0" for _ in wanted)
        sql = (
            "SELECT * FROM records WHERE rowid IN (SELECT rowid FROM records INDEXED BY snapshot_title"
            f" WHERE kind='snapshot' AND deleted=0 AND ({holds}))"
        )
        args = tuple(w for w in wanted for _ in range(2))
        rows = self._remembered(("titled", sql, args), lambda: self._c.execute(sql, args).fetchall())
        self._seen("snapshot", rows)
        return sorted((self._stored(r) for r in rows), key=lambda s: (id_number(s.id) or 0, s.id))

    def count(self, kind: str, equals: dict[str, Any]) -> int:
        """How many live records of a kind have the given top-level field values: the same match as `find`, counted in
        the database, so a large finished state is never read into memory."""
        where, args = self._equals_sql(kind, equals)
        sql = f"SELECT COUNT(*) FROM records{where}"
        return int(self._remembered(("count", sql, tuple(args)), lambda: self._c.execute(sql, args).fetchone()[0]))

    def exists_apart_from(self, kind: str, equals: dict[str, Any], field: str, value: str) -> bool:
        """Whether a live record of a kind has the given top-level field values (as `count`) and a `field` other than
        `value` (a record that leaves it out counts as other), answered by the first one found."""
        where, args = self._equals_sql(kind, equals)
        self._equals_sql(kind, {field: None})  # the same check of the field's name
        sql = (
            f"SELECT 1 FROM records{where} AND "
            f"(json_extract(data, '$.{field}') IS NULL OR json_extract(data, '$.{field}') != ?) LIMIT 1"
        )
        return bool(
            self._remembered(
                ("exists apart", sql, tuple(args), value), lambda: self._c.execute(sql, [*args, value]).fetchone()
            )
        )

    def tally(self, kind: str, equals: dict[str, Any], by: tuple[str, ...]) -> dict[tuple[Any, ...], int]:
        """How many live records of a kind match `equals` (as `count`), per combination of the `by` fields' values, in
        one grouped count in the database. A field a record leaves out counts as None; a true or false value comes back
        as 1 or 0. A combination no record has is absent."""
        where, args = self._equals_sql(kind, equals)
        self._equals_sql(kind, dict.fromkeys(by, None))  # the same check of each field's name
        columns = ", ".join(f"json_extract(data, '$.{field}')" for field in by)
        sql = f"SELECT {columns}, COUNT(*) FROM records{where} GROUP BY {', '.join(str(n + 1) for n in range(len(by)))}"
        rows = self._remembered(("tally", sql, tuple(args)), lambda: self._c.execute(sql, args).fetchall())
        return {tuple(row[: len(by)]): int(row[len(by)]) for row in rows}

    def unfinished_requests_by_state(self) -> dict[str, int]:
        """How many live requests are in each state but done, counted through the index on the unfinished ones (so the
        finished requests are never walked)."""
        rows = self._remembered(
            ("unfinished requests by state",),
            lambda: self._c.execute(
                "SELECT json_extract(data, '$.state'), COUNT(*) FROM records INDEXED BY request_unfinished "
                "WHERE kind='request' AND deleted=0 AND json_extract(data, '$.state') != 'done' GROUP BY 1"
            ).fetchall(),
        )
        return {str(row[0]): int(row[1]) for row in rows}

    def tally_each(
        self,
        kind: str,
        field: str,
        by: tuple[str, ...],
        equals: dict[str, Any] | None = None,
        among: Iterable[Any] | None = None,
    ) -> dict[Any, dict[tuple[Any, ...], int]]:
        """`tally` for every value of `field` at once, in one grouped count: for each value that some live record of
        the kind has, what `tally(kind, {field: value, **equals}, by)` returns for it. Records that leave `field` out
        are not counted (as `tally` by None is not asked for). With an index on the field and the `by` fields in that
        order, the count reads the index alone, whatever the number of records. With `among`, only those values of the
        field are counted, each found in the index and none of the others walked."""
        where, args = self._equals_sql(kind, equals or {})
        self._equals_sql(kind, dict.fromkeys((field, *by), None))
        columns = ", ".join(f"json_extract(data, '$.{name}')" for name in (field, *by))
        order = ", ".join(str(n + 1) for n in range(len(by) + 1))
        present = f"json_extract(data, '$.{field}') IS NOT NULL"
        if among is not None:
            values = sorted({v for v in among if v is not None})
            if not values:
                # Nothing to count among; an empty IN list with a named index is refused by older SQLite.
                return {}
            present = f"json_extract(data, '$.{field}') IN ({','.join('?' for _ in values)})"
            args = [*args, *values]
        named = _TALLY_EACH_INDEXES.get((kind, field))
        index = f" INDEXED BY {named}" if named else ""
        sql = f"SELECT {columns}, COUNT(*) FROM records{index}{where} AND {present} GROUP BY {order}"
        rows = self._remembered(("tally each", sql, tuple(args)), lambda: self._c.execute(sql, args).fetchall())
        out: dict[Any, dict[tuple[Any, ...], int]] = {}
        for row in rows:
            out.setdefault(row[0], {})[tuple(row[1 : len(by) + 1])] = int(row[len(by) + 1])
        return out

    def project(
        self,
        kind: str,
        fields: tuple[str, ...],
        equals: dict[str, Any] | None = None,
        mentioning: tuple[str, ...] | None = None,
        among: Iterable[str] | None = None,
    ) -> list[tuple[Any, ...]]:
        """Chosen fields of the live records of a kind (those matching `equals`, as `find`), as one row per record in
        id order: the id, then each field's value as the parsed record would give it (None for a field the record
        leaves out; a list or a mapping as the list or mapping), read in the database without parsing a record. With
        `mentioning` (lower-case text), only the records whose stored text holds one of them, in any case, are read:
        for a caller that goes on to check each field, so a record that holds none of them is never one it keeps. With
        `among`, only the records with those ids are looked at."""
        where, args = self._equals_sql(kind, equals or {})
        self._equals_sql(kind, dict.fromkeys(fields, None))
        if mentioning is not None:
            if not mentioning:
                return []
            # A word that holds another ("door code", "code") finds nothing the shorter one doesn't.
            mentioning = tuple(m for m in dict.fromkeys(mentioning) if not any(o != m and o in m for o in mentioning))
            where += " AND (" + " OR ".join("instr(lower(data), ?) > 0" for _ in mentioning) + ")"
            args = [*args, *mentioning]
        if among is not None:
            where += " AND id IN (SELECT value FROM json_each(?))"
            args = [*args, json.dumps(sorted(set(among)))]
        if not equals and mentioning is None and among is None and self._memo is not None:
            table = self._memo.table()
            if (shared := table.get(("shared", kind))) is not None:
                # A kind this read scope has already parsed whole is answered from those records, with no statement.
                return [(r.id, *(r.data.get(name) for name in fields)) for r in shared]
            if (listed := table.get(("list", kind))) is not None and len(listed) <= _READ_WHOLE_ROWS:
                # A short kind already read whole (not parsed) is cheaper to parse than to ask for again.
                whole = [(r["id"], json.loads(r["data"])) for r in listed if not r["deleted"]]
                whole.sort(key=lambda r: (id_number(r[0]) or 0, r[0]))
                return [(record_id, *(data.get(name) for name in fields)) for record_id, data in whole]
        # Fields already projected for the same records in this read scope answer a narrower one with no statement.
        asked = ("projected", kind, where, tuple(args))
        wider = self._memo.table().get(asked) if self._memo is not None else None
        if wider is not None and set(fields) <= set(wider[0]):
            at = [wider[0].index(name) for name in fields]
            return [(row[0], *(_own(row[1 + n]) for n in at)) for row in wider[1]]
        columns = "".join(f", json_extract(data, '$.{name}'), json_type(data, '$.{name}')" for name in fields)
        sql = f"SELECT id{columns} FROM records{where}"
        rows = self._remembered(("project", sql, tuple(args)), lambda: _rows(self._c, sql, args))
        out = []
        for row in rows:
            values = []
            for n in range(len(fields)):
                value, kind_of = row[1 + 2 * n], row[2 + 2 * n]
                if kind_of in ("object", "array"):
                    value = json.loads(value)
                elif kind_of == "true":
                    value = True
                elif kind_of == "false":
                    value = False
                values.append(value)
            out.append((row[0], *values))
        out.sort(key=lambda r: (id_number(r[0]) or 0, r[0]))
        if self._memo is not None and (wider is None or len(fields) > len(wider[0])):
            # The memo keeps its own copy, so a caller that changes the values it was given changes no later answer.
            self._memo.table()[asked] = (fields, [(row[0], *(_own(v) for v in row[1:])) for row in out])
        return out

    def first_entries(self, kind: str, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        """The first ledger entry each of these records ever got (the one that created it), by record id, in a few reads
        however many ids there are (through the index on a record's entries). A record with no entry is left out."""
        wanted = sorted(set(ids))
        found: dict[str, dict[str, Any]] = {}
        for start in range(0, len(wanted), 500):
            chunk = wanted[start : start + 500]
            marks = ",".join("?" for _ in chunk)
            rows = self._remembered(
                ("first entries", kind, tuple(chunk)),
                lambda marks=marks, chunk=chunk: self._c.execute(
                    "SELECT * FROM ledger INDEXED BY ledger_record WHERE kind=? AND record_id IN "
                    f"({marks}) AND seq IN (SELECT MIN(seq) FROM ledger INDEXED BY ledger_record WHERE kind=? "
                    f"AND record_id IN ({marks}) GROUP BY record_id)",
                    [kind, *chunk, kind, *chunk],
                ).fetchall(),
            )
            found.update({r["record_id"]: _ledger_row(r) for r in rows})
        return found

    def entries_on(self, kind: str, field: str, ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
        """The ledger entries that changed one field of each of these records, oldest first, by record id, in a few
        reads however many ids there are (through the index on a record's entries). A record with none is left out."""
        wanted = sorted(set(ids))
        found: dict[str, list[dict[str, Any]]] = {}
        for start in range(0, len(wanted), 500):
            chunk = wanted[start : start + 500]
            marks = ",".join("?" for _ in chunk)
            rows = self._remembered(
                ("entries on", kind, field, tuple(chunk)),
                lambda marks=marks, chunk=chunk: self._c.execute(
                    f"SELECT * FROM ledger INDEXED BY ledger_record WHERE kind=? AND record_id IN ({marks}) "
                    "AND field=? ORDER BY seq",
                    [kind, *chunk, field],
                ).fetchall(),
            )
            for row in rows:
                found.setdefault(row["record_id"], []).append(_ledger_row(row))
        return found

    def sources_of_watched(self, pairs: Iterable[tuple[str, str]]) -> dict[str, tuple[str, str]]:
        """The live saved inputs whose `watched` names one of these (source, key) pairs, each by its id with its pair,
        in a few reads however many pairs there are (through the index on it)."""
        by_source: dict[str, list[str]] = {}
        for source, key in set(pairs):
            by_source.setdefault(source, []).append(key)
        pair_of: dict[str, tuple[str, str]] = {}
        for source, keys in sorted(by_source.items()):
            keys.sort()
            for start in range(0, len(keys), 500):
                chunk = keys[start : start + 500]
                marks = ",".join("?" for _ in chunk)
                rows = self._remembered(
                    ("sources watched", source, tuple(chunk)),
                    lambda marks=marks, chunk=chunk, source=source: self._c.execute(
                        "SELECT id, json_extract(data, '$.watched.key') FROM records INDEXED BY source_watched "
                        "WHERE kind='source' AND deleted=0 AND json_extract(data, '$.watched.source') = ? "
                        f"AND json_extract(data, '$.watched.key') IN ({marks})",
                        [source, *chunk],
                    ).fetchall(),
                )
                pair_of.update({row[0]: (source, row[1]) for row in rows})
        return pair_of

    def made_from(self, sources: Iterable[str]) -> list[Stored]:
        """The live to-dos, facts, notes and questions made from any of these saved inputs, in id order within a kind,
        in a few reads however many inputs there are (through the index on what a record was made from)."""
        wanted = sorted(set(sources))
        found: list[Stored] = []
        for start in range(0, len(wanted), 500):
            chunk = wanted[start : start + 500]
            marks = ",".join("?" for _ in chunk)
            rows = self._remembered(
                ("made from", tuple(chunk)),
                lambda marks=marks, chunk=chunk: self._c.execute(
                    f"SELECT * FROM records INDEXED BY made_from WHERE {MADE_KINDS} AND deleted=0 "
                    f"AND {MADE_FROM} IN ({marks})",
                    chunk,
                ).fetchall(),
            )
            for kind in {r["kind"] for r in rows}:
                self._seen(kind, [r for r in rows if r["kind"] == kind])
            found += self._parsed_rows(rows)
        return sorted(found, key=lambda s: (s.kind, id_number(s.id) or 0, s.id))

    def snapshots_after(self, message_ids: Iterable[str]) -> list[Stored]:
        """The live snapshots of the messages whose thread began with one of these Message-IDs, as the first id each
        says it follows, in id order (through the index on it)."""
        wanted = tuple(sorted(set(message_ids)))
        marks = ",".join("?" for _ in wanted)
        first = "json_extract(data, '$.message.references[0]')"
        rows = self._remembered(
            ("snapshots after", wanted),
            lambda: self._c.execute(
                "SELECT * FROM records INDEXED BY snapshot_thread WHERE kind='snapshot' AND deleted=0 "
                f"AND {first} IS NOT NULL AND {first} IN ({marks})",
                wanted,
            ).fetchall(),
        )
        self._seen("snapshot", rows)
        return sorted(self._parsed_rows(rows), key=lambda s: (id_number(s.id) or 0, s.id))

    def snapshots_from(self, address: str, first: str, last: str) -> list[Stored]:
        """The live snapshots of messages received from `first` to `last` (days, as each message's own time gives its
        day) whose sender line holds this address, in id order: found through the index on the day, and only those of
        the sender are read."""
        day = "substr(json_extract(data, '$.message.received'), 1, 10)"
        rows = self._remembered(
            ("snapshots from", address, first, last),
            lambda: self._c.execute(
                "SELECT * FROM records INDEXED BY snapshot_received WHERE kind='snapshot' AND deleted=0 "
                f"AND {day} >= ? AND {day} <= ? AND instr(lower(json_extract(data, '$.message.sender')), ?) > 0",
                (first, last, address.lower()),
            ).fetchall(),
        )
        self._seen("snapshot", rows)
        return sorted(self._parsed_rows(rows), key=lambda s: (id_number(s.id) or 0, s.id))

    def requests_of_watched(self, pairs: Iterable[tuple[str, str]]) -> dict[tuple[str, str], list[Stored]]:
        """The live requests made for each watched item, by its (source, key) pair, in a few reads however many pairs
        there are: the saved items whose `watched` names the pair (through the index on it), then the requests made
        for those items (through the index on a request's source). Within a pair they are in id order. A pair no
        request was made for is left out."""
        pair_of = self.sources_of_watched(pairs)
        wanted = sorted(pair_of)
        found: dict[tuple[str, str], list[Stored]] = {}
        for start in range(0, len(wanted), 500):
            chunk = wanted[start : start + 500]
            marks = ",".join("?" for _ in chunk)
            rows = self._remembered(
                ("requests of sources", tuple(chunk)),
                lambda marks=marks, chunk=chunk: self._c.execute(
                    "SELECT * FROM records INDEXED BY request_source WHERE kind='request' AND deleted=0 "
                    f"AND json_extract(data, '$.source') IN ({marks})",
                    chunk,
                ).fetchall(),
            )
            self._seen("request", rows)
            for row in rows:
                stored = self._stored(row)
                found.setdefault(pair_of[stored.data["source"]], []).append(stored)
        for requests in found.values():
            requests.sort(key=lambda s: (id_number(s.id) or 0, s.id))
        return found

    def latest_by(
        self, kind: str, group_field: str, time_field: str, only: tuple[str, tuple[str, ...]] | None = None
    ) -> dict[Any, Stored]:
        """For each value of `group_field`, the live record of the kind with the latest `time_field` (the higher id on a
        tie), found through an index on the group and the time: each group costs one lookup, however many records it
        holds. A record with no group value is left out. Only the combinations in `engine.storage.db.LATEST_BY` can be
        asked for; any other is refused, never answered with a scan. `id` as the time field is the order the records
        were made in (the order of `find`'s list). With `only` (a field and the values it may have)
        each group's newest record among those that have one of the values is found: a record of another value is
        stepped over on the index, so a group whose newest records are of other values costs a step each."""
        index = LATEST_BY.get((kind, group_field, time_field))
        if index is None:
            raise StoreError(f"{kind} has no index to find the latest by {group_field} and {time_field}")
        self._timestamp_field(kind, group_field)
        self._timestamp_field(kind, time_field)
        group = f"json_extract(data, '$.{group_field}')"
        in_r = f"json_extract(r.data, '$.{group_field}')"
        when_r = (
            "CAST(substr(r.id, instr(r.id, '-') + 1) AS INTEGER)"
            if time_field == "id"
            else f"json_extract(r.data, '$.{time_field}')"
        )
        keep_args: list[Any] = []
        keep = ""
        if only is not None:
            self._timestamp_field(kind, only[0])
            keep = f" AND json_extract(r.data, '$.{only[0]}') IN ({','.join('?' for _ in only[1])})"
            keep_args = list(only[1])
        base = f"FROM records INDEXED BY {index} WHERE kind='{kind}' AND deleted=0"
        # The groups are walked one at a time (each next group is an index lookup past the last), and each group's
        # newest record is the first of its entries in time order from the end of the same index.
        sql = (
            f"WITH RECURSIVE g(v) AS (SELECT MIN({group}) {base} UNION ALL "
            f"SELECT (SELECT MIN({group}) {base} AND {group} > g.v) FROM g WHERE g.v IS NOT NULL) "
            f"SELECT (SELECT r.rowid FROM records AS r INDEXED BY {index} WHERE r.kind='{kind}' AND r.deleted=0 "
            f"AND {in_r} = g.v{keep} ORDER BY {when_r} DESC, r.id DESC LIMIT 1) FROM g WHERE g.v IS NOT NULL"
        )
        rowids = self._remembered(
            ("latest by", sql, tuple(keep_args)),
            lambda: [r[0] for r in self._c.execute(sql, keep_args).fetchall() if r[0] is not None],
        )
        marks = ",".join("?" for _ in rowids)
        rows = self._c.execute(f"SELECT * FROM records WHERE rowid IN ({marks})", rowids).fetchall() if rowids else []
        out = {}
        for row in rows:
            stored = self._stored(row)
            out[stored.data.get(group_field)] = stored
        return out

    def since(self, kind: str, field: str, date: str, excluding: Collection[str] = ()) -> list[Stored]:
        """Live records of a kind whose time field starts on or after a yyyy-mm-dd date (as written, so a time with an
        offset can be a day off at the edge: the caller checks the exact moment), found in the database. The records
        whose id is in `excluding` are left out before any is parsed."""
        self._timestamp_field(kind, field)
        named = _SINCE_INDEXES.get((kind, field))
        index = f" INDEXED BY {named}" if named else ""
        rows = self._c.execute(
            f"SELECT * FROM records{index} WHERE kind={_literal(kind)} AND deleted=0 "
            f"AND substr(json_extract(data, '$.{field}'), 1, 10) >= ?",
            (date,),
        ).fetchall()
        return sorted(
            (self._stored(r) for r in rows if r["id"] not in excluding), key=lambda s: (id_number(s.id) or 0, s.id)
        )

    def shared_since(self, kind: str, field: str, date: str) -> list[Stored]:
        """`since`, read once for a whole read scope: every caller in the scope gets the same records, so none of them
        may change what it gets. Outside a read scope the records are the caller's own."""
        self._timestamp_field(kind, field)
        named = _SINCE_INDEXES.get((kind, field))
        index = f" INDEXED BY {named}" if named else ""
        if self._memo is not None:
            # Records read in this scope from an earlier date answer a later one, from that date on.
            table = self._memo.table()
            earlier = [d for d in table.get(("since dates", kind, field), ()) if d <= date]
            if earlier and ("since", kind, field, earlier[0]) in table:
                wider = self._parsed_rows(table[("since", kind, field, earlier[0])])
                # A value's first ten characters are on or after a ten-character date exactly when the whole value
                # is, so this keeps what the query's own comparison keeps.
                if len(date) == 10 and all(isinstance(r.data.get(field), str) for r in wider):
                    kept = [r for r in wider if r.data[field] >= date]
                    return sorted(kept, key=lambda s: (id_number(s.id) or 0, s.id))
            table.setdefault(("since dates", kind, field), []).append(date)
        rows = self._remembered(
            ("since", kind, field, date),
            lambda: self._c.execute(
                f"SELECT * FROM records{index} WHERE kind={_literal(kind)} AND deleted=0 "
                f"AND substr(json_extract(data, '$.{field}'), 1, 10) >= ?",
                (date,),
            ).fetchall(),
        )
        return sorted(self._parsed_rows(rows), key=lambda s: (id_number(s.id) or 0, s.id))

    def snapshots_received_since(self, date: str) -> list[Stored]:
        """Live mail snapshots whose message arrived on or after a yyyy-mm-dd date (as written, so a time with an offset
        can be a day off at the edge: the caller checks the exact moment), found through an index."""
        rows = self._remembered(
            ("snapshots received", date),
            lambda: self._c.execute(
                "SELECT * FROM records INDEXED BY snapshot_received WHERE kind='snapshot' AND deleted=0 "
                "AND substr(json_extract(data, '$.message.received'), 1, 10) >= ?",
                (date,),
            ).fetchall(),
        )
        self._seen("snapshot", rows)
        return sorted((self._stored(r) for r in rows), key=lambda s: (id_number(s.id) or 0, s.id))

    def marked(self, kind: str, field: str) -> list[Stored]:
        """Live records of a kind whose top-level field holds a value (is not null), found through an index, so a
        kind with many records and a few marked ones is read in proportion to the marked ones. Only the pairs in
        `engine.storage.db.MARKED` can be asked for; any other is refused, never answered with a scan."""
        if (kind, field) not in MARKED:
            raise StoreError(f"{kind}.{field} has no index to look up marked records by")
        rows = self._remembered(
            ("marked", kind, field),
            lambda: self._c.execute(
                f"SELECT * FROM records INDEXED BY marked_{kind}_{field} WHERE kind='{kind}' AND deleted=0 "
                f"AND json_extract(data, '$.{field}') IS NOT NULL"
            ).fetchall(),
        )
        self._seen(kind, rows)
        return sorted(self._parsed_rows(rows), key=lambda s: (id_number(s.id) or 0, s.id))

    def sent_recipients(self) -> list[tuple[str, list[dict[str, Any]]]]:
        """The id and the recipients of each live act that went out to someone, read through an index that holds only
        those: an act that went to nobody (a message filed, a calendar entry) is never looked at."""
        rows = self._remembered(
            ("sent recipients",),
            lambda: self._c.execute(
                "SELECT id, json_extract(data, '$.target.recipients') FROM records INDEXED BY act_sent_to"
                " WHERE kind='act' AND deleted=0 AND json_extract(data, '$.status') = 'sent'"
                " AND json_array_length(data, '$.target.recipients') > 0"
            ).fetchall(),
        )
        return [(row[0], json.loads(row[1])) for row in rows]

    def flagged(self, kind: str, field: str, key: str) -> list[Stored]:
        """Live records of a kind whose `field.key` is true, found through an index (only the triples in
        `engine.storage.db.FLAGGED`; any other is refused, never answered with a scan)."""
        if (kind, field, key) not in FLAGGED:
            raise StoreError(f"{kind}.{field}.{key} has no index to look up flagged records by")
        rows = self._remembered(
            ("flagged", kind, field, key),
            lambda: self._c.execute(
                f"SELECT * FROM records INDEXED BY flagged_{kind}_{field}_{key} WHERE kind='{kind}' AND deleted=0 "
                f"AND json_extract(data, '$.{field}.{key}') = 1"
            ).fetchall(),
        )
        self._seen(kind, rows)
        return sorted(self._parsed_rows(rows), key=lambda s: (id_number(s.id) or 0, s.id))

    def requests_unfinished(self) -> list[Stored]:
        """Live requests in any state but done (waiting, running, in review, stopped or failed), found through an
        index."""
        rows = self._remembered(
            ("requests unfinished",),
            lambda: self._c.execute(
                "SELECT * FROM records INDEXED BY request_unfinished WHERE kind='request' AND deleted=0 "
                "AND json_extract(data, '$.state') != 'done'"
            ).fetchall(),
        )
        self._seen("request", rows)
        return sorted(self._parsed_rows(rows), key=lambda s: (id_number(s.id) or 0, s.id))

    def requests_listed(self, since: str) -> list[Stored]:
        """The live requests a list of results can show: those in any state but done, and those made on or after the day
        `since` (yyyy-mm-dd), without the requests waiting or running that nobody has dismissed (work in progress, which
        a backlog is made of): those are chosen in the database and never parsed. A request that may be one of the rest
        is always given, so a caller that goes on to leave out the work in progress gets what `requests_unfinished` and
        `shared_since` would have kept. The records are shared by the read scope, so none of them may be changed."""
        rows = self.requests_listed_rows(since)
        return sorted(self._parsed_rows(rows), key=lambda s: (id_number(s.id) or 0, s.id))

    def requests_listed_newest_first(self, since: str, chunk: int = 50) -> Iterator[Stored]:
        """The same requests as `requests_listed`, newest first, each parsed only when the caller asks for it, so a
        reader that stops at the first one it wants parses no more than a chunk past it."""
        rows = self.requests_listed_rows(since)
        for start in range(0, len(rows), chunk):
            yield from self._parsed_rows(rows[start : start + chunk])

    def requests_listed_rows(self, since: str) -> list[sqlite3.Row]:
        """The rows `requests_listed` parses, newest first, unparsed."""
        in_progress = (
            "(json_extract(data, '$.state') IN ('queued', 'running') "
            "AND (json_extract(data, '$.dismissed') IS NULL OR json_extract(data, '$.dismissed') = 0))"
        )
        rows = self._remembered(
            ("requests listed", since),
            lambda: [
                *self._c.execute(
                    "SELECT * FROM records INDEXED BY request_unfinished WHERE kind='request' AND deleted=0 "
                    f"AND json_extract(data, '$.state') != 'done' AND NOT {in_progress}"
                ).fetchall(),
                *self._c.execute(
                    "SELECT * FROM records INDEXED BY request_created WHERE kind='request' AND deleted=0 "
                    f"AND substr(json_extract(data, '$.created_at'), 1, 10) >= ? AND NOT {in_progress}",
                    (since,),
                ).fetchall(),
            ],
        )
        self._seen("request", rows)
        unique = {row["id"]: row for row in rows}
        return sorted(unique.values(), key=lambda r: (id_number(r["id"]) or 0, r["id"]), reverse=True)

    def requests_unfinished_reusing(self, parsed: dict[str, Stored]) -> list[Stored]:
        """`requests_unfinished`, for a caller that reads the queue again and again: a request at the same version as
        the one in `parsed` (the previous answer, by id) is that same record, not parsed again, so a step costs the
        requests that changed. `parsed` is replaced by this answer. The records are the caller's to read and never
        change, as the same ones come back next time."""
        rows = _rows(
            self._c,
            "SELECT * FROM records INDEXED BY request_unfinished WHERE kind='request' AND deleted=0 "
            "AND json_extract(data, '$.state') != 'done'",
        )
        found: dict[str, Stored] = {}
        for row in rows:
            held = parsed.get(row["id"])
            found[row["id"]] = held if held is not None and held.version == row["version"] else self._stored(row)
        parsed.clear()
        parsed.update(found)
        return sorted(found.values(), key=lambda s: (id_number(s.id) or 0, s.id))

    def knowledge_uses(self) -> tuple[dict[str, int], list[tuple[str, Any]]]:
        """What the runs' knowledge logs say, counted in the database without reading a run: for each piece of
        knowledge, how many runs were given it, and one (piece, run's start) pair for each run that applied it (a rule
        its log counts as applied, or a piece its change cites). Only runs with a log are counted."""
        logged = "json_extract(r.data, '$.knowledge') IS NOT NULL AND json_extract(r.data, '$.knowledge') != '{}'"

        def read() -> tuple[dict[str, int], list[tuple[str, Any]]]:
            given = self._c.execute(
                "SELECT value, COUNT(*) FROM (SELECT DISTINCT r.id AS run, j.value AS value FROM records AS r, "
                "json_each(json_extract(r.data, '$.knowledge.given')) AS j WHERE r.kind='run' AND r.deleted=0 "
                f"AND {logged}) GROUP BY value"
            ).fetchall()
            used = self._c.execute(
                "SELECT u.entry, json_extract(r.data, '$.started_at') FROM (SELECT r.id AS run, j.value AS entry "
                "FROM records AS r, json_each(json_extract(r.data, '$.knowledge.rules_applied')) AS j "
                "WHERE r.kind='run' AND r.deleted=0 UNION SELECT json_extract(c.data, '$.run'), j.value "
                "FROM records AS c, json_each(json_extract(c.data, '$.applied')) AS j WHERE c.kind='changeset' "
                "AND c.deleted=0 AND json_extract(c.data, '$.run') IS NOT NULL "
                "AND json_extract(c.data, '$.run') != '') "
                "AS u JOIN records AS r ON r.kind='run' AND r.id = u.run AND r.deleted=0 "
                f"AND {logged}"
            ).fetchall()
            return {row[0]: int(row[1]) for row in given}, [(row[0], row[1]) for row in used]

        return self._remembered(("knowledge uses",), read)

    def requests_of_changesets(self, changeset_ids: Iterable[str]) -> list[Stored]:
        """The live requests whose change is one of these, in id order, found through the index on their change."""
        wanted = sorted(set(changeset_ids))
        found: list[Stored] = []
        for start in range(0, len(wanted), 500):
            chunk = wanted[start : start + 500]
            marks = ",".join("?" for _ in chunk)
            rows = self._remembered(
                ("requests of changesets", tuple(chunk)),
                lambda marks=marks, chunk=chunk: self._c.execute(
                    "SELECT * FROM records INDEXED BY request_changeset WHERE kind='request' AND deleted=0 "
                    f"AND json_extract(data, '$.changeset') IN ({marks})",
                    chunk,
                ).fetchall(),
            )
            self._seen("request", rows)
            found += [self._stored(r) for r in rows]
        return sorted(found, key=lambda s: (id_number(s.id) or 0, s.id))

    def changesets_without_ops(self) -> set[str]:
        """The ids of the live changes that recorded no op and were applied, found through an index on the changes
        that recorded none."""
        rows = self._remembered(
            ("changesets without ops",),
            lambda: self._c.execute(
                "SELECT id FROM records INDEXED BY changeset_no_ops WHERE kind='changeset' AND deleted=0 "
                "AND json_array_length(json_extract(data, '$.ops')) = 0 AND json_extract(data, '$.status') = 'applied'"
            ).fetchall(),
        )
        return {row[0] for row in rows}

    def requests_unfinished_for(self, intakes: Iterable[str]) -> list[Stored]:
        """The live unfinished requests (as `requests_unfinished`) that a source's intake made (those of these intakes),
        and those of mail that arrived from now on (made from an outside input, queued or running, and part of no
        intake), found through the same index, so the other unfinished requests are not read into memory."""
        values = sorted(set(intakes))
        marks = ",".join("?" for _ in values)
        if self._memo is not None and (whole := self._memo.table().get(("requests unfinished",))) is not None:
            # Every unfinished request is already read in this scope: choose from it, without another read.
            wanted = set(values)
            chosen = []
            for row in whole:
                data = json.loads(row["data"])
                intake = data.get("intake")
                if intake in wanted or (
                    data.get("origin") == "input" and data.get("state") in ("queued", "running") and not intake
                ):
                    chosen.append(self._stored(row))
            return sorted(chosen, key=lambda s: (id_number(s.id) or 0, s.id))
        rows = self._remembered(
            ("requests unfinished for", tuple(values)),
            lambda: self._c.execute(
                "SELECT * FROM records INDEXED BY request_unfinished WHERE kind='request' AND deleted=0 "
                "AND json_extract(data, '$.state') != 'done' AND (json_extract(data, '$.intake') IN "
                f"({marks}) OR (json_extract(data, '$.origin') = 'input' AND json_extract(data, '$.state') IN "
                "('queued', 'running') AND (json_extract(data, '$.intake') IS NULL "
                "OR json_extract(data, '$.intake') = '')))",
                values,
            ).fetchall(),
        )
        self._seen("request", rows)
        return sorted(self._parsed_rows(rows), key=lambda s: (id_number(s.id) or 0, s.id))

    def requests_of_intakes(self, intakes: Iterable[str]) -> list[Stored]:
        """The live requests (in any state) that these sources' intakes made, in id order, found through the index on a
        request's intake: the requests of other sources' intakes are never read."""
        values = sorted(set(intakes))
        found: list[Stored] = []
        for start in range(0, len(values), 500):
            chunk = values[start : start + 500]
            marks = ",".join("?" for _ in chunk)
            rows = self._remembered(
                ("requests of intakes", tuple(chunk)),
                lambda marks=marks, chunk=chunk: self._c.execute(
                    "SELECT * FROM records INDEXED BY request_intake_state WHERE kind='request' AND deleted=0 "
                    f"AND json_extract(data, '$.intake') IN ({marks})",
                    chunk,
                ).fetchall(),
            )
            self._seen("request", rows)
            found += self._parsed_rows(rows)
        return sorted(found, key=lambda s: (id_number(s.id) or 0, s.id))

    def requests_in_play(self) -> list[Stored]:
        """Live requests that aren't finished (any state but done), those that have a change, and the person's
        questions to the assistant (task `ask`, which stay on Today until read): what the queue and the lists of work in
        progress read, in place of every request ever made."""
        found = {r.id: r for r in self.requests_unfinished()}
        for request in self.marked("request", "changeset"):
            found.setdefault(request.id, request)
        asked = self._remembered(
            ("requests asked",),
            lambda: self._c.execute(
                "SELECT * FROM records INDEXED BY request_asked WHERE kind='request' AND deleted=0 "
                "AND json_extract(data, '$.task') = 'ask'"
            ).fetchall(),
        )
        self._seen("request", asked)
        for row in asked:
            found.setdefault(row["id"], self._parsed(row))
        return sorted(found.values(), key=lambda s: (id_number(s.id) or 0, s.id))

    #: What an op of a change may be for the change to be one that only adds to-dos and drafts for a look.
    _LOOKED_OVER_OPS = "('action.add', 'text.draft', 'report.draft', 'text.propose')"

    #: A request in review, not dismissed, whose change is not reviewed, has every step applied and a to-do or draft
    #: for each, and added no to-do that an earlier change had first (that one would list as merged, not added).
    _LOOKED_OVER_REQUEST = (
        "(json_extract(r.data, '$.state') = 'review' "
        "AND json_extract(r.data, '$.dismissed') IS NOT 1 AND json_extract(r.data, '$.changeset') IS NOT NULL "
        "AND EXISTS (SELECT 1 FROM records c WHERE c.kind='changeset' AND c.deleted=0 "
        "AND c.id = json_extract(r.data, '$.changeset') AND json_extract(c.data, '$.reviewed') IS NOT 1 "
        "AND NOT EXISTS (SELECT 1 FROM json_each(c.data, '$.ops') o WHERE json_extract(o.value, '$.status') "
        f"!= 'applied' OR json_extract(o.value, '$.op.op') NOT IN {_LOOKED_OVER_OPS}) "
        "AND EXISTS (SELECT 1 FROM json_each(c.data, '$.ops') o) "
        "AND NOT EXISTS (SELECT 1 FROM json_each(c.data, '$.ops') o "
        "CROSS JOIN ledger AS l INDEXED BY ledger_record "
        "ON l.kind='action' AND l.record_id = json_extract(o.value, '$.records[0].id') "
        "WHERE json_extract(o.value, '$.op.op') = 'action.add' "
        "AND l.seq = (SELECT MIN(m.seq) FROM ledger AS m INDEXED BY ledger_record "
        "WHERE m.kind='action' AND m.record_id = l.record_id) AND l.changeset IS NOT c.id)))"
    )

    def looked_over_changes(self) -> dict[str, str]:
        """The changes that only wait for the person's look and whose every item is a to-do or a draft that was applied,
        each with the request that made it (a request in review that nobody dismissed, its change not reviewed): by the
        change's id. A to-do such a change added to one that already had its first entry in another change is left out
        (it would be listed as merged, not added). Found in the database with no record parsed, in the same read as
        the unfinished requests when this read scope has not made that read yet."""
        flagged = self._unfinished_flagged()
        if flagged is not None:
            return {row["lo_cs"]: row["id"] for row in flagged if row["lo_cs"] is not None}
        rows = self._remembered(
            ("looked over changes",),
            lambda: self._c.execute(
                "SELECT json_extract(r.data, '$.changeset'), r.id FROM records AS r INDEXED BY request_unfinished "
                f"WHERE r.kind='request' AND r.deleted=0 AND json_extract(r.data, '$.state') != 'done' "
                f"AND {self._LOOKED_OVER_REQUEST}"
            ).fetchall(),
        )
        return {row[0]: row[1] for row in rows}

    def _unfinished_flagged(self) -> list[sqlite3.Row] | None:
        """Every unfinished request's row (what `requests_unfinished` reads) with two more columns, `lo_only` (its
        change only waits for a look, `_ONLY_LOOKED_OVER`) and `lo_cs` (its change id when `looked_over_changes` lists
        it), read in one statement and also kept as `requests_unfinished`'s read, so the readers that follow cost no
        more statements than before. None when this scope has already made the plain read (or has no scope)."""
        if self._memo is None:
            return None
        table = self._memo.table()
        if (found := table.get(("requests unfinished flagged",))) is not None:
            return found
        if ("requests unfinished",) in table:
            return None
        rows = self._c.execute(
            f"SELECT r.*, CASE WHEN {self._ONLY_LOOKED_OVER} THEN 1 ELSE 0 END AS lo_only, "
            f"CASE WHEN {self._LOOKED_OVER_REQUEST} THEN json_extract(r.data, '$.changeset') END AS lo_cs "
            "FROM records AS r INDEXED BY request_unfinished WHERE r.kind='request' AND r.deleted=0 "
            "AND json_extract(r.data, '$.state') != 'done'"
        ).fetchall()
        table[("requests unfinished flagged",)] = rows
        table[("requests unfinished",)] = rows
        return rows

    #: A request in review that only has its change to be looked over: the change is marked reviewed, or its steps are
    #: all applied, none refused or held, none a question (which may be put on a line of its own), at least one to look
    #: over, and the request redoes no earlier one. Such a request adds no line to Today (its batch is Handled's), so
    #: a read that builds Today's lines can leave it unread (it is still found by its id or its change).
    _ONLY_LOOKED_OVER = (
        "(json_extract(r.data, '$.state') = 'review' AND json_extract(r.data, '$.task') IS NOT 'ask' "
        "AND json_extract(r.data, '$.changeset') IS NOT NULL AND EXISTS (SELECT 1 FROM records c "
        "WHERE c.kind='changeset' AND c.id = json_extract(r.data, '$.changeset') AND c.deleted=0 AND ("
        "json_extract(c.data, '$.reviewed') = 1 OR (json_extract(r.data, '$.previous') IS NULL "
        "AND json_extract(r.data, '$.dismissed') IS NOT 1 "
        "AND NOT EXISTS (SELECT 1 FROM json_each(c.data, '$.ops') o WHERE "
        "json_extract(o.value, '$.status') IN ('held', 'refused') "
        "OR json_extract(o.value, '$.op.op') = 'question.add') "
        "AND EXISTS (SELECT 1 FROM json_each(c.data, '$.ops') o WHERE json_extract(o.value, '$.status') = 'applied' "
        "AND json_extract(o.value, '$.op.op') IN ('action.add', 'text.draft', 'report.draft', 'text.propose'))))))"
    )

    def requests_awaiting(self, leaving_looked_over: bool = False) -> list[Stored]:
        """The live requests in play (`requests_in_play`) that are not finished: those in any state but done, and the
        person's questions to the assistant. A finished request that only has a change is left out (it is read
        through its change, `request_in_play` or `requests_of_changesets`), so the cost doesn't grow with history.
        With `leaving_looked_over`, a request in review whose change only waits for a look is left out too, as it adds
        no line to Today however many wait; it is still read by its id or its change."""
        if leaving_looked_over:
            flagged = self._unfinished_flagged()
            rows = (
                [row for row in flagged if not row["lo_only"]]
                if flagged is not None
                else self._remembered(
                    ("requests unfinished without looked over",),
                    lambda: self._c.execute(
                        "SELECT * FROM records AS r INDEXED BY request_unfinished "
                        "WHERE r.kind='request' AND r.deleted=0 "
                        f"AND json_extract(r.data, '$.state') != 'done' AND NOT {self._ONLY_LOOKED_OVER}"
                    ).fetchall(),
                )
            )
            self._seen("request", rows)
            found = {r.id: r for r in self._parsed_rows(rows)}
        else:
            found = {r.id: r for r in self.requests_unfinished()}
        asked = self._remembered(
            ("requests asked",),
            lambda: self._c.execute(
                "SELECT * FROM records INDEXED BY request_asked WHERE kind='request' AND deleted=0 "
                "AND json_extract(data, '$.task') = 'ask'"
            ).fetchall(),
        )
        self._seen("request", asked)
        for row in asked:
            found.setdefault(row["id"], self._parsed(row))
        return sorted(found.values(), key=lambda s: (id_number(s.id) or 0, s.id))

    def request_in_play(self, request_id: str) -> Stored | None:
        """One live request, only if `requests_in_play` would list it."""
        found = self.get("request", request_id)
        if found is None:
            return None
        data = found.data
        if data.get("state") != "done" or data.get("changeset") is not None or data.get("task") == "ask":
            return found
        return None

    def request_sources_of_origin(self, origin: str) -> set[str]:
        """The sources of the requests in play (`requests_in_play`) that have this origin, found in the database with no
        request read or parsed."""
        mark = f'"origin":{dumps(origin)}'
        rows = self._remembered(
            ("request sources of origin", origin),
            lambda: self._c.execute(
                "SELECT DISTINCT json_extract(data, '$.source') FROM records WHERE kind='request' AND deleted=0 "
                "AND instr(data, ?) > 0 AND json_extract(data, '$.origin') = ? "
                "AND json_extract(data, '$.source') IS NOT NULL AND json_extract(data, '$.source') != '' "
                "AND (json_extract(data, '$.state') != 'done' OR json_extract(data, '$.changeset') IS NOT NULL "
                "OR json_extract(data, '$.task') = 'ask')",
                (mark, origin),
            ).fetchall(),
        )
        return {str(row[0]) for row in rows}

    def shared_mentioning(self, kind: str, text: str) -> list[Stored]:
        """The live records of a kind whose stored text holds this text, found in the database and shared by the read
        scope like `shared_list` (none of them may be changed): the others are never read or parsed. A record that
        passes may hold the text anywhere in it, so the caller checks the value as it would on any record."""
        read = self._memo.table().get(("list", kind)) if self._memo is not None else None

        def holding() -> list[Any]:
            if read is not None:  # the scope has read the whole kind already: nothing more is asked of the file
                return [r for r in read if not r["deleted"] and text in r["data"]]
            sql = "SELECT * FROM records WHERE kind=? AND deleted=0 AND instr(data, ?) > 0"
            return self._c.execute(sql, (kind, text)).fetchall()

        rows = self._remembered(("mentioning", kind, text), holding)
        self._seen(kind, rows)
        return sorted(self._parsed_rows(rows), key=lambda s: (id_number(s.id) or 0, s.id))

    def runs_with_cost(self) -> list[Stored]:
        """The live runs that name a cost other than zero, selected in the database: the runs without one (the most of
        a long history) are never read or parsed."""
        rows = self._remembered(
            ("runs with cost",),
            lambda: self._c.execute(
                "SELECT * FROM records INDEXED BY run_with_cost WHERE kind='run' AND deleted=0 "
                "AND json_extract(data, '$.cost_usd') IS NOT NULL "
                "AND json_extract(data, '$.cost_usd') != 0"
            ).fetchall(),
        )
        self._seen("run", rows)
        return sorted(self._parsed_rows(rows), key=lambda s: (id_number(s.id) or 0, s.id))

    def referring(self, kind: str, field: str, values: Iterable[str], *, many: bool = False) -> list[tuple[str, str]]:
        """(record id, value) for each live record of a kind whose top-level `field` is one of the values (or, with
        `many`, a list that holds one), matched in the database, so no record is read or parsed. A record that holds
        several of the values comes back once for each."""
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", field):
            raise StoreError(f"{kind} has no field {field!r} to look up by")
        wanted = sorted(set(values))
        found: list[tuple[str, str]] = []
        for start in range(0, len(wanted), 500):
            chunk = wanted[start : start + 500]
            marks = ",".join("?" for _ in chunk)
            if (kind, field) in REFERRING and REFERRING[(kind, field)] == many:
                # The pair has an index (`REFERRING`): its condition is written out the way the index has it.
                condition = referring_condition(kind, field)
                if many:
                    sql = (
                        f"SELECT r.id, j.value FROM records r INDEXED BY referring_{kind}_{field}, "
                        f"json_each(r.data, '$.{field}') j "
                        f"WHERE {condition.replace('data', 'r.data')} AND j.value IN ({marks})"
                    )
                    args = list(chunk)
                else:
                    sql = (
                        f"SELECT id, json_extract(data, '$.{field}') FROM records INDEXED BY referring_{kind}_{field} "
                        f"WHERE {condition} "
                        f"AND json_extract(data, '$.{field}') IN ({marks})"
                    )
                    args = list(chunk)
            elif many:
                sql = (
                    "SELECT r.id, j.value FROM records r, json_each(r.data, ?) j WHERE r.kind=? AND r.deleted=0 "
                    f"AND json_type(r.data, ?) = 'array' AND j.value IN ({marks})"
                )
                args = [f"$.{field}", kind, f"$.{field}", *chunk]
            else:
                sql = (
                    f"SELECT id, json_extract(data, ?) FROM records WHERE kind=? AND deleted=0 "
                    f"AND json_extract(data, ?) IN ({marks})"
                )
                args = [f"$.{field}", kind, f"$.{field}", *chunk]
            rows = self._remembered(
                ("referring", sql, tuple(args)), lambda sql=sql, args=args: self._c.execute(sql, args).fetchall()
            )
            found.extend((row[0], row[1]) for row in rows)
        return found

    def shared_mentioning_any(self, kind: str, texts: Iterable[str]) -> list[Stored]:
        """The live records of a kind whose stored text holds any of these texts, found in the database in as few
        reads as there are fifty texts and shared by the read scope like `shared_mentioning` (none of them may be
        changed): the others are never read or parsed. The caller checks each value as it would on any record."""
        wanted = sorted(set(texts))
        found: dict[str, Stored] = {}
        for start in range(0, len(wanted), 50):
            chunk = wanted[start : start + 50]
            condition = " OR ".join("instr(data, ?) > 0" for _ in chunk)
            rows = self._remembered(
                ("mentioning any", kind, tuple(chunk)),
                lambda condition=condition, chunk=chunk: self._c.execute(
                    f"SELECT * FROM records WHERE kind=? AND deleted=0 AND ({condition})", (kind, *chunk)
                ).fetchall(),
            )
            self._seen(kind, rows)
            found.update({r.id: r for r in self._parsed_rows(rows)})
        return sorted(found.values(), key=lambda s: (id_number(s.id) or 0, s.id))

    def latest(self, kind: str, field: str, limit: int) -> list[Stored]:
        """The newest live records of a kind by a time field, newest first, at most `limit` (through the index on the
        time where there is one: only the newest are read)."""
        self._timestamp_field(kind, field)
        named = _LATEST_INDEXES.get((kind, field))
        index = f" INDEXED BY {named}" if named else ""
        rows = self._c.execute(
            f"SELECT * FROM records{index} WHERE kind={_literal(kind)} AND deleted=0 "
            f"ORDER BY json_extract(data, '$.{field}') DESC, id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [self._stored(r) for r in rows]

    def runs_of_account(self, provider: str, limit: int, tier: str | None = None) -> list[Stored]:
        """One account's newest runs (in one tier, given `tier`), newest first, at most `limit`, read through the index
        on the account, the tier and the start time: other accounts' and tiers' runs are never read, and the cost
        doesn't grow with the history."""
        if tier is None:
            query = (
                "SELECT * FROM records INDEXED BY run_provider_started WHERE kind='run' AND deleted=0 "
                "AND json_extract(data, '$.provider') = ? ORDER BY json_extract(data, '$.started_at') DESC LIMIT ?"
            )
            rows = self._c.execute(query, (provider, limit)).fetchall()
        else:
            query = (
                "SELECT * FROM records INDEXED BY run_provider_tier_started WHERE kind='run' AND deleted=0 "
                "AND json_extract(data, '$.provider') = ? AND json_extract(data, '$.tier') = ? "
                "ORDER BY json_extract(data, '$.started_at') DESC LIMIT ?"
            )
            rows = self._c.execute(query, (provider, tier, limit)).fetchall()
        return [self._stored(r) for r in rows]

    def answer_sizes(self, task_kind: str, limit: int) -> list[int]:
        """The output tokens of the latest answered runs of a kind of work that reported any, newest recorded first, at
        most `limit`, walked back from the newest on their index: no other run is looked at and none is parsed, so
        the cost doesn't grow with the history."""
        rows = self._remembered(
            ("answer sizes", task_kind, limit),
            lambda: self._c.execute(
                "SELECT json_extract(data, '$.output_tokens') FROM records INDEXED BY run_answered_task "
                "WHERE kind='run' AND deleted=0 AND json_extract(data, '$.outcome') = 'ok' "
                "AND json_extract(data, '$.output_tokens') != 0 AND json_extract(data, '$.task') = ? "
                "ORDER BY CAST(substr(id, instr(id, '-') + 1) AS INTEGER) DESC, id DESC LIMIT ?",
                (task_kind, limit),
            ).fetchall(),
        )
        return [row[0] for row in rows]

    def sent_sizes(self, task_kind: str, limit: int) -> list[int]:
        """How many characters the latest answered runs of a kind of work sent, newest recorded first, at most
        `limit`, read as `answer_sizes` is."""
        rows = self._remembered(
            ("sent sizes", task_kind, limit),
            lambda: self._c.execute(
                "SELECT json_extract(data, '$.input_chars') FROM records INDEXED BY run_answered_task "
                "WHERE kind='run' AND deleted=0 AND json_extract(data, '$.outcome') = 'ok' "
                "AND json_extract(data, '$.output_tokens') != 0 AND json_extract(data, '$.task') = ? "
                "ORDER BY CAST(substr(id, instr(id, '-') + 1) AS INTEGER) DESC, id DESC LIMIT ?",
                (task_kind, limit),
            ).fetchall(),
        )
        return [row[0] or 0 for row in rows]

    def cached_tokens(self, provider: str, limit: int) -> list[int]:
        """The input tokens served from the cache (0 when none) in an account's latest answered runs whose service
        reported their input, newest recorded first, at most `limit`, read as `answer_sizes` is."""
        rows = self._remembered(
            ("cached tokens", provider, limit),
            lambda: self._c.execute(
                "SELECT json_extract(data, '$.cached_input_tokens') FROM records INDEXED BY run_answered_provider "
                "WHERE kind='run' AND deleted=0 AND json_extract(data, '$.outcome') = 'ok' "
                "AND json_extract(data, '$.input_tokens') IS NOT NULL AND json_extract(data, '$.provider') = ? "
                "ORDER BY CAST(substr(id, instr(id, '-') + 1) AS INTEGER) DESC, id DESC LIMIT ?",
                (provider, limit),
            ).fetchall(),
        )
        return [row[0] or 0 for row in rows]

    def _timestamp_field(self, kind: str, field: str) -> None:
        model = self.models.get(kind)
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", field) or (
            model is not None and field not in model.model_fields
        ):
            raise StoreError(f"{kind} has no field {field!r} to look up by")

    def kinds(self) -> list[str]:
        return [r[0] for r in self._c.execute("SELECT DISTINCT kind FROM records ORDER BY kind")]

    def sequences(self) -> dict[str, int]:
        return {r["kind"]: r["next"] for r in self._c.execute("SELECT kind, next FROM sequences ORDER BY kind")}

    def ledger(
        self,
        *,
        kind: str | None = None,
        record_id: str | None = None,
        op: str | None = None,
        fields: Iterable[str] | None = None,
        from_day: str | None = None,
    ) -> list[dict[str, Any]]:
        """The ledger's entries, oldest first: all of them, or those of a kind, of one record, written by one op,
        changing one of these fields and written on `from_day` (a year-month-day, as the times are written) or later.
        The database picks them, so only the ones asked for are read and parsed."""
        sql, args = "SELECT * FROM ledger", []
        where: list[str] = []
        if kind is not None:
            where.append("kind=?")
            args.append(kind)
            if record_id:
                where.append("record_id=?")
                args.append(record_id)
        if op is not None:
            where.append("op=?")
            args.append(op)
        if fields is not None:
            names = list(fields)
            where.append(f"field IN ({','.join('?' for _ in names)})")
            args += names
        if from_day is not None:
            where.append("at >= ?")
            args.append(from_day)
        if where:
            sql += " WHERE " + " AND ".join(where)
        # One record's entries are found through the index on the kind and the record: left to choose, the database
        # walks every entry of the kind in order of position, to avoid sorting the few it wants.
        by_record = " INDEXED BY ledger_record" if kind is not None and record_id else ""
        sql = sql.replace("FROM ledger", f"FROM ledger{by_record}", 1) if by_record else sql
        rows = self._remembered(("ledger", sql, tuple(args)), lambda: _rows(self._c, sql + " ORDER BY seq", args))
        return [_ledger_row(r) for r in rows]

    def made_in(self, kind: str) -> dict[str, str | None]:
        """The change that made each live record of a kind, by the record's id (None for one made outside a change).
        Each record's first entry is looked up through the index on a record's entries, so what was written to it since
        is never read, however long its history."""
        rows = self._remembered(
            ("made in", kind),
            lambda: _rows(
                self._c,
                "SELECT r.id AS id, (SELECT l.changeset FROM ledger l INDEXED BY ledger_record WHERE l.kind = r.kind "
                "AND l.record_id = r.id ORDER BY l.version LIMIT 1) AS changeset "
                "FROM records r WHERE r.kind = ? AND r.deleted = 0",
                (kind,),
            ),
        )
        return {r["id"]: r["changeset"] for r in rows}

    def entries_between(self, after: int, upto: int) -> list[dict[str, Any]]:
        """The ledger's entries past position `after`, up to and including `upto`, oldest first."""
        sql = "SELECT * FROM ledger WHERE seq > ? AND seq <= ? ORDER BY seq"
        return [_ledger_row(r) for r in _rows(self._c, sql, (after, upto))]

    def quotes_of(self, kind: str, ids: Iterable[str]) -> list[tuple[str, str]]:
        """The words these records' ledger entries quote as evidence, as (record id, quote), each once for a record and
        in the order they were first written. Only these records' entries are looked at, through the index on a
        record's entries, and only the quotes are read from them."""
        wanted = sorted(set(ids))
        found: list[tuple[int, str, str]] = []
        for start in range(0, len(wanted), 500):
            chunk = tuple(wanted[start : start + 500])
            sql = (
                "SELECT MIN(seq) AS seq, record_id, json_extract(evidence, '$.quote') AS quote"
                " FROM ledger INDEXED BY ledger_record"
                f" WHERE kind=? AND record_id IN ({','.join('?' for _ in chunk)}) AND evidence IS NOT NULL"
                " AND json_type(evidence, '$.quote') = 'text' GROUP BY record_id, quote"
            )
            rows = self._remembered(
                ("quotes of", kind, chunk), lambda sql=sql, chunk=chunk: _rows(self._c, sql, (kind, *chunk))
            )
            found += [(r["seq"], r["record_id"], r["quote"]) for r in rows]
        return [(record_id, quote) for _, record_id, quote in sorted(found)]

    def last_trust(self, kind: str, record_id: str, field: str) -> str | None:
        """The trust of the last ledger entry that wrote one field of a record, or the record's making, or None when
        none did. Taking a record away or bringing it back writes none of its words, and an Undo that puts a value
        back leaves it as trusted as the entry that first wrote it there, whoever pressed Undo. Only the entries'
        trust is read: nothing of the history is parsed."""
        args = (kind, record_id, field)

        def read() -> Any:
            wrote = "FROM ledger INDEXED BY ledger_record WHERE kind=? AND record_id=? AND (field=? OR version=1)"
            row = self._c.execute(f"SELECT seq, op, trust, after {wrote} ORDER BY seq DESC LIMIT 1", args).fetchone()
            if row is None or row["op"] != "undo":
                return row
            earlier = f"SELECT trust {wrote} AND seq<? AND (after IS ? OR version=1) ORDER BY seq DESC LIMIT 1"
            return self._c.execute(earlier, (*args, row["seq"], row["after"])).fetchone() or row

        row = self._remembered(("last trust", *args), read)
        return None if row is None else str(row["trust"])

    def changes_of(self, changeset: str) -> list[dict[str, Any]]:
        """The ledger entries a change wrote, oldest first."""
        rows = self._remembered(
            ("changes", changeset),
            lambda: self._c.execute("SELECT * FROM ledger WHERE changeset=? ORDER BY seq", (changeset,)).fetchall(),
        )
        return [_ledger_row(r) for r in rows]

    def changes_of_many(self, changesets: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
        """`changes_of` for each of these changes, in a few reads however many there are (through the index on a ledger
        entry's change). Every id is in the answer, with no entries when the change wrote none. Later `changes_of`
        reads of them in the same read scope are answered from here."""
        wanted = sorted(set(changesets))
        found: dict[str, list[dict[str, Any]]] = {cs: [] for cs in wanted}
        for start in range(0, len(wanted), 500):
            chunk = wanted[start : start + 500]
            marks = ",".join("?" for _ in chunk)
            rows = self._remembered(
                ("changes of many", tuple(chunk)),
                lambda marks=marks, chunk=chunk: self._c.execute(
                    f"SELECT * FROM ledger WHERE changeset IN ({marks}) ORDER BY seq", chunk
                ).fetchall(),
            )
            by_change: dict[str, list[sqlite3.Row]] = {cs: [] for cs in chunk}
            for row in rows:
                by_change[row["changeset"]].append(row)
            for cs, own in by_change.items():
                found[cs] = [_ledger_row(r) for r in own]
                if self._memo is not None:
                    self._memo.table().setdefault(("changes", cs), own)
        return found

    def creations(self, kind: str) -> dict[str, tuple[str | None, str | None]]:
        """For every record of a kind, the change and the request named on the first ledger entry it ever got (the one
        that created it), keyed by record id. Either is None when the entry names none. Read once for a read scope and
        shared by everyone in it, so none may change it."""

        def build() -> dict[str, tuple[str | None, str | None]]:
            rows = self._remembered(
                ("creations", kind),
                lambda: _rows(
                    self._c,
                    "SELECT record_id, changeset, request FROM ledger WHERE kind=? AND seq IN "
                    "(SELECT MIN(seq) FROM ledger WHERE kind=? GROUP BY record_id)",
                    (kind, kind),
                ),
            )
            made = {r["record_id"]: (r["changeset"], r["request"]) for r in rows}
            return frozen.freeze(made) if frozen.FREEZE_SHARED else made

        return self.derived(("creations", kind), build)

    def creators(self, kind: str) -> dict[str, tuple[str, str]]:
        """For every record of a kind, the actor and the time on the first ledger entry it ever got (who created it,
        and when), keyed by record id. Read once for a read scope and shared by everyone in it, so none may change
        it."""

        def build() -> dict[str, tuple[str, str]]:
            rows = self._remembered(
                ("creators", kind),
                lambda: _rows(
                    self._c,
                    "SELECT record_id, actor, at FROM ledger WHERE kind=? AND seq IN "
                    "(SELECT MIN(seq) FROM ledger WHERE kind=? GROUP BY record_id)",
                    (kind, kind),
                ),
            )
            made = {r["record_id"]: (r["actor"], str(r["at"])) for r in rows}
            return frozen.freeze(made) if frozen.FREEZE_SHARED else made

        return self.derived(("creators", kind), build)

    def created_untrusted(self, kind: str) -> frozenset[str]:
        """The ids of the records of a kind whose first ledger entry (the one that created each) was written as outside
        content. Read once for a read scope and shared by everyone in it."""

        def build() -> frozenset[str]:
            rows = self._remembered(
                ("created untrusted", kind),
                lambda: _rows(
                    self._c,
                    "SELECT record_id FROM ledger WHERE kind=? AND trust='untrusted' AND seq IN "
                    "(SELECT MIN(seq) FROM ledger WHERE kind=? GROUP BY record_id)",
                    (kind, kind),
                ),
            )
            return frozenset(r["record_id"] for r in rows)

        return self.derived(("created untrusted", kind), build)

    def last_writers(self, kind: str, fields: Iterable[str]) -> dict[tuple[str, str], str]:
        """Who wrote each of these fields of every record of a kind last (`pm`, `assistant`, `engine`), by the record's
        id and the field."""
        names = tuple(fields)
        marks = ",".join("?" for _ in names)
        rows = self._remembered(
            ("last writers", kind, names),
            lambda: self._c.execute(
                f"SELECT record_id, field, actor, MAX(seq) FROM ledger WHERE kind=? AND field IN ({marks}) "
                "GROUP BY record_id, field",
                [kind, *names],
            ).fetchall(),
        )
        return {(r["record_id"], r["field"]): str(r["actor"]) for r in rows}

    def last_inputs(
        self, kind: str, fields: Iterable[str], ids: Iterable[str]
    ) -> dict[tuple[str, str], dict[str, Any]]:
        """The last entry of each of these fields of these records, by the record's id and the field: its request and
        evidence, which name the input it rests on, what it wrote and who wrote it. No other record's history is
        read."""
        names, wanted = tuple(fields), sorted(set(ids))
        marks = ",".join("?" for _ in names)
        rows: list[Any] = []
        for start in range(0, len(wanted), _ROWS_BATCH):
            part = tuple(wanted[start : start + _ROWS_BATCH])
            rows += self._remembered(
                ("last inputs", kind, names, part),
                lambda part=part: self._c.execute(
                    "SELECT record_id, field, request, evidence, actor, version, after, MAX(seq) "
                    "FROM ledger INDEXED BY ledger_record WHERE kind=? "
                    f"AND record_id IN ({','.join('?' for _ in part)}) "
                    f"AND field IN ({marks}) GROUP BY record_id, field",
                    [kind, *part, *names],
                ).fetchall(),
            )
        return {
            (r["record_id"], r["field"]): {
                "request": r["request"],
                "evidence": json.loads(r["evidence"]) if r["evidence"] else None,
                "actor": r["actor"],
                "version": r["version"],
                "after": json.loads(r["after"]) if r["after"] else None,
            }
            for r in rows
        }

    def titled_since(self, words: str, first: str, last: str) -> list[Stored]:
        """The live snapshots of messages received from `first` to `last` (days, as each message's own time gives its
        day) whose subject holds these words, in id order: found through the index on the day."""
        day = "substr(json_extract(data, '$.message.received'), 1, 10)"
        rows = self._remembered(
            ("titled since", words, first, last),
            lambda: self._c.execute(
                "SELECT * FROM records INDEXED BY snapshot_received WHERE kind='snapshot' AND deleted=0 "
                f"AND {day} >= ? AND {day} <= ? AND instr(lower(json_extract(data, '$.title')), ?) > 0",
                (first, last, words.lower()),
            ).fetchall(),
        )
        self._seen("snapshot", rows)
        return sorted(self._parsed_rows(rows), key=lambda s: (id_number(s.id) or 0, s.id))

    def field_changes(self, kind: str, fields: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
        """The ledger's changes to these fields of every record of a kind, oldest first, keyed by record id. Each is
        the record's version, the field, its value before and after, when it changed (`at`), and the op and changeset
        that wrote it (an Undo's own rows are written by `undo`, under the changeset it took back)."""
        names = list(fields)
        marks = ",".join("?" for _ in names)
        rows = self._remembered(
            ("field changes", kind, tuple(names)),
            lambda: self._c.execute(
                "SELECT record_id, version, field, before, after, at, op, changeset FROM ledger "
                f"WHERE kind=? AND field IN ({marks}) ORDER BY seq",
                [kind, *names],
            ).fetchall(),
        )
        out: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            entry = {
                "version": row["version"],
                "field": row["field"],
                "before": json.loads(row["before"]) if row["before"] is not None else None,
                "after": json.loads(row["after"]) if row["after"] is not None else None,
                "op": str(row["op"]),
                "at": str(row["at"]),
                "changeset": row["changeset"],
            }
            out.setdefault(row["record_id"], []).append(entry)
        return out

    def last_changes(self, kind: str) -> dict[str, str]:
        """For every record of a kind, the time of the latest ledger entry it got (when it last changed), keyed by
        record id."""
        rows = self._remembered(
            ("last changes", kind),
            lambda: _rows(
                self._c, "SELECT record_id, MAX(at) AS at FROM ledger WHERE kind=? GROUP BY record_id", (kind,)
            ),
        )
        return {r["record_id"]: str(r["at"]) for r in rows}

    def changed_kinds(self, after: int) -> tuple[int, list[str]]:
        """The ledger's last position, and the record kinds written after position `after` (for live updates)."""
        last = self._c.execute("SELECT COALESCE(MAX(seq), 0) AS n FROM ledger").fetchone()["n"]
        # The entries after a position are a range of the table's own key; walking the index on the kind would read
        # every entry there is.
        rows = self._c.execute(
            "SELECT DISTINCT kind FROM ledger NOT INDEXED WHERE seq > ? ORDER BY kind", (after,)
        ).fetchall()
        return int(last), [r["kind"] for r in rows]

    def ledger_position(self) -> int:
        """Where the ledger stands now: the position of its last entry (0 when it has none), read from the end of the
        table without looking at any entry before it. A live connection that only needs a place to start from asks for
        this, not for the kinds changed since the beginning."""
        return int(self._c.execute("SELECT COALESCE(MAX(seq), 0) AS n FROM ledger").fetchone()["n"])

    def ledger_began(self) -> str | None:
        """When the first entry was written, which is when this workspace was set up; None for an empty ledger."""
        row = self._c.execute("SELECT at FROM ledger ORDER BY seq LIMIT 1").fetchone()
        return str(row["at"]) if row is not None else None

    def last_change_of(self, kinds: Iterable[str]) -> int:
        """The position of the last entry about a record of one of these kinds; 0 when there is none."""
        wanted = sorted(set(kinds))
        row = self._c.execute(
            f"SELECT COALESCE(MAX(seq), 0) AS n FROM ledger WHERE kind IN ({','.join('?' for _ in wanted)})", wanted
        ).fetchone()
        return int(row["n"])

    def changed_records(self, after: int, kinds: Iterable[str]) -> tuple[int, dict[str, list[str]]]:
        """The ids of the records of these kinds written after position `after`, by kind, and the position of the last
        of those entries (`after` when there is none)."""
        wanted = sorted(set(kinds))
        rows = self._c.execute(
            "SELECT MAX(seq) AS seq, kind, record_id FROM ledger NOT INDEXED WHERE seq > ? "
            f"AND kind IN ({','.join('?' for _ in wanted)}) GROUP BY kind, record_id",
            (after, *wanted),
        ).fetchall()
        out: dict[str, list[str]] = {}
        for row in rows:
            out.setdefault(row["kind"], []).append(row["record_id"])
        return max((int(r["seq"]) for r in rows), default=after), out

    def changed_ids(self, after: int, kind: str) -> list[str]:
        """The ids of the records of one kind written after position `after`."""
        rows = self._c.execute(
            "SELECT DISTINCT record_id FROM ledger WHERE seq > ? AND kind = ? ORDER BY record_id", (after, kind)
        ).fetchall()
        return [r["record_id"] for r in rows]

    def changed_fields(self, after: int, kinds: Iterable[str]) -> list[tuple[str, str, str | None, str, str]]:
        """What was written to the records of these kinds after position `after`, one entry for each field: the kind,
        the id, the field and its value before and after as the ledger keeps them (JSON text, empty for none). A new
        record has an entry for each field it was made with; a removed or restored one has a single entry whose field
        is None."""
        wanted = sorted(set(kinds))
        rows = self._c.execute(
            "SELECT kind, record_id, field, before, after FROM ledger NOT INDEXED WHERE seq > ? "
            f"AND kind IN ({','.join('?' for _ in wanted)}) ORDER BY seq",
            (after, *wanted),
        ).fetchall()
        return [(r["kind"], r["record_id"], r["field"], r["before"] or "", r["after"] or "") for r in rows]

    # ---- ids ---------------------------------------------------------------------------------------------------------

    def new_id(self, kind: str) -> str:
        prefix = self.models[kind].prefix
        row = self._c.execute("SELECT next FROM sequences WHERE kind=?", (kind,)).fetchone()
        n = row["next"] if row else 1
        self._c.execute(
            "INSERT INTO sequences(kind, next) VALUES(?, ?) ON CONFLICT(kind) DO UPDATE SET next=excluded.next",
            (kind, n + 1),
        )
        return f"{prefix}-{n}"

    def _reserve(self, kind: str, record_id: str) -> None:
        """Make sure a given id is never handed out again."""
        prefix = self.models[kind].prefix
        match = _ID.match(record_id)
        if not match or match["prefix"] != prefix:
            raise InvalidRecord(f"{record_id!r} is not a {kind} id (expected {prefix}-<number>)")
        n = int(match["n"])
        self._c.execute(
            "INSERT INTO sequences(kind, next) VALUES(?, ?) "
            "ON CONFLICT(kind) DO UPDATE SET next=MAX(next, excluded.next)",
            (kind, n + 1),
        )

    def set_sequence(self, kind: str, next_value: int) -> None:
        self._c.execute(
            "INSERT INTO sequences(kind, next) VALUES(?, ?) "
            "ON CONFLICT(kind) DO UPDATE SET next=MAX(next, excluded.next)",
            (kind, next_value),
        )

    # ---- writing -----------------------------------------------------------------------------------------------------

    def create(self, kind: str, data: dict[str, Any], ctx: WriteContext, *, record_id: str | None = None) -> Stored:
        """Add a new record. Without an id, the next one in the kind's sequence is used."""
        if record_id is None:
            record_id = self.new_id(kind)
        else:
            if self._c.execute("SELECT 1 FROM records WHERE kind=? AND id=?", (kind, record_id)).fetchone():
                raise StoreError(f"{kind} {record_id} already exists (ids are never reused)")
            self._reserve(kind, record_id)
        clean = _validate(self.models[kind], {**data, "id": record_id})
        self._check_lists(kind, record_id, clean, set(clean), {})
        if kind == "signal":
            self.signalled.update(clean.get("refs") or [])
        self._c.execute(
            "INSERT INTO records(kind, id, version, deleted, data) VALUES(?, ?, 1, 0, ?)",
            (kind, record_id, dumps(clean)),
        )
        at = self._clock()
        fields = sorted(k for k in clean if k != "id")
        # The app's own running records have no entry for a field made empty; one entry always says who made the record.
        # Everything else keeps them: who left an item with no project or no date decides what a later change teaches.
        if kind in _RUNNING_KINDS:
            filled = {k for k in fields if clean[k] not in _EMPTY} or set(fields[:1])
        else:
            filled = set(fields)
        for field in fields:
            self._log(at, ctx, kind, record_id, 1, field, None, clean[field], kept=field in filled)
        return Stored(kind, record_id, 1, False, clean)

    def update(
        self, kind: str, record_id: str, changes: dict[str, Any], ctx: WriteContext, *, read_version: int
    ) -> Stored:
        """Change fields of a record, stating the version that was read before deciding on the change."""
        current = self.get(kind, record_id)
        if current is None:
            raise StoreError(f"{kind} {record_id} doesn't exist", code="missing_record")
        if "id" in changes and changes["id"] != record_id:
            raise StoreError("a record's id can't change")
        if read_version > current.version or read_version < 1:
            raise StoreError(f"{kind} {record_id} has no version {read_version}", code="stale_version")
        if read_version < current.version:
            changed_since = self.fields_changed_since(kind, record_id, read_version)
            clash = sorted(changed_since & set(changes))
            if clash:
                raise ConflictError(kind, record_id, clash)
        merged = _validate(self.models[kind], {**current.data, **changes})
        diff = {k: merged.get(k) for k in set(merged) | set(current.data) if merged.get(k) != current.data.get(k)}
        if not diff:
            return current
        self._check_lists(kind, record_id, merged, set(diff), current.data)
        version = current.version + 1
        self._c.execute(
            "UPDATE records SET version=?, data=? WHERE kind=? AND id=?", (version, dumps(merged), kind, record_id)
        )
        at = self._clock()
        if ctx.actor == "pm" and ctx.op.split("#", 1)[0] in PERSON_EDIT_OPS:
            self._note_person_edits(kind, record_id, current.version, diff, current.data)
        for field in sorted(diff):
            self._log(at, ctx, kind, record_id, version, field, current.data.get(field), merged.get(field))
        return Stored(kind, record_id, version, False, merged)

    def _note_person_edits(
        self, kind: str, record_id: str, version: int, diff: dict[str, Any], before: dict[str, Any]
    ) -> None:
        """Keep each field of the person's edit whose value the assistant had set, with the change that set it."""
        for field, after in diff.items():
            row = self._c.execute(
                "SELECT actor, changeset FROM ledger WHERE kind=? AND record_id=? AND field=? AND version<=? "
                "ORDER BY seq DESC LIMIT 1",
                (kind, record_id, field, version),
            ).fetchone()
            if row is not None and row["actor"] == "assistant":
                self.person_edits.append((kind, record_id, field, before.get(field), after, row["changeset"]))

    def _check_lists(
        self, kind: str, record_id: str, data: dict[str, Any], changed: set[str], before: dict[str, Any]
    ) -> None:
        """Refuse a value not on its field's value list. A value the record already held stays valid (it may have
        been retired since); a list that doesn't exist yet (while a workspace is being loaded) checks nothing."""
        from engine.records import list_fields

        bound = [b for b in list_fields(self.models[kind]) if b[0] in changed]
        if not bound:
            return
        lists = {r.data["name"]: r.data for r in self.list("value_list")}
        for field, name, many in bound:
            value_list = lists.get(name)
            if value_list is None:
                continue
            values = data.get(field)
            held = before.get(field)
            for value in (values or []) if many else [values]:
                if value is None or value in value_list["values"]:
                    continue
                if value == held or (many and value in (held or [])):
                    continue
                offered = ", ".join(value_list["values"]) or "nothing yet"
                raise InvalidRecord(
                    f"{kind} {record_id}: {field}: {value!r} isn't on the list {value_list['label']} ({offered}); "
                    "add it to the list first"
                )

    def delete(self, kind: str, record_id: str, ctx: WriteContext, *, read_version: int) -> None:
        """Mark a record deleted. Its id stays retired and its history stays in the ledger."""
        current = self.get(kind, record_id)
        if current is None:
            raise StoreError(f"{kind} {record_id} doesn't exist", code="missing_record")
        if read_version != current.version:
            raise ConflictError(kind, record_id, ["(record changed since it was read)"])
        version = current.version + 1
        self._c.execute("UPDATE records SET version=?, deleted=1 WHERE kind=? AND id=?", (version, kind, record_id))
        self._log(self._clock(), ctx, kind, record_id, version, None, None, None)

    def undelete(self, kind: str, record_id: str, ctx: WriteContext, *, read_version: int) -> None:
        """Bring back a deleted record under its own id; the ledger records it like any other write."""
        current = self.get(kind, record_id, include_deleted=True)
        if current is None or not current.deleted:
            raise StoreError(f"{kind} {record_id} isn't deleted")
        if read_version != current.version:
            raise ConflictError(kind, record_id, ["(record changed since it was read)"])
        version = current.version + 1
        self._c.execute("UPDATE records SET version=?, deleted=0 WHERE kind=? AND id=?", (version, kind, record_id))
        self._log(self._clock(), ctx, kind, record_id, version, None, None, None)

    def redact_ledger(self, kind: str, record_id: str, fields: list[str]) -> int:
        """Blank the before and after values of these fields in every ledger entry of one record, the entries of this
        transaction included, so a write that removes content leaves no copy of it in the history. The entries stay,
        with their fields, versions and who made them. When `blank_evidence` is set, those entries' evidence quotes
        go too. Returns how many entries changed."""
        if not fields:
            return 0
        marks = ",".join("?" for _ in fields)
        where, args = f"kind=? AND record_id=? AND field IN ({marks})", (kind, record_id, *fields)
        cursor = self._c.execute(
            "UPDATE ledger SET before = CASE WHEN before IS NULL THEN NULL ELSE 'null' END, "
            f"after = CASE WHEN after IS NULL THEN NULL ELSE 'null' END WHERE {where}",
            args,
        )
        if self.blank_evidence:
            self._blank_quotes(where, args)
        self.redactions.extend((kind, record_id, field) for field in fields)
        return cursor.rowcount

    def redact_evidence(self, kind: str, record_id: str) -> int:
        """Blank the evidence quote of every ledger entry of one record (entries whose values stay)."""
        self.redactions.append((kind, record_id, "evidence quote"))
        return self._blank_quotes("kind=? AND record_id=?", (kind, record_id))

    def redact_quotes_from(self, source_id: str) -> int:
        """Blank the evidence quote of every ledger entry, of any record, whose evidence is taken from this source."""
        self.redactions.append(("source", source_id, "quoted from"))
        return self._blank_quotes("evidence IS NOT NULL", (), source=source_id)

    def _blank_quotes(self, where: str, args: tuple, *, source: str | None = None) -> int:
        changed = 0
        for row in self._c.execute(
            f"SELECT seq, evidence FROM ledger WHERE evidence IS NOT NULL AND {where}", args
        ).fetchall():
            evidence = json.loads(row["evidence"])
            if not isinstance(evidence, dict) or evidence.get("quote") in (None, FORGOTTEN_QUOTE):
                continue
            if source is not None and evidence.get("source") != source:
                continue
            evidence["quote"] = FORGOTTEN_QUOTE
            self._c.execute("UPDATE ledger SET evidence=? WHERE seq=?", (dumps(evidence), row["seq"]))
            changed += 1
        return changed

    def note_ledger(self, ctx: WriteContext, kind: str, record_id: str, version: int, field: str, after: Any) -> None:
        """Add a ledger entry that changes no record: a note kept with the history (the forget's list of what it gave
        up)."""
        self._log(self._clock(), ctx, kind, record_id, version, field, None, after)

    # ---- import support ----------------------------------------------------------------------------------------------

    def restore_record(self, stored: Stored) -> None:
        """Put a record back exactly as exported (used by import only; writes no ledger entries)."""
        clean = _validate(self.models[stored.kind], {**stored.data, "id": stored.id})
        self._reserve(stored.kind, stored.id)
        self._c.execute(
            "INSERT INTO records(kind, id, version, deleted, data) VALUES(?, ?, ?, ?, ?)",
            (stored.kind, stored.id, stored.version, int(stored.deleted), dumps(clean)),
        )

    def restore_ledger(self, entry: dict[str, Any]) -> None:
        """Append an exported ledger entry as it was (used by import only)."""
        self._c.execute(
            "INSERT INTO ledger(seq, at, changeset, request, op, kind, record_id, version, field, before, after, "
            "actor, trust, evidence) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                entry["seq"],
                entry["at"],
                entry.get("changeset"),
                entry.get("request"),
                entry["op"],
                entry["kind"],
                entry["record_id"],
                entry["version"],
                entry.get("field"),
                _opt_dumps(entry, "before"),
                _opt_dumps(entry, "after"),
                entry["actor"],
                entry["trust"],
                _opt_dumps(entry, "evidence"),
            ),
        )

    # ---- internals ---------------------------------------------------------------------------------------------------

    def fields_changed_since(self, kind: str, record_id: str, version: int) -> set[str]:
        """The fields of a record changed after `version`: a change resting on that version conflicts only on these."""
        rows = self._c.execute(
            "SELECT field FROM ledger WHERE kind=? AND record_id=? AND version>? AND field IS NOT NULL",
            (kind, record_id, version),
        ).fetchall()
        return {r["field"] for r in rows}

    def value_at(self, kind: str, record_id: str, field: str, version: int) -> Any:
        """What a field of a record held at `version`: what the first change after it says it was before, else what it
        holds now."""
        row = self._c.execute(
            "SELECT before FROM ledger WHERE kind=? AND record_id=? AND field=? AND version>? ORDER BY seq LIMIT 1",
            (kind, record_id, field, version),
        ).fetchone()
        if row is not None:
            return json.loads(row["before"]) if row["before"] is not None else None
        current = self.get(kind, record_id)
        return current.data.get(field) if current else None

    def _log(
        self,
        at: str,
        ctx: WriteContext,
        kind: str,
        record_id: str,
        version: int,
        field: str | None,
        before: Any,
        after: Any,
        *,
        kept: bool = True,
    ) -> None:
        self.pending.append((kind, record_id, version, field, before, after, ctx.op))
        if ctx.changeset and self.changeset is None:
            self.changeset = ctx.changeset
        if not kept:
            return
        self._c.execute(
            "INSERT INTO ledger(at, changeset, request, op, kind, record_id, version, field, before, after, actor, "
            "trust, evidence) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                at,
                ctx.changeset,
                ctx.request,
                ctx.op,
                kind,
                record_id,
                version,
                field,
                None if field is None else dumps(before),
                None if field is None else dumps(after),
                ctx.actor,
                ctx.trust,
                None if ctx.evidence is None else dumps(ctx.evidence),
            ),
        )


def _reviewed(cs_id: str, outcome: str | None, view: Any) -> dict[str, Any]:
    """The changeset.reviewed payload: which answer, to which request and part, who reviewed it, and what the person
    did. With no outcome given the answer is `not_done` when every item was refused, else `accepted`."""
    from engine.review_batches import review_of

    cs = view.get("changeset", cs_id)
    request = view.get("request", cs.data["request"]) if cs is not None else None
    data = request.data if request is not None else {}
    about = data.get("about")
    if outcome is None:
        outcome = "not_done" if cs is not None and review_of(cs.data) == "not_done" else "accepted"
    return {
        "id": cs_id,
        "outcome": outcome,
        "reviewed_by": cs.data.get("reviewed_by") if cs is not None else None,
        "request": request.id if request is not None else None,
        "task": data.get("task"),
        "part": data.get("part"),
        "tag": data.get("tag"),
        "about": {"kind": about["kind"], "id": about["id"]} if isinstance(about, dict) else None,
    }


def _text_accepted(version: Stored, view: Any) -> dict[str, Any]:
    """The text.accepted payload: which field got which version, from what, its authorship in words, and the request
    (with the part it named) whose run drafted it, when a run did."""
    run = view.get("run", version.data["run"]) if version.data.get("run") else None
    request = view.get("request", run.data["request"]) if run is not None and run.data.get("request") else None
    counts = {"person": 0, "assistant": 0, "assistant_edit": 0}
    for span in version.data.get("authorship", []):
        counts[span["kind"]] = counts.get(span["kind"], 0) + int(span.get("words", 0))
    return {
        "kind": version.data["owner_kind"],
        "id": version.data["owner_id"],
        "field": version.data["field"],
        "version": version.data["number"],
        "previous": version.data.get("replaces"),
        "source": version.data["source"],
        "authorship": counts,
        "request": request.id if request is not None else None,
        "part": request.data.get("part") if request is not None else None,
        "tag": request.data.get("tag") if request is not None else None,
    }


#: What a field holds when it was made with nothing in it.
_EMPTY: tuple[Any, ...] = (None, "", [], {})

#: What the app writes about its own running, many times a day. Nobody asks who left one of their fields empty.
_RUNNING_KINDS = frozenset(
    {"run", "changeset", "request", "watch_run", "snapshot", "source", "mail_header", "signal", "job_run", "tool_run"}
)


def _validate(model: type, data: dict[str, Any]) -> dict[str, Any]:
    kind = model.record_kind
    try:
        return model.model_validate(data).model_dump(mode="json", exclude_defaults=False)
    except ValidationError as err:
        from engine.text_shape import error_problem

        problems = "; ".join(
            error_problem(e) or f"{'.'.join(map(str, e['loc'])) or kind}: {e['msg']}" for e in err.errors()
        )
        raise InvalidRecord(f"{kind} {data.get('id', '(new)')}: {problems}") from None


#: The lookups by equality that have an index of their own (`engine.storage.db.INDEXES`), by kind and fields.
_FIND_INDEXES = {
    ("snapshot", frozenset({"source", "key"})): "snapshot_key",
    ("run", frozenset({"request"})): "run_request",
    ("request", frozenset({"source"})): "request_source",
    ("request", frozenset({"task"})): "request_task",
    ("request", frozenset({"state"})): "request_state_task",
    ("request", frozenset({"state", "task"})): "request_state_task",
    ("request", frozenset({"origin", "task"})): "request_origin_task",
    ("request", frozenset({"intake"})): "request_intake_state",
    ("request", frozenset({"intake", "state"})): "request_intake_state",
    ("watch_run", frozenset({"source"})): "watch_run_source_started",
    ("act", frozenset({"status"})): "act_status",
    ("action", frozenset({"status"})): "action_status",
    ("question", frozenset({"status"})): "question_status",
}
#: The lookups of ids by a field's values that have an index of their own (`Tx.ids_valued`).
_ID_INDEXES = {("changeset", "status"): "changeset_status"}
#: The counts of every value of a field at once (`Tx.tally_each`) that have an index to walk in the field's order, so
#: the groups come out in order and need no sorting.
_TALLY_EACH_INDEXES = {("request", "intake"): "request_intake_state"}
#: The reads of records since a day that have an index on the day (`Tx.since`), by kind and time field.
_SINCE_INDEXES = {
    ("request", "created_at"): "request_created",
    ("run", "started_at"): "run_started",
    ("watch_run", "started_at"): "watch_run_started",
    ("changeset", "created_at"): "changeset_created",
}
#: The newest-first reads that have an index on the time (`Tx.latest`), by kind and time field.
_LATEST_INDEXES = {("run", "started_at"): "run_latest"}


class ByIdData:
    """The fields of the records of one kind, looked up by id, each read the first time it is asked for (through the
    read scope's memo, so asking again costs nothing). For a screen that needs the few records its rows name, not all of
    a kind that grows with the mail. Only `get` is offered, like a dict's."""

    def __init__(self, view: Tx, kind: str):
        self._view, self._kind = view, kind

    def get(self, record_id: str | None, default: Any = None) -> Any:
        found = self._view.get(self._kind, record_id) if record_id else None
        return found.data if found is not None else default


def _literal(kind: str) -> str:
    """A record kind written into a statement as a quoted word, so the database can match it with an index whose
    condition names the same kind (a bound value can't be matched that way). Only plain kind names are allowed."""
    if not re.fullmatch(r"[A-Za-z0-9_./-]+", kind):
        raise StoreError(f"{kind!r} is not a record kind")
    return f"'{kind}'"


#: The kinds that can be read by the day they were made (`Tx.made_since`), each with its index.
_MADE_ON = {"changeset": "changeset_created", "request": "request_created"}

#: Kinds a read scope lists whole on their first lookup by id: there are few of them and one request looks up many
#: (projects: their names, sides and parents are read on most screens).
_LISTED_ON_GET = frozenset({"project"})


#: The most rows of a kind, read whole in a read scope, that a narrow read of some of their fields parses again rather
#: than ask the database for.
_READ_WHOLE_ROWS = 500


def _may_hold(text: str, mark: str) -> bool:
    """Whether a record's stored text may hold a value under a field name written `"name":`: the name is there with
    something other than null after it (somewhere, so a nested record of the same name is never taken for the field)."""
    return text.count(mark) > text.count(mark + "null")


# Rows per batch of `_rows`. A read that steps through its rows one at a time lets go of the interpreter lock and takes
# it again at every step, so beside any other busy thread it waits once per row. Fetching a batch as one value takes
# the lock once per batch; a bigger batch means fewer waits but holds the interpreter longer while it is parsed.
_ROWS_BATCH = 500
# A whole kind is read in larger batches: a screen reads several kinds whole, and each batch is a statement.
_KIND_BATCH = 2000

# How often a batched read went back to reading row by row, by form: `rows` when the database refused the batched query
# (a blob, or an error such as a locked database), `joined` when a batch of a whole-kind read didn't split exactly. Each
# fallback is as correct as the batched read but brings back the wait for the interpreter at every row, so the first
# of each form is logged and the counts can be read (`read_fallbacks()`).
_FALLBACKS = {"rows": 0, "joined": 0}
_FALLBACKS_LOCK = threading.Lock()


def _fell_back(form: str, what: str) -> None:
    with _FALLBACKS_LOCK:
        _FALLBACKS[form] += 1
        first = _FALLBACKS[form] == 1
    if first:
        log.warning("a batched read went back to reading row by row (%s): %s", form, what)


def read_fallbacks() -> dict[str, int]:
    """How many batched reads went back to reading row by row since the process started, by form."""
    with _FALLBACKS_LOCK:
        return dict(_FALLBACKS)


# A traced statement that reads every row of one kind: the plain read, or a batch of `_kind_rows` (which every whole
# read of a kind starts with, and its row-by-row fallback repeats). Tests that guard against reading a kind whole use
# this, so the guard follows the form the store reads in.
_WHOLE_KIND = re.compile(
    r"SELECT \* FROM records WHERE kind='(\w+)'(?: AND id>'(?:[^']|'')*')?(?: ORDER BY id LIMIT \d+)?(?:\)|$)"
)


def whole_kind_read(statement: str) -> str | None:
    """The kind a traced SQL statement reads whole, or None. Whitespace is taken as single spaces."""
    found = _WHOLE_KIND.search(" ".join(statement.split()))
    return found.group(1) if found else None


_HEADS: dict[str, sqlite3.Cursor] = {}
_HEADS_LOCK = threading.Lock()
_HEADS_MOST = 1024


def _head(conn: sqlite3.Connection, sql: str, args: Iterable[Any]) -> sqlite3.Cursor:
    """A finished cursor that carries the column names of `sql`, for building its rows. The names depend only on the
    query's text, since the schema does not change while a store is open, so each text is run once, returning no row
    (the comment marks that run as not a read of the data), and its cursor is kept."""
    head = _HEADS.get(sql)
    if head is None:
        head = conn.execute(f"/* column names */ SELECT * FROM ({sql}) LIMIT 0", list(args))
        head.fetchall()
        with _HEADS_LOCK:
            if len(_HEADS) >= _HEADS_MOST:
                _HEADS.clear()
            _HEADS[sql] = head
    return head


def _rows(conn: sqlite3.Connection, sql: str, args: Iterable[Any] = ()) -> list[sqlite3.Row]:
    """The rows of `sql`, as `conn.execute(sql, args).fetchall()` gives them (the same rows, order and value types,
    each readable by name and by position), fetched `_ROWS_BATCH` rows to a statement step. Text always comes back as
    text, whatever the query's JSON functions marked it as; a real number travels as its exact text. A query the
    batching can't carry (a blob) is read row by row."""
    args = list(args)
    head = _head(conn, sql, args)
    names = [d[0] for d in head.description]
    if not names:
        return conn.execute(sql, args).fetchall()
    cols = ", ".join(f"c{n}" for n in range(len(names)))
    # `|| ''` drops the JSON subtype a text value may carry, so it is embedded as a string and never as a parsed value.
    cells = ", ".join(
        f"CASE typeof(c{n}) WHEN 'text' THEN c{n} || '' WHEN 'real' THEN json_array('r', printf('%!.17g', c{n}))"
        f" ELSE c{n} END"
        for n in range(len(names))
    )
    batched = (
        f"WITH q({cols}) AS ({sql}), n AS (SELECT {cols}, (row_number() OVER () - 1) / {_ROWS_BATCH} AS g FROM q) "
        f"SELECT json_group_array(json_array({cells})) FROM n GROUP BY g ORDER BY g"
    )
    out: list[sqlite3.Row] = []
    try:
        for (chunk,) in conn.execute(batched, args).fetchall():
            for values in json.loads(chunk):
                out.append(
                    sqlite3.Row(
                        head,
                        tuple(float(v[1]) if isinstance(v, list) and v[:1] == ["r"] else v for v in values),
                    )
                )
    except sqlite3.OperationalError as error:
        _fell_back("rows", f"{error}; {' '.join(sql.split())[:200]}")
        return conn.execute(sql, args).fetchall()
    return out


def _kind_rows(conn: sqlite3.Connection, kind: str) -> list[sqlite3.Row]:
    """Every row of a kind, as `SELECT * FROM records WHERE kind=?` gives them (in key order), fetched
    `_KIND_BATCH` rows to a statement step, each batch joined into one text with control characters between the
    columns and the rows, which costs less to hand over and take apart than JSON. Every batch is read from the same
    moment, by position after the last id read. A batch that does not split into exactly its rows and columns (a text
    holding the control characters, a value of another type) is read row by row."""
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN")
    try:
        head = _head(conn, "SELECT * FROM records", ())
        out: list[sqlite3.Row] = []
        last: str | None = None
        while True:
            # The first batch has no lower bound, so a record whose id is the empty text is read too.
            inner, args = (
                ("SELECT * FROM records WHERE kind=? ORDER BY id LIMIT ?", (kind, _KIND_BATCH))
                if last is None
                else ("SELECT * FROM records WHERE kind=? AND id>? ORDER BY id LIMIT ?", (kind, last, _KIND_BATCH))
            )
            text, count, top = conn.execute(
                "SELECT group_concat(kind || char(31) || id || char(31) || version || char(31) || deleted || char(31)"
                f" || data, char(30)), count(*), max(id) FROM ({inner})",
                args,
            ).fetchone()
            if not count:
                return out
            try:
                batch = [
                    sqlite3.Row(head, (k, i, int(v), int(d), data))
                    for k, i, v, d, data in (row.split("\x1f") for row in text.split("\x1e"))
                ]
                if len(batch) != count:
                    raise ValueError
            except (ValueError, AttributeError):
                _fell_back("joined", f"a batch of the kind {kind!r} after id {last!r} did not split into its rows")
                batch = conn.execute(inner, args).fetchall()
            out += batch
            last = top
            if count < _KIND_BATCH:
                return out
    finally:
        if own:
            conn.execute("COMMIT")


def _stored(row: sqlite3.Row) -> Stored:
    return Stored(row["kind"], row["id"], row["version"], bool(row["deleted"]), json.loads(row["data"]))


def _ledger_row(row: sqlite3.Row) -> dict[str, Any]:
    entry = dict(row)
    for key in ("before", "after", "evidence"):
        if entry[key] is not None:
            entry[key] = json.loads(entry[key])
    return entry


def _opt_dumps(entry: dict[str, Any], key: str) -> str | None:
    if key not in entry:
        return None
    if key in ("before", "after") and entry.get("field") is None:
        return None
    if key == "evidence" and entry.get("evidence") is None:
        return None
    return dumps(entry[key])
