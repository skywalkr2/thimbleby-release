"""The SQLite database: connection settings and schema."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    kind     TEXT    NOT NULL,
    id       TEXT    NOT NULL,
    version  INTEGER NOT NULL,
    deleted  INTEGER NOT NULL DEFAULT 0,
    data     TEXT    NOT NULL,
    PRIMARY KEY (kind, id)
);

CREATE TABLE IF NOT EXISTS sequences (
    kind TEXT    PRIMARY KEY,
    next INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS ledger (
    seq       INTEGER PRIMARY KEY AUTOINCREMENT,
    at        TEXT    NOT NULL,
    changeset TEXT,
    request   TEXT,
    op        TEXT    NOT NULL,
    kind      TEXT    NOT NULL,
    record_id TEXT    NOT NULL,
    version   INTEGER NOT NULL,
    field     TEXT,
    before    TEXT,
    after     TEXT,
    actor     TEXT    NOT NULL,
    trust     TEXT    NOT NULL,
    evidence  TEXT
);
CREATE INDEX IF NOT EXISTS ledger_record ON ledger (kind, record_id, version);

CREATE TABLE IF NOT EXISTS leases (
    name      TEXT PRIMARY KEY,
    holder    TEXT NOT NULL,
    host      TEXT NOT NULL,
    heartbeat TEXT NOT NULL,
    expires   TEXT NOT NULL
);

-- Reads of a watched source that found nothing new (`engine.storage.quiet_reads`): no record and no ledger entry.
CREATE TABLE IF NOT EXISTS quiet_reads (
    source   TEXT NOT NULL,
    run      TEXT NOT NULL,
    first_at TEXT NOT NULL,
    last_at  TEXT NOT NULL,
    facts    TEXT,
    PRIMARY KEY (source, run, first_at)
);
CREATE INDEX IF NOT EXISTS quiet_reads_last ON quiet_reads (last_at);

-- The last look at the carrier's page of each parcel with no day (`engine.storage.page_looks`): no record and no ledger
-- entry.
CREATE TABLE IF NOT EXISTS page_looks (
    event     TEXT PRIMARY KEY,
    looked_at TEXT NOT NULL,
    words     TEXT
);

-- Which learned words a later message said again (`engine.storage.words_met`), by the word's entry: no record and no
-- ledger entry.
CREATE TABLE IF NOT EXISTS words_met (
    entry  TEXT PRIMARY KEY,
    met_at TEXT NOT NULL
);
"""


#: The narrow reads of the store (`Tx.marked`, `Tx.requests_in_play`, `Tx.since` on a request, `Tx.find` by a
#: snapshot's key or a run's request) each have an index here whose condition is the read's condition written the same
#: way, and the read names it, so it touches the records it asks for and not every record of the kind. Made when a
#: workspace opens, whatever its age.
MARKED = (
    ("request", "intake"),
    ("request", "changeset"),
    ("watch_run", "looked_back_to"),
    ("request", "auto_closed"),
    ("request", "needs_side"),
    ("request", "stage_start"),
    ("request", "answers"),
    ("snapshot", "event"),
    ("snapshot", "set_aside"),
    ("snapshot", "with_offer"),
    ("fact", "on"),
    ("fact", "supersedes"),
)
#: The fields whose values Today's queue looks for in a whole kind (`Tx.shared_having`), by kind: few records hold a
#: value in any of them, and one index per kind holds those records (those with a value in one of the fields).
HAVING = {
    "action": ("draft_offer", "remind_at", "proposed_event", "event"),
}


def having_condition(kind: str) -> str:
    """The condition of `having_<kind>`: the live records of the kind with a value in one of its `HAVING` fields."""
    fields = " OR ".join(f"json_extract(data, '$.{name}') IS NOT NULL" for name in HAVING[kind])
    return f"kind='{kind}' AND deleted=0 AND ({fields})"


#: Records whose value at a path inside a field is true, for a kind where few are: (kind, field, key inside it).
FLAGGED = (("source", "watched", "by_you"),)
#: References to a record that a kind holds in a field of its own (False) or in a list of its own (True), where the
#: kind is big and few of its records refer to anything: `Store.referring` finds them through one index per pair, not a
#: pass over the kind. The condition is the same text in the index and in the read, so the index is always the one used.
REFERRING = {
    ("request", "project"): False,
    ("action", "project"): False,
    ("fact", "project"): False,
    ("source", "projects"): True,
}


