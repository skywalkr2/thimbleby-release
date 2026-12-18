# ruff: noqa: F811
"""Follow-ups' part of the exact-send contract through the screen's own routes (S-0946 B6a.1, B6a.5, B6a.9; S-0956,
B6a.7).

A21: marking a question sent in Follow-ups, once, under the exact-content check, clears its Today obligation after a
refresh; Copy alone leaves it open; Undo restores it; unrelated items stay. The replay: the same draft is read, approved
and voided through one fingerprint whichever of Waiting to go out or Follow-ups the person reaches it from. Names and
ids come from the fixtures."""

from __future__ import annotations

from typing import Any

from tests.followup_copy import copy_of
from tests.test_draft_offer import colleague, go, offer, read, todo, write_run
from tests.test_followup_mark_sent_held import WHO, add_question, shown, status_of
from tests.test_sent_version import api  # noqa: F401  (the fixture)
from tests.test_side_needed import reachable
from tests.trust_fixture import base, env, four  # noqa: F401  (the fixtures)


def all_send_lines(api) -> list[dict[str, Any]]:
    """Today's lines about messages to send, one per person (folded into one line past a count, which holds them)."""
    found: list[dict[str, Any]] = []
    for line in api.get("/api/today/queue").json():
        if line["kind"] == "send":
            found.append(line)
        elif line["kind"] == "sends":
            found += line["parts"]
    return found


def send_lines(api, person: str = WHO) -> list[dict[str, Any]]:
    return [x for x in all_send_lines(api) if x["person"] == person]


def questions_to_send(api, person: str = WHO) -> set[str]:
    return {q for line in send_lines(api, person) for q in line["questions"]}


def mark(api, section: dict[str, Any], **more: Any):
    held = copy_of(section)
    return api.post(
        f"/api/followups/{section['person']}/mark-sent",
        json={"text": section["message"], "held": held, "scope": {"side": section.get("side")}, **more},
    )


# ---- A21: Mark sent clears the Today obligation ----


def test_copy_alone_leaves_the_question_open_on_today(api):
    section = shown(api)
    open_ids = {q["id"] for q in section["questions"] if q["status"] == "open"}
    assert open_ids and open_ids <= questions_to_send(api)
    # Copy is the screen's own: it reaches no route, so a refresh of Today still holds every question.
    api.get("/api/followups")
    assert open_ids <= questions_to_send(api)


def test_mark_sent_once_clears_the_question_from_today_after_a_refresh_and_leaves_unrelated_items(api):
    section = shown(api)
    open_ids = {q["id"] for q in section["questions"] if q["status"] == "open"}
    other_lines = sorted(x["key"] for x in all_send_lines(api) if x["person"] != WHO)
    assert other_lines, "the fixture has other people with something to send"
    assert open_ids
    sent = mark(api, section)
    assert sent.status_code == 200 and set(sent.json()["question_ids"]) == open_ids
    assert open_ids.isdisjoint(questions_to_send(api)), "Today no longer asks for what was marked sent"
    assert all(status_of(api.store, q) == "sent" for q in open_ids)
    # Unrelated items stay: every other person's send line is as it was.
    assert sorted(x["key"] for x in all_send_lines(api) if x["person"] != WHO) == other_lines
    # Once: saying it again marks nothing more.
    again = mark(api, shown(api))
    assert again.status_code in (200, 409) and (again.status_code == 409 or again.json()["questions"] == 0)


def test_undo_of_mark_sent_puts_the_question_back_on_today(api):
    section = shown(api)
    sent = mark(api, section).json()
    assert sent["question_ids"]
    undone = api.post(
        f"/api/followups/{WHO}/unmark-sent",
        json={"question_ids": sent["question_ids"], "action_ids": sent["action_ids"]},
    )
    assert undone.status_code == 200
    assert set(sent["question_ids"]) <= questions_to_send(api)


def todos_to_send(api, person: str = WHO) -> set[str]:
    return {a for line in send_lines(api, person) for a in line["actions"]}


