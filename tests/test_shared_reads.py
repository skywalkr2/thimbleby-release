"""The shared narrow reads of the store (S-1099): each new read gives the answer of the read it replaces, its plan is an
index search, and a read scope is one snapshot of the database that only its own thread's write ends."""

import re
import threading
from pathlib import Path

import pytest

from engine.storage import Store, StoreError, WriteContext, frozen
from engine.workspace import init_workspace
from tests.conftest import DEMO_A, DEMO_B
from tools.perf.seed import seed_workspace

_PM = WriteContext(actor="pm", trust="trusted", op="test")
_STATEMENT = re.compile(r"^\s*(SELECT|WITH)\b", re.I)


@pytest.fixture(scope="module", params=["small", "made-up-a", "made-up-b"])
def seeded(request, tmp_path_factory) -> Store:
    """A store on the small seed and on each fictional workspace with its history."""
    root = tmp_path_factory.mktemp(request.param) / "ws"
    if request.param == "small":
        ws = seed_workspace(root, "small")
        path = root / "thimbleby.db"
        assert ws.counts["request"] > 100
    else:
        init_workspace(root, template=DEMO_A if request.param == "made-up-a" else DEMO_B, git=False, history=True)
        path = root / "thimbleby.db"
    store = Store(path)
    yield store
    store.close()


def _plans(store: Store, call) -> list[tuple[str, list[str]]]:
    """Every select the call runs, with its query plan."""
    seen: list[str] = []
    conn = store._conn
    conn.set_trace_callback(seen.append)
    try:
        call()
    finally:
        conn.set_trace_callback(None)
    plans = []
    for sql in seen:
        if _STATEMENT.match(sql) and not sql.lstrip().upper().startswith("EXPLAIN"):
            plans.append((sql, [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + sql)]))
    return plans


def _only_index_reads(plans: list[tuple[str, list[str]]]) -> None:
    assert plans, "the call made no select"
    for sql, plan in plans:
        for row in plan:
            on_table = re.match(r"SCAN (records|ledger)\b", row)  # a SEARCH is always an index or key lookup
            if on_table:
                assert "INDEX" in row or "PRIMARY KEY" in row, f"{row}\n  in: {sql[:200]}"


def test_the_ledger_of_one_record_is_a_search_on_its_kind_and_record(seeded):
    plans = _plans(seeded, lambda: seeded.read().ledger(kind="action", record_id="ACT-1"))
    _only_index_reads(plans)
    assert any("ledger_record (kind=? AND record_id=?)" in row for _, plan in plans for row in plan)


def test_the_ledger_of_one_record_is_what_the_walk_of_its_kind_gave(seeded):
    view = seeded.read()
    for kind in ("action", "person", "request"):
        for record in view.list(kind)[:6]:
            narrow = view.ledger(kind=kind, record_id=record.id)
            wide = [e for e in view.ledger(kind=kind) if e["record_id"] == record.id]
            assert narrow == wide


def test_the_kinds_changed_since_a_position_do_not_walk_the_whole_ledger(seeded):
    plans = _plans(seeded, lambda: seeded.read().changed_kinds(10))
    _only_index_reads(plans)
    assert not any("ledger_kind_seq" in row for _, plan in plans for row in plan)
    view = seeded.read()
    last, kinds = view.changed_kinds(10)
    everything = view.ledger()
    assert last == max(e["seq"] for e in everything)
    assert kinds == sorted({e["kind"] for e in everything if e["seq"] > 10})
    assert view.changed_kinds(last) == (last, [])


def test_a_count_by_state_for_one_source_is_a_search_on_its_index(seeded):
    by = ("state", "scope", "intake_older")
    plans = _plans(seeded, lambda: seeded.read().tally("request", {"intake": "feed-0001"}, by))
    _only_index_reads(plans)
    assert any("SEARCH records USING INDEX request_intake_state (<expr>=?)" in row for _, plan in plans for row in plan)