def referring_condition(kind: str, field: str) -> str:
    """The live records of the kind that hold a reference in the field (a value, or a list with something in it)."""
    if REFERRING[(kind, field)]:
        return f"kind='{kind}' AND deleted=0 AND json_array_length(json_extract(data, '$.{field}')) > 0"
    return f"kind='{kind}' AND deleted=0"


#: What a record was made from, as `made_from` in the store looks it up: the saved input it names, else its evidence's.
MADE_FROM = "coalesce(json_extract(data, '$.source'), json_extract(data, '$.evidence.source'))"
#: The kinds of record looked up by it.
MADE_KINDS = "kind IN ('action', 'fact', 'note', 'question')"

INDEXES = {
    **{
        f"referring_{kind}_{field}": (
            f"ON records(kind) WHERE {referring_condition(kind, field)}"
            if many
            else f"ON records(json_extract(data, '$.{field}')) WHERE {referring_condition(kind, field)}"
        )
        for (kind, field), many in REFERRING.items()
    },
    **{
        f"marked_{kind}_{field}": f"ON records(kind) WHERE kind='{kind}' AND deleted=0 "
        f"AND json_extract(data, '$.{field}') IS NOT NULL"
        for kind, field in MARKED
    },
    **{f"having_{kind}": f"ON records(kind) WHERE {having_condition(kind)}" for kind in HAVING},
    **{
        f"flagged_{kind}_{field}_{key}": f"ON records(kind) WHERE kind='{kind}' AND deleted=0 "
        f"AND json_extract(data, '$.{field}.{key}') = 1"
        for kind, field, key in FLAGGED
    },
    "request_unfinished": "ON records(kind) WHERE kind='request' AND deleted=0 "
    "AND json_extract(data, '$.state') != 'done'",
    "request_asked": "ON records(kind) WHERE kind='request' AND deleted=0 AND json_extract(data, '$.task') = 'ask'",
    "request_created": "ON records(kind, substr(json_extract(data, '$.created_at'), 1, 10)) "
    "WHERE kind='request' AND deleted=0",
    "snapshot_key": "ON records(json_extract(data, '$.source'), json_extract(data, '$.key')) "
    "WHERE kind='snapshot' AND deleted=0",
    # The titles of what was read, so the few that hold a word are found without opening the rest.
    "snapshot_title": "ON records(json_extract(data, '$.title')) WHERE kind='snapshot' AND deleted=0",
    # A read of one kind's ledger entries, oldest first, walks that kind's entries only, not the whole ledger.
    "ledger_kind_seq": "ON ledger(kind, seq)",
    # The entries one change wrote (what Undo and a change's card read) are found by the change, not by a walk.
    "ledger_changeset": "ON ledger(changeset) WHERE changeset IS NOT NULL",
    "run_request": "ON records(json_extract(data, '$.request')) WHERE kind='run' AND deleted=0",
    # One account's newest runs are read by walking that account's entries from the newest, not the whole history.
    "run_provider_started": "ON records(json_extract(data, '$.provider'), json_extract(data, '$.started_at')) "
    "WHERE kind='run' AND deleted=0",
    # The same within one tier of an account, so a busy tier never hides a quiet one's history.
    "run_provider_tier_started": "ON records(json_extract(data, '$.provider'), json_extract(data, '$.tier'), "
    "json_extract(data, '$.started_at')) WHERE kind='run' AND deleted=0",
    # The answer sizes of one kind of work's answered runs, and what the service read from its cache for one account's
    # answered runs, in the order the runs were recorded (by the number of their ids): an estimate walks back over the
    # newest few, whatever the history (`Tx.answer_sizes`, `Tx.cached_tokens`).
    "run_answered_task": "ON records(json_extract(data, '$.task'), CAST(substr(id, instr(id, '-') + 1) AS INTEGER), "
    "id) WHERE kind='run' AND deleted=0 "
    "AND json_extract(data, '$.outcome') = 'ok' AND json_extract(data, '$.output_tokens') != 0",
    "run_answered_provider": "ON records(json_extract(data, '$.provider'), "
    "CAST(substr(id, instr(id, '-') + 1) AS INTEGER), id) "
    "WHERE kind='run' AND deleted=0 AND json_extract(data, '$.outcome') = 'ok' "
    "AND json_extract(data, '$.input_tokens') IS NOT NULL",
    # A request's source, its state and task, and (for an intake) the fields its counts are grouped by: a count of
    # requests per source and state reads the index alone, whatever the number of requests.
    # A person's own requests (a note handed in, a question asked) among the many that came from inputs.
    "request_origin_task": "ON records(json_extract(data, '$.origin'), json_extract(data, '$.task')) "
    "WHERE kind='request' AND deleted=0",
    # The runs that name a cost, a small part of a long history (`Tx.runs_with_cost`).
    "run_with_cost": "ON records(kind) WHERE kind='run' AND deleted=0 AND json_extract(data, '$.cost_usd') IS NOT NULL "
    "AND json_extract(data, '$.cost_usd') != 0",
    "request_source": "ON records(json_extract(data, '$.source')) WHERE kind='request' AND deleted=0",
    # The requests of one task (every question asked, every piece of work handed over), found without reading the
    # many requests of other tasks.
    "request_task": "ON records(json_extract(data, '$.task')) WHERE kind='request' AND deleted=0",
    "request_state_task": "ON records(json_extract(data, '$.state'), json_extract(data, '$.task')) "
    "WHERE kind='request' AND deleted=0",
    "request_intake_state": "ON records(json_extract(data, '$.intake'), json_extract(data, '$.state'), "
    "json_extract(data, '$.scope'), json_extract(data, '$.intake_older')) WHERE kind='request' AND deleted=0",
    # One watched source's reads, oldest first, and every source's reads by the day they started.
    "watch_run_source_started": "ON records(json_extract(data, '$.source'), json_extract(data, '$.started_at')) "
    "WHERE kind='watch_run' AND deleted=0",
    # One source's reads in the order they were made (by the number of their ids), newest last.
    "watch_run_source_number": "ON records(json_extract(data, '$.source'), "
    "CAST(substr(id, instr(id, '-') + 1) AS INTEGER), id) WHERE kind='watch_run' AND deleted=0",
    "watch_run_started": "ON records(kind, substr(json_extract(data, '$.started_at'), 1, 10)) "
    "WHERE kind='watch_run' AND deleted=0",
    # Runs by the day they started, and newest first.
    "run_started": "ON records(kind, substr(json_extract(data, '$.started_at'), 1, 10)) WHERE kind='run' AND deleted=0",
    "run_latest": "ON records(json_extract(data, '$.started_at'), id) WHERE kind='run' AND deleted=0",
    # Changes by the day they were recorded.
    "changeset_created": "ON records(kind, substr(json_extract(data, '$.created_at'), 1, 10)) "
    "WHERE kind='changeset' AND deleted=0",
    # A mail snapshot by the day the message arrived.
    "snapshot_received": "ON records(substr(json_extract(data, '$.message.received'), 1, 10)) "
    "WHERE kind='snapshot' AND deleted=0",
    # The saved items of a watched source by the source and key they came from, so the requests made for one item are
    # found without reading every saved item.
    # The saved items that hold a message, by its Message-ID: whether another mailbox already holds a message just read
    # is found without reading every saved item.
    "snapshot_message_id": "ON records(json_extract(data, '$.message.message_id')) WHERE kind='snapshot' AND deleted=0",
    # The saved items of a thread, by the first Message-ID each says it follows (what began the thread).
    "snapshot_thread": "ON records(json_extract(data, '$.message.references[0]')) WHERE kind='snapshot' AND deleted=0 "
    "AND json_extract(data, '$.message.references[0]') IS NOT NULL",
    # What was made from one saved input, whichever kind it is (`made_from`).
    "made_from": f"ON records({MADE_FROM}) WHERE {MADE_KINDS} AND deleted=0",
    "source_watched": "ON records(json_extract(data, '$.watched.source'), json_extract(data, '$.watched.key')) "
    "WHERE kind='source' AND deleted=0",
    # The saved inputs a quoted earlier message is compared with (`engine/packet.py`): the newest, the newest of one
    # subject and the newest from one sender are read from these indexes, not by reading every saved input.
    "source_received": "ON records(json_extract(data, '$.received_at')) WHERE kind='source' AND deleted=0",
    "source_title_received": "ON records(json_extract(data, '$.title'), json_extract(data, '$.received_at')) "
    "WHERE kind='source' AND deleted=0",
    "source_author_received": "ON records(json_extract(data, '$.watched.author'), json_extract(data, '$.received_at')) "
    "WHERE kind='source' AND deleted=0",
    # The requests that have a change, by the change, and the changes that recorded no op: what a finished read that
    # changed nothing is found by.
    "request_changeset": "ON records(json_extract(data, '$.changeset')) WHERE kind='request' AND deleted=0 "
    "AND json_extract(data, '$.changeset') IS NOT NULL",
    "changeset_no_ops": "ON records(kind) WHERE kind='changeset' AND deleted=0 "
    "AND json_array_length(json_extract(data, '$.ops')) = 0",
    # The runs of a task kind that produced a changeset (`Tx.run_pairs`): the requests by task and change, and the
    # changes by id with the run that made them and when, so the pairs are read from the two indexes alone.
    "request_task_changeset": "ON records(json_extract(data, '$.task'), json_extract(data, '$.changeset'), id) "
    "WHERE kind='request' AND deleted=0 AND json_extract(data, '$.changeset') IS NOT NULL",
    "changeset_run": "ON records(id, json_extract(data, '$.run'), json_extract(data, '$.created_at')) "
    "WHERE kind='changeset' AND deleted=0",
    # Actions and questions by their status, so the open ones are found without reading the finished ones.
    # What waits to go out, and what went to someone, among the many acts that went (most of them filed a message and
    # went to nobody).
    "act_status": "ON records(json_extract(data, '$.status')) WHERE kind='act' AND deleted=0",
    "act_sent_to": "ON records(kind) WHERE kind='act' AND deleted=0 AND json_extract(data, '$.status') = 'sent' "
    "AND json_array_length(data, '$.target.recipients') > 0",
    "action_status": "ON records(json_extract(data, '$.status')) WHERE kind='action' AND deleted=0",
    "question_status": "ON records(json_extract(data, '$.status')) WHERE kind='question' AND deleted=0",
    # Changes by their status, so the few that can still hold an op for the person's Keep are found without a pass over
    # every change (`Tx.ids_valued`), and the changes an AI run made, by the run, from the index alone
    # (`Tx.ids_with_run`: `changeset_run` already holds each change's run).
    "changeset_status": "ON records(json_extract(data, '$.status')) WHERE kind='changeset' AND deleted=0",
}
#: The newest-record-per-group reads that have an index to walk (`Tx.latest_by`): (kind, group field, time field) to
#: the index on the group and then the time.
LATEST_BY = {
    ("run", "provider", "started_at"): "run_provider_started",
    ("watch_run", "source", "started_at"): "watch_run_source_started",
    # `id` as the time field is the order records were made in, the order `Tx.find` lists them in.
    ("watch_run", "source", "id"): "watch_run_source_number",
}