def mark_todos(api, section: dict[str, Any]):
    """Mark sent with a message that holds only the to-dos (S-0956: the same steps for a to-do as for a question)."""
    return mark(api, section, held={**copy_of(section), "questions": []})


def test_copy_alone_leaves_the_todo_to_send_and_on_today(api):
    section = shown(api)
    todo_ids = {a["id"] for a in section["actions"] if a["to_send"]}
    assert todo_ids and todo_ids <= todos_to_send(api)
    # Copy is the screen's own: it reaches no route, so after a refresh the to-do is still To send and on Today.
    refreshed = shown(api)
    assert todo_ids <= {a["id"] for a in refreshed["actions"] if a["to_send"]}
    assert todo_ids <= todos_to_send(api)


def test_mark_sent_clears_the_todo_once_and_leaves_other_peoples_lines(api):
    section = shown(api)
    todo_ids = {a["id"] for a in section["actions"] if a["to_send"]}
    other_lines = sorted((x["key"], tuple(x["actions"])) for x in all_send_lines(api) if x["person"] != WHO)
    assert todo_ids and other_lines, "the fixture has a to-do to send, and other people with something to send"
    sent = mark_todos(api, section)
    assert sent.status_code == 200 and set(sent.json()["action_ids"]) == todo_ids
    assert todo_ids.isdisjoint(todos_to_send(api)), "Today no longer asks for what was marked sent"
    assert sorted((x["key"], tuple(x["actions"])) for x in all_send_lines(api) if x["person"] != WHO) == other_lines
    # Once: saying it again marks nothing more.
    again = mark_todos(api, shown(api))
    assert again.status_code == 409 or (again.status_code == 200 and again.json()["actions"] == 0)


def test_undo_of_mark_sent_puts_the_todo_back_on_to_send_and_on_today(api):
    section = shown(api)
    sent = mark_todos(api, section).json()
    assert sent["action_ids"]
    undone = api.post(
        f"/api/followups/{WHO}/unmark-sent",
        json={"question_ids": sent["question_ids"], "action_ids": sent["action_ids"]},
    )
    assert undone.status_code == 200
    assert set(sent["action_ids"]) <= todos_to_send(api)
    assert set(sent["action_ids"]) <= {a["id"] for a in shown(api)["actions"] if a["to_send"]}


def test_a_question_that_arrived_after_the_copy_stays_on_today(api):
    section = shown(api)
    late = add_question(api.store)
    mark(api, section)
    assert late in questions_to_send(api)


# ---- the rows carry what the screen says ----


def test_every_row_says_whose_it_is_where_since_when_and_what_next(api):
    section = shown(api)
    rows = [*section["questions"], *section["actions"]]
    assert rows
    for row in rows:
        assert row["person"] == WHO and row["person_name"] == section["name"]
        assert row["next_step"]
        assert {"waiting_since", "last_contact", "waiting_since_days", "last_contact_days", "holds_up"} <= set(row)
    assert section["reach"] and section["attachments"] == []


def test_a_row_names_the_own_to_do_that_waits_on_it(api):
    section = shown(api)
    blocker = next(a for a in section["actions"])
    with api.store.transaction() as tx:
        from tests.test_sent_version import _TEST

        mine = tx.create(
            "action",
            {
                "text": "Book the printer slot",
                "owners": [{"person": api.cfg.workspace.user.person}],
                "on_hold": {"waiting_for": "the answer", "since": "2026-10-19", "on": blocker["id"]},
            },
            _TEST,
        )
    held = next(a for a in shown(api)["actions"] if a["id"] == blocker["id"])
    assert [h["id"] for h in held["holds_up"]] == [mine.id]
    assert held["holds_up"][0]["text"] == "Book the printer slot"


# ---- the same draft, one exact-content approval ----