def test_a_count_for_every_source_at_once_is_one_walk_of_the_index_and_each_sources_own_count(seeded):
    view = seeded.read()
    by = ("state", "scope", "intake_older")
    plans = _plans(seeded, lambda: view.tally_each("request", "intake", by))
    _only_index_reads(plans)
    assert any("SCAN records USING INDEX request_intake_state" in row for _, plan in plans for row in plan)
    assert not any("TEMP B-TREE" in row for _, plan in plans for row in plan)  # the groups come out in order
    everything = view.tally_each("request", "intake", by)
    for source in {r.data.get("intake") for r in view.list("request")} - {None}:
        assert everything[source] == view.tally("request", {"intake": source}, by)
    assert None not in everything
    narrowed = view.tally_each("request", "intake", ("scope",), {"state": "done"})
    for source, counts in narrowed.items():
        assert counts == view.tally("request", {"intake": source, "state": "done"}, ("scope",))


@pytest.mark.parametrize(
    ("kind", "equals", "index"),
    [
        ("watch_run", {"source": "feed-0001"}, "watch_run_source_started"),
        ("request", {"source": "feed-0001"}, "request_source"),
        ("request", {"task": "ask"}, "request_task"),
        ("request", {"state": "queued"}, "request_state_task"),
        ("request", {"state": "queued", "task": "extract"}, "request_state_task"),
        ("request", {"intake": "feed-0001", "state": "done"}, "request_intake_state"),
        ("action", {"status": "open"}, "action_status"),
        ("question", {"status": "open"}, "question_status"),
    ],
)
def test_a_lookup_by_these_fields_is_a_search_on_its_index(seeded, kind, equals, index):
    view = seeded.read()
    plans = _plans(seeded, lambda: view.find(kind, equals))
    _only_index_reads(plans)
    assert any(f"SEARCH records USING INDEX {index}" in row for _, plan in plans for row in plan)
    by_hand = [r for r in view.list(kind) if all(r.data.get(k) == v for k, v in equals.items())]
    assert [r.id for r in view.find(kind, equals)] == [r.id for r in by_hand]


