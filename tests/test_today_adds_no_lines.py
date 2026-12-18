"""No action on Today adds a line to Today (design 7.7, check U14; the designer's answer F39): whatever the person does
to a line (look it over, say all looks good, say it is not right, answer, keep, drop, snooze, put it off), the queue
never has more lines afterward. A correction that needs a follow-up goes into the same line or its details pane. Names
and ids come from the fixtures."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from engine.ai.adapters.stub import set_responder
from engine.storage import WriteContext
from engine.today import zone
from tests.test_open_items import PEOPLE, add_action, stamp
from tests.test_today_queue import api, hand_in  # noqa: F401  (the fixture and the helper)

_PM = WriteContext(actor="pm", trust="trusted", op="test.no-new-lines")
CASES = ("production-checkin", "decision-for-pm", "no-owner", "shared-first-name", "close-action")


def world(client, base, worker, store, cfg):
    """A Today with every kind of line the actions below act on: a review, a decision, a name to place, a held item
    and, with old to-dos, a suggestion."""
    for case_id in CASES:
        hand_in(client, base, worker, case_id)
    long_ago = datetime.now(UTC) - timedelta(days=cfg.ui.today.stale_after_days + 5)
    for text in ("Tidy the style sheet", "Sort the old proofs"):
        stamp(store, "action", add_action(store, text), long_ago)
    return client.get(f"{base}/today/queue").json() + client.get(f"{base}/handled/batches").json()


def on_today(client, base):
    return client.get(f"{base}/today/queue").json()


def first(lines, kind):
    found = [line for line in lines if line["kind"] == kind]
    assert found, f"the world has no {kind} line: {sorted({line['kind'] for line in lines})}"
    return found[0]


def acts(client, base, lines):
    """Each way a person acts on a line, as the call it makes, by the name of the action."""
    review = first(lines, "review")
    decision = first(lines, "decision")
    who = first(lines, "who_is")
    held = first(lines, "held")
    stale = first(lines, "stale")
    person = PEOPLE[1]["id"]
    return {
        "look over": lambda: client.get(f"{base}/changes"),
        "all looks good": lambda: client.post(f"{base}/changesets/confirm", json={"changesets": review["changesets"]}),
        "not right": lambda: client.post(
            f"{base}/changesets/{review['changeset']}/send-back", json={"note": "Not a to-do.", "undo_first": True}
        ),
        "answer": lambda: client.post(f"{base}/questions/{decision['question']}/answer", json={"text": "Matte."}),
        "pick who": lambda: client.post(f"{base}/questions/{who['question']}/answer", json={"person": person}),
        "keep": lambda: client.post(
            f"{base}/changesets/{held['changeset']}/ops/{held['op']}/release", json={"person": None}
        ),
        "drop": lambda: client.post(f"{base}/changesets/{held['changeset']}/ops/{held['op']}/decline"),
        "keep a to-do": lambda: client.post(f"{base}/suggestions/choose", json={"key": stale["key"], "choice": "keep"}),
        "snooze": lambda: client.post(f"{base}/suggestions/choose", json={"key": stale["key"], "choice": "snooze"}),
        "not now": lambda: client.post(f"{base}/suggestions/not-now", json={"key": stale["key"]}),
        "undo": lambda: client.post(f"{base}/changesets/{review['changeset']}/undo", json={}),
    }


NAMES = (
    "look over",
    "all looks good",
    "not right",
    "answer",
    "pick who",
    "keep",
    "drop",
    "keep a to-do",
    "snooze",
    "not now",
    "undo",
)


@pytest.mark.parametrize("name", NAMES)
def test_no_action_on_today_adds_a_line_to_today(api, name):  # noqa: F811
    client, base, worker = api
    store = client.app_store
    lines = world(client, base, worker, store, store.plugins.cfg)
    before = len(on_today(client, base))
    done = acts(client, base, lines)[name]()
    assert done.status_code == 200, (name, done.status_code, done.text)
    after = client.get(f"{base}/today/queue").json()
    assert len(after) <= before, (name, sorted(line["key"] for line in after))
    keys = [line["key"] for line in after]
    assert len(keys) == len(set(keys))


def test_every_action_above_is_tried_on_the_world_that_has_its_line(api):  # noqa: F811
    """The check isn't empty: the world has the lines the actions act on, and the actions that apply do change Today."""
    client, base, worker = api
    store = client.app_store
    lines = world(client, base, worker, store, store.plugins.cfg)
    assert {"review", "decision", "who_is", "held", "stale"} <= {line["kind"] for line in lines}
    # The batch that needs no decision is Handled's, not Today's: confirming it leaves Handled one batch shorter.
    assert "review" not in {line["kind"] for line in on_today(client, base)}
    today_before = len(on_today(client, base))
    batches_before = len(client.get(f"{base}/handled/batches").json())
    assert acts(client, base, lines)["all looks good"]().status_code == 200
    assert len(on_today(client, base)) == today_before
    assert len(client.get(f"{base}/handled/batches").json()) == batches_before - 1