def test_the_same_draft_has_one_fingerprint_and_one_approval_in_waiting_to_go_out_and_in_follow_ups(four, tmp_path):
    """Replay: the draft Create a draft makes is listed (Waiting to go out) and opened by its id (Follow-ups' To send
    row) with the one fingerprint; a yes on it is the same yes either way; a change made through either voids it."""
    from fastapi.testclient import TestClient

    from api.app import create_app

    read(four)
    go(four)
    reachable(four.store, colleague(four))
    write_run(four)
    action = todo(four)
    app = create_app(four.ws, four.cfg, "replay-token", ui_dist=tmp_path / "none")
    with TestClient(app, headers={"Authorization": "Bearer replay-token"}) as http:
        (waiting,) = [a for a in http.get("/api/acts?status=draft").json()["acts"]]
        opened = http.get(f"/api/acts/{waiting['id']}").json()
        assert waiting["fingerprint"] == opened["fingerprint"]
        assert waiting["side"] == opened["side"] and waiting["attachments"] == [] and opened["recipients"]
        # The draft stays an open to-do and needs its own send approval.
        assert todo(four).data["status"] == "open" and opened["status"] == "draft" and not opened["approved_by"]
        stale_fingerprint = opened["fingerprint"]
        # A change made through one place (the review's edit) voids what the other shows.
        edited = http.post(
            f"/api/acts/{waiting['id']}/edit",
            json={
                "read_version": opened["version"],
                "parts": {**opened["parts"], "body": opened["parts"]["body"] + "!"},
            },
        )
        assert edited.status_code == 200
        now = edited.json()
        assert now["fingerprint"] != stale_fingerprint
        assert http.get(f"/api/acts/{waiting['id']}").json()["fingerprint"] == now["fingerprint"]
        assert http.get("/api/acts?status=draft").json()["acts"][0]["fingerprint"] == now["fingerprint"]
        refused = http.post(f"/api/acts/{waiting['id']}/approve", json={"fingerprint": stale_fingerprint})
        assert refused.status_code == 409, "a yes on the old content covers nothing"
        called = [r["key"] for r in now["recipients"] if r["reasons"]]
        yes = http.post(
            f"/api/acts/{waiting['id']}/approve", json={"fingerprint": now["fingerprint"], "acknowledged": called}
        )
        assert yes.status_code == 200, yes.text
        assert yes.json()["status"] == "approved"
        # And a change after the yes voids it, wherever it is made.
        again = http.get(f"/api/acts/{waiting['id']}").json()
        http.post(
            f"/api/acts/{waiting['id']}/edit",
            json={"read_version": again["version"], "parts": {**again["parts"], "body": "Another wording."}},
        )
        voided = http.get(f"/api/acts/{waiting['id']}").json()
        assert voided["status"] != "approved" and not voided["approved_by"]
        assert voided["fingerprint"] != now["fingerprint"]
    assert action.id == todo(four).id and offer(four)["act"] == waiting["id"]


def test_a_changed_recipient_address_after_the_yes_voids_it_in_both_places_and_the_draft_stays_an_open_to_do(
    four, tmp_path
):
    """S-0956: the yes covers the exact words and who they go to. After it, a change to the recipient's address makes
    the act stale in Waiting to go out and in Follow-ups' To send row alike; the old yes covers nothing and the draft
    is still an open to-do."""
    from fastapi.testclient import TestClient

    from api.app import create_app
    from tests.trust_fixture import _T

    read(four)
    go(four)
    who = colleague(four)
    reachable(four.store, who)
    write_run(four)
    app = create_app(four.ws, four.cfg, "replay-token", ui_dist=tmp_path / "none")
    with TestClient(app, headers={"Authorization": "Bearer replay-token"}) as http:
        (waiting,) = http.get("/api/acts?status=draft").json()["acts"]
        opened = http.get(f"/api/acts/{waiting['id']}").json()
        called = [r["key"] for r in opened["recipients"] if r["reasons"]]
        yes = http.post(
            f"/api/acts/{waiting['id']}/approve", json={"fingerprint": opened["fingerprint"], "acknowledged": called}
        )
        assert yes.status_code == 200 and yes.json()["status"] == "approved"
        with app.state.store.transaction() as tx:
            found = tx.get("person", who)
            tx.update(
                "person",
                who,
                {"how_to_reach": {"email": "changed.address@example.com"}},
                _T,
                read_version=found.version,
            )
        # What the act would go to is read again on every look: the fingerprint is different, so the old yes covers
        # nothing, and the first read says so on the act (no wait for a restart's sweep).
        by_id = http.get(f"/api/acts/{waiting['id']}").json()
        listed = next(a for a in http.get("/api/acts?status=stale").json()["acts"] if a["id"] == waiting["id"])
        assert by_id["fingerprint"] != opened["fingerprint"]
        for seen in (listed, by_id):
            assert seen["status"] == "stale" and not seen["approved_by"] and "target" in seen["why"]
        refused = http.post(f"/api/acts/{waiting['id']}/approve", json={"fingerprint": opened["fingerprint"]})
        assert refused.status_code == 409, "the yes on the old address covers nothing"
        assert todo(four).data["status"] == "open"


