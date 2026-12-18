"""The snapshot harness (S-1099): two captures of one workspace on one build are the same file, and a change in what a
route answers is named."""

import json
from datetime import datetime

from engine.storage import Store, WriteContext
from tools.perf import snapshot
from tools.perf.seed import seed_workspace

_PM = WriteContext(actor="pm", trust="trusted", op="test")


def test_a_route_whose_answer_or_status_changed_is_named():
    before = {"a": {"status": 200, "body": {"n": 1}}, "b": {"status": 200, "body": []}, "c": {"status": 200, "body": 1}}
    after = {"a": {"status": 200, "body": {"n": 2}}, "b": {"status": 500, "body": []}, "c": {"status": 200, "body": 1}}
    assert snapshot.differences(before, after) == ["a", "b"]
    assert snapshot.differences(before, before) == []
    assert snapshot.differences(before, {"a": before["a"]}) == ["b", "c"]


def test_two_captures_of_one_workspace_agree_and_an_edit_to_it_shows(tmp_path):
    root = tmp_path / "ws"
    report = seed_workspace(root, "small")
    names = ["status", "today_todo", "people"]
    first, second = snapshot.capture(root, names), snapshot.capture(root, names)
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    assert all(answer["status"] == 200 for answer in first.values())
    assert snapshot.anchor_of(root) == datetime.fromisoformat(report.anchor.replace("Z", "+00:00"))
    store = Store(root / "thimbleby.db")
    try:
        with store.transaction() as tx:
            person = tx.list("person")[0]
            tx.update("person", person.id, {"full_name": "Someone Renamed"}, _PM, read_version=person.version)
    finally:
        store.close()
    assert "people" in snapshot.differences(first, snapshot.capture(root, names))
    # The capture works on a copy: the workspace itself is as the edit left it.
    assert snapshot.capture(root, names) == snapshot.capture(root, names)


def test_every_route_the_workload_names_is_the_same_in_two_captures_of_one_workspace(tmp_path):
    root = tmp_path / "ws"
    seed_workspace(root, "small")
    first, second = snapshot.capture(root), snapshot.capture(root)
    assert snapshot.differences(first, second) == []
    assert all(answer["status"] == 200 for answer in first.values())