@pytest.mark.parametrize(
    ("kind", "field", "index"),
    [
        ("run", "started_at", "run_started"),
        ("watch_run", "started_at", "watch_run_started"),
        ("changeset", "created_at", "changeset_created"),
        ("request", "created_at", "request_created"),
    ],
)
def test_the_records_since_a_day_are_a_search_on_the_day_index(seeded, kind, field, index):
    view = seeded.read()
    stored = view.list(kind)
    days = sorted(str(r.data[field])[:10] for r in stored if r.data.get(field))
    day = days[len(days) // 2] if days else "2026-01-01"
    plans = _plans(seeded, lambda: view.since(kind, field, day))
    _only_index_reads(plans)
    assert any(f"USING INDEX {index}" in row for _, plan in plans for row in plan)
    assert [r.id for r in view.since(kind, field, day)] == [
        r.id for r in stored if str(r.data.get(field) or "")[:10] >= day and r.data.get(field)
    ]


def test_the_newest_runs_are_read_from_the_end_of_the_time_index(seeded):
    view = seeded.read()
    plans = _plans(seeded, lambda: view.latest("run", "started_at", 5))
    _only_index_reads(plans)
    assert any("USING INDEX run_latest" in row for _, plan in plans for row in plan)
    by_hand = sorted(view.list("run"), key=lambda r: (str(r.data["started_at"]), r.id), reverse=True)[:5]
    assert [r.id for r in view.latest("run", "started_at", 5)] == [r.id for r in by_hand]


@pytest.mark.parametrize(
    ("kind", "group", "when"), [("run", "provider", "started_at"), ("watch_run", "source", "started_at")]
)
def test_the_latest_record_of_each_group_is_one_lookup_per_group(seeded, kind, group, when):
    view = seeded.read()
    plans = _plans(seeded, lambda: view.latest_by(kind, group, when))
    _only_index_reads(plans)
    expected: dict = {}
    for r in view.list(kind):
        if r.data.get(group) is None:
            continue
        held = expected.get(r.data[group])
        if held is None or (str(r.data[when]), r.id) > (str(held.data[when]), held.id):
            expected[r.data[group]] = r
    found = view.latest_by(kind, group, when)
    assert {k: v.id for k, v in found.items()} == {k: v.id for k, v in expected.items()}


def test_the_latest_by_a_field_with_no_index_is_refused_not_scanned(seeded):
    with pytest.raises(StoreError, match="no index"):
        seeded.read().latest_by("request", "task", "created_at")


def test_mail_snapshots_since_a_day_are_a_search_on_the_received_day(seeded):
    view = seeded.read()
    plans = _plans(seeded, lambda: view.snapshots_received_since("2000-01-01"))
    _only_index_reads(plans)
    assert any("USING INDEX snapshot_received" in row for _, plan in plans for row in plan)
    by_hand = [
        s.id
        for s in view.list("snapshot")
        if str(((s.data.get("message") or {}).get("received")) or "")[:10] >= "2000-01-01"
        and (s.data.get("message") or {}).get("received")
    ]
    assert [s.id for s in view.snapshots_received_since("2000-01-01")] == by_hand


def test_chosen_fields_come_back_as_the_parsed_records_hold_them(seeded):
    view = seeded.read()
    for kind, fields in (
        ("person", ("full_name", "how_to_reach", "aliases", "first_name")),
        ("action", ("text", "owners", "status")),
    ):
        rows = view.project(kind, fields)
        stored = view.list(kind)
        assert [r[0] for r in rows] == [s.id for s in stored]
        for row, record in zip(rows, stored, strict=True):
            assert list(row[1:]) == [record.data.get(f) for f in fields]
    mixed = view.project("request", ("state", "dismissed", "intake_older"), {"state": "done"})
    assert [r[0] for r in mixed] == [s.id for s in view.find("request", {"state": "done"})]
    for row in mixed:
        record = view.get("request", row[0])
        assert list(row[1:]) == [record.data.get(f) for f in ("state", "dismissed", "intake_older")]


def test_the_first_entry_of_each_record_is_the_first_the_ledger_gave_it(seeded):
    view = seeded.read()
    ids = [r.id for r in view.list("action")][:12] + ["ACT-99999"]
    plans = _plans(seeded, lambda: view.first_entries("action", ids))
    _only_index_reads(plans)
    first = view.first_entries("action", ids)
    assert "ACT-99999" not in first
    for record_id, entry in first.items():
        assert entry == view.ledger(kind="action", record_id=record_id)[0]
    assert set(first) == {i for i in ids if view.ledger(kind="action", record_id=i)}


def test_who_made_each_record_is_the_first_entry_of_each(seeded):
    view = seeded.read()
    made = view.creations("action")
    some = list(made)[:10]
    first = view.first_entries("action", some)
    for record_id in some:
        assert made[record_id] == (first[record_id]["changeset"], first[record_id]["request"])
    by = view.creators("action")
    for record_id in some:
        assert by[record_id] == (first[record_id]["actor"], str(first[record_id]["at"]))


# ---- the read scope is one snapshot ---------------------------------------------------------------------------------


def _write_from_another_thread(store: Store, text: str) -> str:
    made: list[str] = []

    def write() -> None:
        with store.transaction() as tx:
            made.append(tx.create("action", {"text": text, "owners": [{"person": "PER-1"}]}, _PM).id)

    thread = threading.Thread(target=write)
    thread.start()
    thread.join()
    return made[0]


@pytest.fixture
def fresh(tmp_path: Path) -> Store:
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    store = Store(ws.db_path)
    yield store
    store.close()


def test_another_threads_write_changes_nothing_a_scope_has_read(fresh):
    store = fresh
    before = len(store.read().list("action"))
    queries: list[str] = []
    store._conn.set_trace_callback(queries.append)
    try:
        with store.read_scope():
            assert len(store.read().list("action")) == before
            made = _write_from_another_thread(store, "Written by another thread")
            asked = len(queries)
            assert len(store.read().list("action")) == before  # still the snapshot, and still from the memo
            assert store.read().get("action", made) is None
            assert len(queries) == asked, "a read the scope already made went back to the database"
    finally:
        store._conn.set_trace_callback(None)
    assert len(store.read().list("action")) == before + 1  # the next scope, and a read with none, see it


def test_a_write_on_the_scopes_own_thread_ends_the_snapshot_and_the_next_read_sees_both_writes(fresh):
    store = fresh
    before = len(store.read().list("action"))
    with store.read_scope():
        assert len(store.read().list("action")) == before
        other = _write_from_another_thread(store, "Another thread's")
        with store.transaction() as tx:
            mine = tx.create("action", {"text": "Mine", "owners": [{"person": "PER-1"}]}, _PM).id
        seen = {a.id for a in store.read().list("action")}
        assert {other, mine} <= seen
        assert len(seen) == before + 2


def test_a_scope_leaves_no_transaction_open(fresh):
    store = fresh
    with store.read_scope():
        store.read().list("action")
        assert store._conn.in_transaction
    assert not store._conn.in_transaction
    with pytest.raises(RuntimeError), store.read_scope():
        raise RuntimeError("stop")
    assert not store._conn.in_transaction
    with store.read_scope():
        with store.transaction():
            pass
        assert store._conn.in_transaction  # the scope goes on, on a new snapshot
    assert not store._conn.in_transaction


def test_a_failed_write_inside_a_scope_leaves_the_scope_reading(fresh):
    store = fresh
    with store.read_scope():
        with pytest.raises(RuntimeError), store.transaction():
            raise RuntimeError("stop")
        assert store.read().list("person")
        assert store._conn.in_transaction


def test_a_snapshot_taken_inside_a_scope_is_the_scopes_own(fresh):
    store = fresh
    with store.read_scope(), store.snapshot() as view:
        assert view.list("person")
        assert store._conn.in_transaction
    assert not store._conn.in_transaction


def test_a_scope_inside_a_transaction_reads_what_the_transaction_wrote(fresh):
    store = fresh
    before = len(store.read().list("action"))
    with store.transaction() as tx:
        tx.create("action", {"text": "Inside", "owners": [{"person": "PER-1"}]}, _PM)
        with store.read_scope():
            assert len(store.read().list("action")) == before + 1
    assert len(store.read().list("action")) == before + 1


def test_what_is_derived_is_built_once_for_a_scope_and_dropped_with_a_write(fresh):
    store = fresh
    built: list[int] = []

    def build() -> list[int]:
        built.append(1)
        return [1]

    assert store.read().derived("k", build) == [1] and store.read().derived("k", build) == [1]
    assert len(built) == 2  # outside a scope nothing is kept
    with store.read_scope():
        first = store.read().derived("k", build)
        assert store.read().derived("k", build) is first
        assert len(built) == 3
        with store.transaction():
            pass
        assert store.read().derived("k", build) is not first
        assert len(built) == 4
    with store.transaction():
        assert store.read().derived("k", build) == [1] and store.read().derived("k", build) == [1]
        assert len(built) == 6  # inside a transaction nothing is kept either


# ---- shared records are read-only in the tests ----------------------------------------------------------------------


def test_the_tests_run_with_shared_records_frozen():
    assert frozen.FREEZE_SHARED


def test_a_shared_record_refuses_a_change_and_a_copy_of_it_does_not(fresh):
    store = fresh
    with store.read_scope():
        shared = store.read().shared_list("person")
        record = shared[0]
        with pytest.raises(frozen.SharedRecordChanged):
            record.data["full_name"] = "Changed"
        with pytest.raises(frozen.SharedRecordChanged):
            record.data.setdefault("extra", 1)
        nested = next((v for v in record.data.values() if isinstance(v, (dict, list))), None)
        if isinstance(nested, list):
            with pytest.raises(frozen.SharedRecordChanged):
                nested.append("x")
        mine = {**record.data}
        mine["full_name"] = "Mine"
        import copy

        deep = copy.deepcopy(record.data)
        deep["full_name"] = "Deep"
        assert record.data["full_name"] != "Mine"
        creators = store.read().creators("person")
        with pytest.raises(frozen.SharedRecordChanged):
            creators["PER-1"] = ("x", "y")
    assert store.read().creators("person") is not store.read().creators("person")  # outside a scope, each its own
    assert store.read().list("person")[0].data["full_name"]


# ---- the reads of the status, Handled, Waiting and the learned views (S-0886, S-1054, S-1053) -----------------------


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Store:
    """A store with reads of three sources (made out of the order of their times), items watched twice, requests of
    changes with and without ops, and requests of intakes and of mail from now on."""
    ws = init_workspace(tmp_path_factory.mktemp("built") / "ws", template=DEMO_B, git=False)
    store = Store(ws.db_path)
    stamp = "2030-03-04T09:00:00+00:00"
    base = {"task": "notes", "origin": "input", "created_at": stamp}

    def run(tx, source, when, outcome="ok", **more):
        return tx.create("watch_run", {"source": source, "started_at": when, "outcome": outcome, **more}, _PM).id

    def saved(tx, source, key):
        return tx.create(
            "source",
            {
                "kind": "watched:mailbox",
                "title": key,
                "content_hash": "h",
                "trust": "untrusted",
                "received_at": stamp,
                "watched": {"source": source, "key": key, "change": "new"},
            },
            _PM,
        ).id

    with store.transaction() as tx:
        for source in ("s1", "s2", "s3"):
            run(tx, source, "2030-03-04T10:00:00+00:00", "baseline", looked_back_to="2030-02-01")
        run(tx, "s1", "2030-03-04T12:00:00+00:00", "ok")
        run(tx, "s1", "2030-03-04T11:00:00+00:00", "failed", error_kind="outage")  # made last, started earlier
        run(tx, "s2", "2030-03-04T12:00:00+00:00", "throttled")
        for key in ("m1", "m2", "m3"):
            first = saved(tx, "s1", key)
            tx.create("request", {**base, "state": "done", "source": first}, _PM)
        again = saved(tx, "s1", "m1")  # the same item seen again: a second saved item of one pair
        tx.create("request", {**base, "state": "queued", "source": again}, _PM)
        tx.create("request", {**base, "state": "queued", "intake": "s1"}, _PM)
        tx.create("request", {**base, "state": "running", "intake": "s2"}, _PM)
        tx.create("request", {**base, "state": "queued"}, _PM)  # mail from now on
        tx.create("request", {**base, "origin": "pm", "state": "queued"}, _PM)  # not of an intake or mail
        tx.create("request", {**base, "state": "done", "intake": "s1"}, _PM)
        for ops in ([], [{"op": "action.add"}], []):
            made = tx.create("request", {**base, "state": "done"}, _PM).id
            change = tx.create(
                "changeset",
                {"request": made, "ops": ops, "status": "applied", "trust": "trusted", "created_at": stamp},
                _PM,
            ).id
            tx.update("request", made, {"changeset": change}, _PM, read_version=1)
    yield store
    store.close()


def test_the_latest_of_each_group_in_the_order_made_is_the_last_one_find_lists(built):
    view = built.read()
    plans = _plans(built, lambda: view.latest_by("watch_run", "source", "id"))
    _only_index_reads(plans)
    assert any("watch_run_source_number" in row for _, plan in plans for row in plan)
    for only in (None, ("outcome", ("ok", "baseline")), ("outcome", ("throttled",))):
        found = view.latest_by("watch_run", "source", "id", only=only)
        for source in ("s1", "s2", "s3"):
            runs = [
                r for r in view.find("watch_run", {"source": source}) if only is None or r.data["outcome"] in only[1]
            ]
            assert (found[source].id if source in found else None) == (runs[-1].id if runs else None), (only, source)
    assert view.latest_by("watch_run", "source", "id")["s1"].data["outcome"] == "failed"  # made last, started earlier


def test_a_count_of_chosen_values_is_the_count_of_each_walked_alone(built):
    view = built.read()
    by = ("state", "scope", "intake_older")
    plans = _plans(built, lambda: view.tally_each("request", "intake", by, among=["s1", "s2", "nobody"]))
    _only_index_reads(plans)
    found = view.tally_each("request", "intake", by, among=["s1", "s2", "nobody"])
    assert set(found) == {"s1", "s2"}
    for source in found:
        assert found[source] == view.tally("request", {"intake": source}, by)
    assert view.tally_each("request", "intake", by, among=[]) == {}


def test_the_unfinished_requests_of_intakes_and_of_mail_from_now_on_are_what_a_filter_of_all_of_them_gives(built):
    view = built.read()
    plans = _plans(built, lambda: view.requests_unfinished_for(["s1", "nobody"]))
    _only_index_reads(plans)
    wanted = [
        r.id
        for r in view.requests_unfinished()
        if r.data.get("intake") in ("s1", "nobody")
        or (r.data.get("origin") == "input" and r.data["state"] in ("queued", "running") and not r.data.get("intake"))
    ]
    assert [r.id for r in view.requests_unfinished_for(["s1", "nobody"])] == wanted
    assert len(wanted) > 2 and len(wanted) < len(view.requests_unfinished())


def test_the_requests_made_for_watched_items_are_those_of_every_saved_item_of_the_pair(built):
    view = built.read()
    pairs = [("s1", "m1"), ("s1", "m2"), ("s1", "none"), ("other", "m1")]
    plans = _plans(built, lambda: view.requests_of_watched(pairs))
    _only_index_reads(plans)
    assert any("source_watched" in row for _, plan in plans for row in plan)
    assert any("request_source" in row for _, plan in plans for row in plan)
    found = view.requests_of_watched(pairs)
    by_hand: dict = {}
    for saved_item in view.list("source"):
        pair = ((saved_item.data.get("watched") or {}).get("source"), (saved_item.data.get("watched") or {}).get("key"))
        for request in view.list("request"):
            if request.data.get("source") == saved_item.id and pair in pairs:
                by_hand.setdefault(pair, []).append(request.id)
    assert {p: [r.id for r in rs] for p, rs in found.items()} == {
        p: sorted(ids, key=lambda i: int(i.split("-")[1])) for p, ids in by_hand.items()
    }
    assert len(found[("s1", "m1")]) == 2 and ("s1", "none") not in found and ("other", "m1") not in found


def test_the_requests_of_changes_that_recorded_no_op_are_found_by_index(built):
    view = built.read()
    plans = _plans(built, lambda: view.requests_of_changesets(view.changesets_without_ops()))
    _only_index_reads(plans)
    assert any("changeset_no_ops" in row for _, plan in plans for row in plan)
    assert any("request_changeset" in row for _, plan in plans for row in plan)
    empty = {c.id for c in view.list("changeset") if not c.data["ops"] and c.data["status"] == "applied"}
    assert view.changesets_without_ops() == empty and len(empty) == 2
    assert [r.data["changeset"] for r in view.requests_of_changesets(empty)] == sorted(
        empty, key=lambda i: int(i.split("-")[1])
    )
    assert view.requests_of_changesets([]) == [] and view.requests_of_changesets(["CS-99999"]) == []


def test_in_a_scope_that_read_every_unfinished_request_those_of_intakes_come_from_it_with_the_same_answer(built):
    alone = [r.id for r in built.read().requests_unfinished_for(["s1", "nobody"])]
    with built.read_scope():
        view = built.read()
        assert len(view.requests_unfinished()) > len(alone)
        statements = []
        conn = built._conn
        conn.set_trace_callback(statements.append)
        try:
            chosen = [r.id for r in view.requests_unfinished_for(["s1", "nobody"])]
        finally:
            conn.set_trace_callback(None)
    assert chosen == alone
    assert not [s for s in statements if "request_unfinished" in s]


# ---- records parsed once for a read scope (S-0834) ------------------------------------------------------------------


def _statements(store: Store, call) -> list[str]:
    seen: list[str] = []
    conn = store._conn
    conn.set_trace_callback(seen.append)
    try:
        call()
    finally:
        conn.set_trace_callback(None)
    return [s for s in seen if _STATEMENT.match(s)]


def test_a_record_read_twice_in_a_scope_is_parsed_once_and_the_same_to_every_read(seeded):
    with seeded.read_scope():
        view = seeded.read()
        first = view.list("action")[0]
        once = view.get("action", first.id)
        again = view.get("action", first.id)
        listed = next(r for r in view.shared_list("action") if r.id == first.id)
        many = view.get_many("action", [first.id])[first.id]
        assert once is again is listed is many
        assert once.data == first.data and once.version == first.version
    # Outside a scope each read is a record of its own.
    view = seeded.read()
    assert view.get("action", first.id) is not view.get("action", first.id)


def test_a_record_parsed_for_a_scope_refuses_a_change_and_is_dropped_by_a_write(fresh):
    store = fresh
    person = store.read().list("person")[0]
    with store.read_scope():
        shared = store.read().get("person", person.id)
        with pytest.raises(frozen.SharedRecordChanged):
            shared.data["full_name"] = "Changed"
        with store.transaction() as tx:
            tx.update("person", person.id, {"full_name": "Renamed"}, _PM, read_version=person.version)
        after = store.read().get("person", person.id)
        assert after.data["full_name"] == "Renamed" and after is not shared


def test_a_narrowed_shared_read_is_what_a_filter_of_the_whole_kind_gives_with_no_more_statements(seeded):
    with seeded.read_scope():
        view = seeded.read()
        whole = view.shared_list("action")
        statements = _statements(
            seeded,
            lambda: (
                view.shared_valued("action", "status", ("open", "held")),
                view.shared_having("action", ("on_hold", "draft_offer", "event")),
                view.shared_among("action", [a.id for a in whole[:5]]),
            ),
        )
        assert statements == []  # all answered from the one read of the kind
        assert [a.id for a in view.shared_valued("action", "status", ("open", "held"))] == [
            a.id for a in whole if a.data.get("status") in ("open", "held")
        ]
        having = view.shared_having("action", ("on_hold", "draft_offer", "event"))
        wanted = [a.id for a in whole if any(a.data.get(f) for f in ("on_hold", "draft_offer", "event"))]
        assert set(wanted) <= {a.id for a in having}  # never leaves out a record that holds one of them
        assert [a.id for a in view.shared_among("action", [a.id for a in whole[:5]])] == [a.id for a in whole[:5]]


def test_a_record_with_a_value_in_the_field_is_read_by_the_narrowed_read_and_one_without_is_not(fresh):
    store = fresh
    with store.transaction() as tx:
        held = tx.create(
            "action",
            {
                "text": "Hold test",
                "owners": [{"person": "PER-1"}],
                "on_hold": {"waiting_for": "a reply", "since": "2026-12-01"},
            },
            _PM,
        )
        plain = tx.create("action", {"text": "No hold", "owners": [{"person": "PER-1"}]}, _PM)
    with store.read_scope():
        found = {a.id for a in store.read().shared_having("action", ("on_hold",))}
        assert held.id in found and plain.id not in found


def test_a_name_inside_a_nested_record_never_hides_a_value_in_the_field_of_the_same_name():
    from engine.storage.store import _may_hold

    mark = '"on_hold":'
    assert not _may_hold('{"on_hold":null,"text":"x"}', mark)
    assert not _may_hold('{"text":"x"}', mark)
    assert _may_hold('{"on_hold":{"waiting_for":"a"},"text":"x"}', mark)
    assert _may_hold('{"ext":{"on_hold":null},"on_hold":{"waiting_for":"a"}}', mark)  # the nested null is not its null


def test_a_projection_from_a_kind_already_read_is_what_a_fresh_read_gives(seeded):
    fields = ("text", "owners", "status", "due")
    fresh_rows = seeded.read().project("action", fields)
    with seeded.read_scope():
        view = seeded.read()
        view.shared_list("action")  # parsed whole: answered from those records
        assert view.project("action", fields) == fresh_rows
    with seeded.read_scope():
        view = seeded.read()
        view.list("action")  # read whole, not parsed: answered from the rows when the kind is short, else asked again
        assert view.project("action", fields) == fresh_rows
    with seeded.read_scope():
        view = seeded.read()
        view.list("person")
        assert view.project("person", ("full_name", "aliases")) == seeded.read().project(
            "person", ("full_name", "aliases")
        )


def test_the_requests_of_some_intakes_are_those_the_marked_requests_give_for_them(seeded):
    from engine import source_intake

    view = seeded.read()
    everything = source_intake.unseen(view)
    sources = sorted(everything)[:3] or ["no-such-source"]
    narrowed = source_intake.unseen(view, sources)
    assert {s: [r.id for r in rs] for s, rs in narrowed.items()} == {
        s: [r.id for r in everything[s]] for s in sources if s in everything
    }
    assert source_intake.unseen(view, []) == {}


def test_the_requests_of_intakes_are_a_search_on_the_intake_index(seeded):
    _only_index_reads(_plans(seeded, lambda: seeded.read().requests_of_intakes(["a", "b"])))


def test_the_new_narrow_reads_of_today_changes_and_the_status_are_searches_never_scans_of_the_table(seeded):
    with seeded.read_scope():
        view = seeded.read()
        plans = _plans(
            seeded,
            lambda: (
                view.requests_awaiting(),
                view.unfinished_requests_by_state(),
                view.request_sources_of_origin("pm"),
                view.shared_mentioning("changeset", '"held"'),
                view.exists_apart_from("run", {"outcome": "ok"}, "task", "check"),
                view.shared_since("run", "started_at", "2000-01-01"),
                view.project("snapshot", ("title",), mentioning=("a",)),
            ),
        )
        _only_index_reads(plans)


def test_the_counts_of_unfinished_requests_are_the_counts_of_walking_every_request(seeded):
    with seeded.read_scope():
        view = seeded.read()
        walked: dict[str, int] = {}
        for request in view.list("request"):
            if request.data["state"] != "done":
                walked[request.data["state"]] = walked.get(request.data["state"], 0) + 1
        assert view.unfinished_requests_by_state() == walked


def _selects(store: Store, call) -> list[str]:
    seen: list[str] = []
    store._conn.set_trace_callback(seen.append)
    try:
        call()
    finally:
        store._conn.set_trace_callback(None)
    return [sql for sql in seen if _STATEMENT.match(sql)]


def test_fields_projected_in_a_scope_answer_a_narrower_projection_with_no_statement(seeded):
    """The status reads the queued requests' fields for the counts and the state: one statement, and each
    answer the one that reading it alone gives (S-1183)."""
    wide = ("cause", "dismissed", "set_aside", "approval", "created_at")
    narrow = ("created_at", "dismissed")
    alone = seeded.read().project("request", narrow, {"state": "queued"})
    other = seeded.read().project("request", ("approval",), {"state": "done"})
    with seeded.read_scope():
        view = seeded.read()
        first: list = []
        ran = _selects(seeded, lambda: first.extend(view.project("request", wide, {"state": "queued"})))
        assert len(ran) == 1
        answer: list = []
        assert _selects(seeded, lambda: answer.extend(view.project("request", narrow, {"state": "queued"}))) == []
        assert answer == alone
        # Other records, or a field the wider read did not ask for, are read.
        assert len(_selects(seeded, lambda: view.project("request", ("approval",), {"state": "done"}))) == 1
        assert view.project("request", ("approval",), {"state": "done"}) == other
        assert len(_selects(seeded, lambda: view.project("request", ("task",), {"state": "queued"}))) == 1
        # What a caller does to its answer does not reach the next caller's.
        answer.clear()
        assert view.project("request", narrow, {"state": "queued"}) == alone


def test_runs_since_a_day_read_in_a_scope_answer_a_later_day_with_no_statement(seeded):
    runs = seeded.read().list("run")
    days = sorted({str(r.data["started_at"])[:10] for r in runs})
    assert days
    early, late = "2000-01-01", days[len(days) // 2]
    by_hand = [r.id for r in runs if str(r.data["started_at"])[:10] >= late]
    alone = [r.id for r in seeded.read().shared_since("run", "started_at", late)]
    assert alone == by_hand
    with seeded.read_scope():
        view = seeded.read()
        view.shared_since("run", "started_at", early)
        got: list = []
        assert _selects(seeded, lambda: got.extend(view.shared_since("run", "started_at", late))) == []
        assert [r.id for r in got] == by_hand