def test_two_reads_that_both_find_a_yes_no_longer_covers_an_act_mark_it_stale_once_and_neither_read_fails(
    four, tmp_path, monkeypatch
):
    """Reading acts marks an approved act stale when its yes no longer covers it. Two reads at once (Today and
    Follow-ups loading together, or a read beside the worker) can both find it approved and both reach the stale write.
    The read limiter makes two acts reads over HTTP take turns, so the race is driven on the stale check each read
    runs: two checks are held at a barrier before either takes the write lock, so both have read the act as approved;
    then neither fails, the act reads stale with no yes left on it, and the ledger records exactly one stale
    transition."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from fastapi.testclient import TestClient

    from api.app import create_app
    from engine.publisher import Publisher
    from tests.trust_fixture import _T

    read(four)
    go(four)
    who = colleague(four)
    reachable(four.store, who)
    write_run(four)
    app = create_app(four.ws, four.cfg, "race-token", ui_dist=tmp_path / "none")
    with TestClient(app, headers={"Authorization": "Bearer race-token"}) as http:
        (waiting,) = http.get("/api/acts?status=draft").json()["acts"]
        opened = http.get(f"/api/acts/{waiting['id']}").json()
        called = [r["key"] for r in opened["recipients"] if r["reasons"]]
        yes = http.post(
            f"/api/acts/{waiting['id']}/approve", json={"fingerprint": opened["fingerprint"], "acknowledged": called}
        )
        assert yes.status_code == 200 and yes.json()["status"] == "approved"
        with app.state.store.transaction() as tx:
            found = tx.get("person", who)
            tx.update("person", who, {"how_to_reach": {"email": "moved@example.com"}}, _T, read_version=found.version)

        # Both reads wait here, after each has found the act approved and before either opens a transaction.
        both_read = threading.Barrier(2, timeout=20)
        reached: list[str] = []
        real = Publisher._stale

        def held(self, act_id, why):
            reached.append(act_id)
            both_read.wait()
            real(self, act_id, why)

        monkeypatch.setattr(Publisher, "_stale", held)
        store = app.state.store
        with ThreadPoolExecutor(max_workers=2) as pool:
            checks = list(pool.map(lambda _: Publisher(store, four.cfg).stale_check(), range(2)))

        assert reached == [waiting["id"], waiting["id"]], "both checks reached the stale write"
        assert sum(len(marked) for marked in checks) == 1, "one check marked it; the other found it already stale"
        answer = http.get("/api/acts")
        assert answer.status_code == 200
        (shown,) = [a for a in answer.json()["acts"] if a["id"] == waiting["id"]]
        assert shown["status"] == "stale" and not shown["approved_by"], "no read still offers the old yes"
        stale_marks = [
            cs
            for cs in app.state.store.read().list("changeset")
            if any(o["op"].get("op") == "act.stale" and o["status"] == "applied" for o in cs.data["ops"])
        ]
        assert len(stale_marks) == 1, "one stale transition in the ledger"
