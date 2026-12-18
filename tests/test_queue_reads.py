"""Today's queue reads what it uses (S-1176): a kind's records that hold a value in a field are found through an index,
the changes held for a Keep and the changes an AI run made are found without reading a change, one field of many
records is read in the database, and a few records of a kind not yet read whole are read by their ids alone."""

from __future__ import annotations

from pathlib import Path

import pytest

from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

_PM = WriteContext(actor="pm", trust="trusted", op="test")
NOW = "2030-03-04T10:00:00+00:00"


@pytest.fixture
def store(tmp_path: Path) -> Store:
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    opened = Store(ws.db_path)
    yield opened
    opened.close()


def _statements(store: Store, call) -> list[str]:
    seen: list[str] = []
    store._conn.set_trace_callback(seen.append)
    try:
        call()
    finally:
        store._conn.set_trace_callback(None)
    return [s for s in seen if s.lstrip().upper().startswith(("SELECT", "WITH"))]


def _actions(store: Store, count: int, with_reminder: set[int]) -> list[str]:
    ids = []
    with store.transaction() as tx:
        for n in range(count):
            data = {"text": f"Task {n}", "owners": [{"person": "PER-1"}], "status": "open"}
            if n in with_reminder:
                data["remind_at"] = NOW
            ids.append(tx.create("action", data, _PM).id)
    return ids


def test_the_records_holding_a_value_in_a_field_are_found_by_the_index_and_no_other_record_is_read(store):
    ids = _actions(store, 40, {3, 17, 29})
    with store.read_scope():
        view = store.read()
        found = []
        statements = _statements(store, lambda: found.extend(view.shared_having("action", ("remind_at",))))
        assert [a.id for a in found] == [ids[3], ids[17], ids[29]]
        assert len(statements) == 1 and "INDEXED BY having_action" in statements[0]
        # Another field of the kind, or the same again: no more statements, and never a pass over the kind.
        again = _statements(store, lambda: view.shared_having("action", ("remind_at",)))
        none = _statements(store, lambda: view.shared_having("action", ("draft_offer", "event")))
        assert again == [] and none == []
        assert view.shared_having("action", ("draft_offer", "event")) == []


def test_a_field_without_an_index_is_still_answered_by_a_pass_over_the_kind(store):
    ids = _actions(store, 6, set())
    with store.read_scope():
        view = store.read()
        assert set(ids) <= {a.id for a in view.shared_having("action", ("status",))}


def test_the_changes_that_can_hold_an_op_are_found_by_status_without_reading_a_change(store):
    with store.transaction() as tx:
        made = {
            status: tx.create(
                "changeset",
                {"request": "REQ-1", "ops": [], "status": status, "trust": "trusted", "created_at": NOW},
                _PM,
            ).id
            for status in ("held", "applied", "rejected", "undone", "partly_undone")
        }
    with store.read_scope():
        view = store.read()
        found: list[str] = []
        statements = _statements(
            store, lambda: found.extend(view.ids_valued("changeset", "status", ("held", "rejected")))
        )
        assert found == sorted([made["held"], made["rejected"]], key=lambda i: int(i.split("-")[1]))
        assert len(statements) == 1 and "INDEXED BY changeset_status" in statements[0]
        assert "data" not in statements[0].split("WHERE")[0].replace("json_extract(data", "")
        with pytest.raises(Exception, match="no index"):
            view.ids_valued("changeset", "summary", ("x",))


def test_the_changes_an_ai_run_made_are_found_from_the_index_alone(store):
    with store.transaction() as tx:
        made = {}
        for name, run in (("by_run", "RUN-1"), ("by_rule", None), ("by_run_too", "RUN-2")):
            made[name] = tx.create(
                "changeset",
                {"request": "REQ-1", "ops": [], "status": "applied", "trust": "trusted", "created_at": NOW, "run": run},
                _PM,
            ).id
    with store.read_scope():
        view = store.read()
        found: list[str] = []
        statements = _statements(store, lambda: found.extend(view.ids_with_run()))
        assert found == [made["by_run"], made["by_run_too"]]
        assert len(statements) == 1 and "INDEXED BY changeset_run" in statements[0]
        assert _statements(store, view.ids_with_run) == []
    with store.read_scope():  # the changes already read whole answer it: no second statement
        view = store.read()
        view.shared_list("changeset")
        assert _statements(store, lambda: found.extend(view.ids_with_run())) == []
        assert found[-2:] == [made["by_run"], made["by_run_too"]]


def test_one_field_of_many_records_is_read_in_the_database_and_none_is_parsed(store):
    ids = _actions(store, 6, set())
    with store.transaction() as tx:
        first = tx.create("question", {"title": "Which?", "to": "PER-1", "status": "open"}, _PM).id
    with store.read_scope():
        view = store.read()
        got: dict = {}
        statements = _statements(
            store, lambda: got.update(view.values_of("action", "status", [*ids, "ACT-9999", first]))
        )
        assert got == dict.fromkeys(ids, "open")  # an id of another kind or none is left out
        assert len(statements) == 1
        assert view.values_of("action", "status", []) == {}
        with pytest.raises(Exception, match="no field"):
            view.values_of("action", "status'; --", ids)


def test_a_few_records_by_id_do_not_read_the_whole_kind_unless_the_scope_already_has_it(store):
    ids = _actions(store, 30, set())
    with store.read_scope():
        view = store.read()
        got: list = []
        statements = _statements(store, lambda: got.extend(view.shared_among("action", [ids[5], ids[2], "ACT-9999"])))
        assert [a.id for a in got] == [ids[2], ids[5]]
        assert len(statements) == 1 and "id IN" in statements[0]
        whole = view.list("action")  # the scope reads the kind whole
        assert {*ids} <= {a.id for a in whole}
        again = view.shared_among("action", [ids[5], ids[2]])
        assert [a.id for a in again] == [ids[2], ids[5]]
