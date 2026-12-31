"""The reads stay quick as changes waiting for the person's look pile up (S-1195): Today's queue leaves out a batch that
is only an acknowledgement without reading its request or change, `changes/any` stops at the first change the list
would show, and the Changes list reads the records its rows name in a few statements however many rows there are. What
anyone sees is the same: Today lists none of those batches, Handled lists every one, and the list has every row."""

from __future__ import annotations

import collections
from datetime import UTC, datetime

import pytest

from engine.storage import WriteContext
from engine.storage import store as store_module
from engine.today_queue import queue
from tests.test_handled import code_mail, start
from tests.test_handled_work import QUOTE, make_result, make_source

NOW = datetime.now(UTC).replace(microsecond=0)
_CTX = WriteContext(actor="engine", trust="trusted", op="test.waiting_changes_reads")


@pytest.fixture
def app(tmp_path):
    ws, cfg, store, client, base = start(tmp_path, [code_mail(1)])
    yield ws, cfg, store, client, base
    store.close()


def _wait(ws, store, count: int, offset: int = 0, ops=None, kind: str = "action") -> list[str]:
    """`count` requests the assistant finished and left for the person's look, each with an applied item that made a
    record of `kind` (a to-do, or a note)."""
    ids = []
    for n in range(count):
        source = make_source(ws, store, key=f"w{offset + n}", title=f"Waiting item {offset + n}")
        request, changeset = make_result(store, source, state="review", ops=ops or [("action.add", "applied", QUOTE)])
        with store.transaction() as tx:  # each item names the to-do it made, as the applier leaves it
            made = tx.create(
                kind,
                {
                    "text": f"Waiting task {offset + n}",
                    **({"owners": [{"person": "PER-1"}], "status": "open"} if kind == "action" else {}),
                },
                _CTX,
            )
            cur = tx.get("changeset", changeset)
            ops_now = [{**o, "records": [{"kind": kind, "id": made.id}]} for o in cur.data["ops"]]
            tx.update("changeset", changeset, {"ops": ops_now}, _CTX, read_version=cur.version)
            # The change's own entries made the to-do, as the applier writes them.
            tx.sql("UPDATE ledger SET changeset=? WHERE kind=? AND record_id=?", (changeset, kind, made.id))
        ids.append(request)
    return ids


def _measured(store, call) -> tuple[collections.Counter, int]:
    """The records parsed (by kind) and the SELECT statements one call makes."""
    seen: list[str] = []
    count: collections.Counter = collections.Counter()
    real = store_module._stored

    def counting(row):
        count[row["kind"]] += 1
        return real(row)

    real_connect = store_module.connect

    def tracing_connect(*args, **kwargs):  # the server answers on threads of its own, each opens its connection
        conn = real_connect(*args, **kwargs)
        conn.set_trace_callback(seen.append)
        return conn

    store_module._stored = counting
    store_module.connect = tracing_connect
    for conn in list(store._all):
        conn.set_trace_callback(seen.append)
    try:
        call()
    finally:
        store_module._stored = real
        store_module.connect = real_connect
        for conn in list(store._all):
            conn.set_trace_callback(None)
    return count, sum(1 for s in seen if s.lstrip().upper().startswith(("SELECT", "WITH")))


def _queue_once(ws, cfg, store):
    with store.read_scope():
        return queue(ws, store, cfg, NOW)


def test_todays_queue_reads_no_more_for_forty_batches_waiting_than_for_three(app):
    ws, cfg, store, client, base = app
    _wait(ws, store, 3)
    few = _measured(store, lambda: _queue_once(ws, cfg, store))
    _wait(ws, store, 37, offset=3)
    many = _measured(store, lambda: _queue_once(ws, cfg, store))
    for kind in ("request", "changeset"):
        assert many[0][kind] <= few[0][kind], f"{few[0][kind]} {kind}s parsed for 3 waiting, {many[0][kind]} for 40"
    assert many[1] <= few[1] + 2, f"{few[1]} statements for 3 waiting and {many[1]} for 40"


def test_the_batches_left_out_of_todays_queue_are_all_listed_by_what_the_assistant_did(app):
    ws, cfg, store, client, base = app
    waiting = _wait(ws, store, 12)
    with store.read_scope():
        today = [line.request for line in queue(ws, store, cfg, NOW) if line.kind == "review"]
    assert today == []
    shown = [r["id"] for d in client.get(f"{base}/handled/work").json()["days"] for r in d["items"]]
    assert set(waiting) <= set(shown)


def test_a_batch_with_something_refused_is_still_a_line_on_today_among_many_that_are_not(app):
    ws, cfg, store, client, base = app
    _wait(ws, store, 8)
    refused, _ = make_result(
        store,
        make_source(ws, store, key="refused"),
        state="review",
        ops=[("action.add", "applied", QUOTE), ("action.add", "refused", None)],
    )
    with store.read_scope():
        today = [line.request for line in queue(ws, store, cfg, NOW) if line.kind == "review"]
    assert today == [refused]


def test_a_batch_whose_change_was_confirmed_is_left_out_of_todays_read_and_listed_nowhere_as_waiting(app):
    ws, cfg, store, client, base = app
    source = make_source(ws, store, key="done-look")
    request, _ = make_result(store, source, state="review", reviewed=True)
    with store.read_scope():
        assert [line for line in queue(ws, store, cfg, NOW) if line.request == request] == []


def test_changes_any_parses_a_page_of_requests_however_many_are_listed(app):
    ws, cfg, store, client, base = app
    _wait(ws, store, 120)
    found, _ = _measured(store, lambda: client.get(f"{base}/changes/any"))
    parsed = found["request"]
    answer = client.get(f"{base}/changes/any")
    assert answer.status_code == 200 and answer.json() == {"any": True}
    assert parsed < 100, f"parsed {parsed} records to say that 120 changes are listed"


def test_changes_any_is_false_when_nothing_is_listed_and_true_for_a_waiting_change(tmp_path):
    ws, cfg, store, client, base = start(tmp_path, [])
    try:
        before = client.get(f"{base}/changes/any").json()
        _wait(ws, store, 1)
        after = client.get(f"{base}/changes/any").json()
    finally:
        store.close()
    assert before == {"any": False} and after == {"any": True}


def test_the_changes_list_reads_what_its_rows_name_in_statements_that_do_not_grow_with_the_rows(app):
    ws, cfg, store, client, base = app
    _wait(ws, store, 5, kind="note")
    client.get(f"{base}/changes")  # the first read makes what every read shares
    _, few = _measured(store, lambda: client.get(f"{base}/changes"))
    _wait(ws, store, 55, offset=5, kind="note")
    answer = client.get(f"{base}/changes")
    _, many = _measured(store, lambda: client.get(f"{base}/changes"))
    waiting = [row for row in answer.json() if row["state"] == "review"]
    assert len(waiting) >= 60, "every waiting change is still a row of the list"
    assert many <= few + 4, f"{few} statements for 5 waiting and {many} for 60"