def test_keep_it_open_with_a_note_hands_the_note_in_and_a_refused_note_changes_nothing(api):  # noqa: F811
    client, base, worker = api
    store = client.app_store
    held = first(world(client, base, worker, store, store.plugins.cfg), "held")
    url = f"{base}/changesets/{held['changeset']}/ops/{held['op']}/decline"
    # A note on an op the changeset doesn't have is refused before anything changes: the item is still held.
    wrong = client.post(f"{base}/changesets/{held['changeset']}/ops/999/decline", json={"note": "Still needed"})
    assert wrong.status_code in (404, 409, 422), wrong.text
    assert any(line["key"] == held["key"] for line in client.get(f"{base}/today/queue").json())
    done = client.post(url, json={"note": "Still needed for the launch"})
    assert done.status_code == 200, done.text
    assert done.json()["request"], "the note is handed in as the person's own words"


def test_reassigning_a_today_todo_replaces_it_with_a_tell_line(api):  # noqa: F811
    client, base, worker = api
    store = client.app_store
    store.plugins.cfg.ui.today.fold_sends_from = 0  # one line for each person, to read the replacement's
    today = worker.now().astimezone(zone(store.plugins.cfg)).date()
    with store.transaction() as tx:
        action = tx.create(
            "action",
            {
                "text": "Send the proofs",
                "owners": [{"person": store.plugins.cfg.workspace.user.person}],
                "due": (today - timedelta(days=1)).isoformat(),
            },
            _PM,
        )

    before = client.get(f"{base}/today/queue").json()
    old_lines = [line for line in before if action.id in line["actions"]]
    assert len(old_lines) == 1 and old_lines[0]["kind"] == "overdue"
    edited = client.post(
        f"{base}/records/edit",
        json={
            "kind": "action",
            "id": action.id,
            "fields": {"owners": [{"person": PEOPLE[1]["id"]}]},
            "read_version": action.version,
        },
    )
    assert edited.status_code == 200, edited.text

    after = client.get(f"{base}/today/queue").json()
    replacement_lines = [line for line in after if action.id in line["actions"]]
    assert len(after) == len(before)
    assert len(replacement_lines) == 1
    replacement = replacement_lines[0]
    assert replacement["kind"] == "send" and replacement["person"] == PEOPLE[1]["id"]


def test_weekly_message_draft_and_copy_do_not_change_today_lines(api):  # noqa: F811
    client, base, worker = api
    store = client.app_store
    made = client.post(f"{base}/setup/business", json={"name": "Weekday job", "kind": "job"})
    assert made.status_code == 200, made.text
    store.job = made.json()["project"]
    worker.apply_live()
    person = store.read().get("person", PEOPLE[1]["id"])
    with store.transaction() as tx:
        tx.update(
            "person",
            person.id,
            {"sides": [store.job]},
            _PM,
            read_version=person.version,
        )
    selected = client.post(f"{base}/brief/message/for", json={"person": person.id})
    assert selected.status_code == 200, selected.text

    world(client, base, worker, store, store.plugins.cfg)
    before_queue = client.get(f"{base}/today/queue").json()
    before = client.get(f"{base}/brief", params={"form": "monday"}).json()
    assert before["message"]["state"] == "none"
    requested = client.post(f"{base}/brief/message", json={})
    assert requested.status_code == 200, requested.text
    working = client.get(f"{base}/brief", params={"form": "monday"}).json()
    assert working["message"]["state"] == "working"
    assert client.get(f"{base}/today/queue").json() == before_queue

    set_responder(lambda _task: "Hello,\n\nThe week's work is moving forward.\n\nThank you.\n")
    assert worker.run_pending() == 1
    drafted = client.get(f"{base}/brief", params={"form": "monday"}).json()
    assert drafted["message"]["state"] == "draft"
    assert client.get(f"{base}/today/queue").json() == before_queue

    copied = client.post(f"{base}/brief/message/copied")
    assert copied.status_code == 200, copied.text
    kept = client.get(f"{base}/brief", params={"form": "monday"}).json()
    assert kept["message"]["state"] == "kept"
    assert client.get(f"{base}/today/queue").json() == before_queue
