"""The narrow reads Waiting, Handled and the follow-up counts make (S-1054): each gives the answer of the whole read it
replaces. The list of work taken care of reads the requests made within the keep window, the open and held actions
come from their status index, the endings that wait for a Keep come from the changes that can hold one, and What changed
counts the requests that can wait for a look. A reference in each test is the earlier way: every record, filtered in
Python."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from engine import action_reads, handled_work, promises, sides, waiting
from engine.storage import WriteContext, frozen
from tests.test_handled import code_mail, start
from tests.test_handled_work import make_result, make_source

_CTX = WriteContext(actor="engine", trust="trusted", op="test.waiting_handled_reads")
NOW = datetime.now(UTC).replace(microsecond=0)


@pytest.fixture
def app(tmp_path):
    ws, cfg, store, client, base = start(tmp_path, [code_mail(1)])
    yield ws, cfg, store, client, base
    store.close()


def _reference_results(store, cfg, now, side=None):
    """The ids of the results the earlier read listed: every request asked of `is_result`, then the keep window."""
    view = store.read()
    cutoff = handled_work.kept_since(cfg, now)
    found = []
    for request in view.list("request"):
        got = handled_work.is_result(view, cfg, request)
        if got is None or handled_work._expired(got[1]["created_at"], cutoff):
            continue
        _source, watched = handled_work._source_of(view, got[1])
        if side is not None and not sides.watch_source_in_side(view, cfg, watched.get("source"), side):
            continue
        found.append(request.id)
    return sorted(found)


def test_results_are_the_requests_the_whole_read_listed_at_the_edges_of_the_keep_window(app):
    ws, cfg, store, _client, _base = app
    days = cfg.watch.handled_keep_days
    inside = timedelta(days=days) - timedelta(minutes=5)
    outside = timedelta(days=days) + timedelta(minutes=5)
    kept = [
        make_result(store, make_source(ws, store, key="a"), at=NOW)[0],
        make_result(store, make_source(ws, store, key="b"), at=NOW - inside)[0],
        # A time with an offset reads as another day in its own date, so the day read in the database is a day off.
        make_result(
            store,
            make_source(ws, store, key="c"),
            at=(NOW - inside).astimezone(timezone(timedelta(hours=13))),
        )[0],
    ]
    make_result(store, make_source(ws, store, key="d"), at=NOW - outside)
    make_result(store, make_source(ws, store, key="e"), at=NOW - timedelta(days=days + 40))
    make_result(store, make_source(ws, store, key="f"), at=NOW, dismissed=True)
    make_result(store, make_source(ws, store, key="g"), at=NOW, state="review")
    make_result(store, make_source(ws, store, key="h"), at=NOW, ops=[("action.add", "refused", None)])
    listed = sorted(r["id"] for r in handled_work.results(ws, store, cfg, NOW))
    assert listed == _reference_results(store, cfg, NOW)
    assert set(kept) <= set(listed) and len(listed) == len(kept)


def test_results_narrowed_to_a_side_are_the_requests_the_whole_read_listed(app):
    ws, cfg, store, _client, _base = app
    for key in ("a", "b", "c"):
        make_result(store, make_source(ws, store, key=key), at=NOW)
    for side in sides.side_ids(store.read(), cfg):
        assert sorted(r["id"] for r in handled_work.results(ws, store, cfg, NOW, side)) == _reference_results(
            store, cfg, NOW, side
        )


def test_the_side_of_a_source_is_the_same_worked_out_once_or_each_time(app):
    ws, cfg, store, _client, _base = app
    sides.set_business(ws, store, cfg, "Second Side Example", kind="business")
    ids = [source.id for source in cfg.watch.sources] + ["no-such-source", None]
    each_time = [sides._watch_source_side(store.read(), cfg, i) for i in ids]
    with store.read_scope():
        once = [sides.watch_source_side(store.read(), cfg, i) for i in ids]
        again = [sides.watch_source_side(store.read(), cfg, i) for i in ids]
    assert once == again == each_time


def _action(tx, status, **fields):
    return tx.create(
        "action", {"text": f"Do {status}", "owners": [{"person": "P-1"}], "status": status, **fields}, _CTX
    ).id


def test_the_open_and_held_actions_are_the_ones_the_whole_read_filtered(app):
    _ws, _cfg, store, _client, _base = app
    with store.transaction() as tx:
        made = {status: _action(tx, status) for status in ("open", "held", "done", "dropped")}
        gone = _action(tx, "open")
        tx.delete("action", gone, _CTX, read_version=tx.get("action", gone).version)
    reference = [a.id for a in store.read().list("action") if a.data["status"] in ("open", "held")]
    with store.read_scope():
        view = store.read()
        assert [a.id for a in action_reads.still_to_do(view)] == reference
        assert [a.id for a in action_reads.open_only(view)] == [
            a.id for a in store.read().list("action") if a.data["status"] == "open"
        ]
        assert made["open"] in reference and made["held"] in reference
    with store.read_scope():
        view = store.read()
        view.shared_list("action")  # a scope that already read every action whole answers from that read
        assert [a.id for a in action_reads.still_to_do(view)] == reference
        assert made["done"] not in reference and made["dropped"] not in reference and gone not in reference
    if frozen.FREEZE_SHARED:
        with store.read_scope(), pytest.raises(TypeError):
            action_reads.still_to_do(store.read())[0].data["text"] = "changed"


def _change(tx, status, ops, *, request_state="review", dismissed=False, reviewed=False):
    request = tx.create(
        "request",
        {"task": "extract", "origin": "input", "state": request_state, "created_at": NOW.isoformat()},
        _CTX,
    )
    change = tx.create(
        "changeset",
        {
            "request": request.id,
            "summary": "A change.",
            "ops": ops,
            "status": status,
            "trust": "trusted",
            "reviewed": reviewed,
            "created_at": NOW.isoformat(),
        },
        _CTX,
    )
    fields = {"changeset": change.id, **({"dismissed": True, "dismissed_from": "queued"} if dismissed else {})}
    tx.update("request", request.id, fields, _CTX, read_version=request.version)
    return request.id, change.id


def _held(action, status="held", name="action.close"):
    return [{"index": 0, "op": {"op": name, "id": action}, "status": status, "label": "x", "group": "g", "records": []}]


def _reference_pending(view, hidden=frozenset()):
    """The earlier read: every change, and every request that has one."""
    changesets = {c.id: c.data for c in view.shared_list("changeset")}
    live = {
        str(r.data["changeset"])
        for r in view.marked("request", "changeset")
        if r.data.get("changeset") in changesets and not r.data.get("dismissed") and r.id not in hidden
    }
    return promises.held_endings(changesets, live)


def test_the_endings_that_wait_for_a_keep_are_the_ones_every_change_gave(app):
    _ws, _cfg, store, _client, _base = app
    with store.transaction() as tx:
        waits = _action(tx, "open")
        _change(tx, "held", _held(waits))
        _change(tx, "held", _held(_action(tx, "open"), name="action.drop"))
        _change(tx, "partly_undone", _held(_action(tx, "open"), name="action.move"))
        _change(tx, "rejected", _held(_action(tx, "open")))
        _change(tx, "held", _held(_action(tx, "open")), dismissed=True)
        _change(tx, "applied", _held(_action(tx, "open"), status="applied"), request_state="done")
        _change(tx, "undone", _held(_action(tx, "open"), status="undone"), request_state="done")
        hidden_request, _ = _change(tx, "held", _held(_action(tx, "open")))
    view = store.read()
    assert promises.pending_endings(view) == _reference_pending(view) and waits in promises.pending_endings(view)
    assert promises.pending_endings(view, {hidden_request}) == _reference_pending(view, {hidden_request})
    with store.read_scope():
        scoped = store.read()
        assert promises.pending_endings(scoped) == _reference_pending(scoped)
        scoped.shared_list("changeset")  # a scope that read every change whole answers from that read
        assert promises.pending_endings(scoped) == _reference_pending(scoped)


def _reference_unchecked(view, cfg, now):
    """What What changed counted before: every request that has a change, filtered in Python."""
    from engine import change_rows, review_batches
    from engine.today_queue import request_project

    since = change_rows.window_start(cfg, now)
    reviewed = {i: marked for i, marked in view.project("changeset", ("reviewed",))}
    mine = [
        r
        for r in view.marked("request", "changeset")
        if not r.data.get("dismissed")
        and r.data["state"] in ("review", "done")
        and r.data.get("changeset")
        and review_batches.may_wait_for_looks_good(r.data, reviewed.get(r.data["changeset"]))
    ]
    changes = view.get_many("changeset", {r.data["changeset"] for r in mine})
    found = []
    for req in mine:
        cs = changes.get(req.data["changeset"])
        if cs is None or not review_batches.waits_for_looks_good(req.data, cs.data):
            continue
        if change_rows.hidden(req.data, cs.data, cfg, since):
            continue
        found.append(waiting._thing(view, cfg, request_project(view, req, cs.data)))
    return found


def test_what_changed_counts_the_requests_the_whole_read_counted(app):
    _ws, cfg, store, _client, _base = app
    with store.transaction() as tx:
        for state in ("review", "done", "queued", "failed"):
            for reviewed in (False, True):
                for dismissed in (False, True):
                    _change(tx, "applied", _held("X", status="applied", name="action.add"), request_state=state)
                    _change(
                        tx,
                        "applied",
                        _held("X", status="applied", name="action.add"),
                        request_state=state,
                        reviewed=reviewed,
                        dismissed=dismissed,
                    )
    view = store.read()
    now = NOW + timedelta(minutes=1)
    counted = waiting._unchecked(view, cfg, now)
    assert counted == _reference_unchecked(view, cfg, now) and counted