#: The tables the schema makes, by name.
TABLES = tuple(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", SCHEMA))


def _make_tables(conn: sqlite3.Connection) -> None:
    """Create the tables an earlier version's workspace lacks, as a new one has them. Looks first, so a workspace that
    has them all takes no write lock."""
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not set(TABLES) <= have:
        conn.executescript(f"BEGIN IMMEDIATE;\n{SCHEMA}\nCOMMIT;")


def _make_indexes(conn: sqlite3.Connection) -> None:
    """Create the indexes that are missing, and make again each one kept under its name with another definition (an
    earlier version's), which a read that names it couldn't use. Looks first, so a workspace that has them all takes no
    write lock."""
    if not _stale_indexes(conn):
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        for name in _stale_indexes(conn):  # asked again with the lock held: another process may have made them
            conn.execute(f"DROP INDEX IF EXISTS {name}")
            conn.execute(f"CREATE INDEX {name} {INDEXES[name]}")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _stale_indexes(conn: sqlite3.Connection) -> list[str]:
    """The indexes that are missing or whose kept definition isn't the one here (the database keeps the words each was
    made with)."""
    have = dict(conn.execute("SELECT name, sql FROM sqlite_master WHERE type='index'").fetchall())
    return [name for name, definition in INDEXES.items() if have.get(name) != f"CREATE INDEX {name} {definition}"]


def connect(path: Path, *, query_only: bool = False) -> sqlite3.Connection:
    """Open the workspace database, creating its schema on first use. With `query_only` the connection refuses every
    write (a reader that must never change anything, such as a process that only builds what a run is shown), and the
    open itself writes nothing and takes no write lock: no schema, no indexes, no journal mode; it only checks the
    format. A database the app never set up is refused, since it has no schema to read."""
    if query_only:
        if not path.exists():
            raise RuntimeError("The database has not been set up yet, so there is nothing to read.")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    if not query_only:
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == 0 and query_only:
        conn.close()
        raise RuntimeError("The database has not been set up yet, so there is nothing to read.")
    if version == 0:
        conn.executescript(SCHEMA)
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    elif version > SCHEMA_VERSION:
        conn.close()
        raise RuntimeError(
            f"The database is format {version}, newer than this program understands ({SCHEMA_VERSION}). "
            "Upgrade the program before using this workspace."
        )
    if query_only:
        conn.execute("PRAGMA query_only=ON")
        return conn
    _make_tables(conn)
    _make_indexes(conn)
    return conn
