"""A review happens on Today (design 7.7, 6.32; change log 234): one batch for what one read took in, holding only what
needs a look, confirmed in one step with a signal for each request, folded when left unopened, and no action on Today
ever adds a line to Today. Names and ids come from the fixtures; the AI is the stub."""

from __future__ import annotations

from datetime import timedelta

import pytest

from engine import review_batches, source_intake
from tests.test_source_intake import NOW, every_line, item, lines_of, mail, make, read, requests_of
from tests.test_source_intake import with_changeset as _with_changeset


@pytest.fixture
def env(tmp_path):
    ws, cfg, store = make(tmp_path, [mail("new", 2), mail("mid", 3), mail("old", 4), item("page")])
    yield ws, cfg, store
    store.close()


def batch(env):
    """The source's intake, read: one request for each item."""
    read(env)
    return requests_of(env[2], intake="m")


def with_changeset(store, request_id, ops):
    """The changeset the assistant would have made, its ops grouped as the applier groups them."""
    cs_id = _with_changeset(store, request_id, ops)
    found = store.read().get("changeset", cs_id)
    with store.transaction() as tx:
        tx.update(
            "changeset",
            cs_id,
            {"ops": [{**o, "group": f"g{o['index']}"} for o in found.data["ops"]]},
            review_batches._PM,
            read_version=found.version,
        )
    return cs_id


def finish(store, requests):
    """The requests that have nothing to show: done, so the batch is ready."""
    for r in requests:
        with store.transaction() as tx:
            cur = tx.get("request", r.id)
            tx.update("request", r.id, {"state": "done"}, review_batches._PM, read_version=cur.version)


def test_facts_sources_and_notes_are_filed_quietly_so_a_batch_of_them_has_no_line(env):
    ws, cfg, store = env
    requests = batch(env)
    for r in requests:
        with_changeset(store, r.id, [("fact", "applied"), ("note", "applied"), ("event.add", "applied")])
    assert lines_of(env, "review", "intake_review", "batches") == []
    # What changed says it was filed, not that it waits for a look.
    for r in requests:
        cs = store.read().get("changeset", store.read().get("request", r.id).data["changeset"])
        assert review_batches.review_of(cs.data) == "filed"


def test_an_item_carries_the_exact_words_it_rests_on_and_the_input_they_are_in(env):
    """A review item can open its evidence in place: the quote the op cites, and the input it was read from; an op that
    cites nothing carries neither."""
    ws, cfg, store = env
    first, *rest = batch(env)
    cs_id = with_changeset(store, first.id, [("action.add", "applied"), ("action.add", "applied")])
    found = store.read().get("changeset", cs_id)
    ops = [dict(o) for o in found.data["ops"]]
    ops[0]["op"] = {**ops[0]["op"], "evidence": {"quote": "send the spine options by Friday"}}
    with store.transaction() as tx:
        tx.update("changeset", cs_id, {"ops": ops}, review_batches._PM, read_version=found.version)
    finish(store, rest)
    (line,) = lines_of(env, "intake_review")
    cited, plain = line.items
    source = store.read().get("request", first.id).data["source"]
    assert (cited.quote, cited.evidence_source) == ("send the spine options by Friday", source)
    assert (plain.quote, plain.evidence_source) == (None, None)


def test_only_what_needs_a_look_is_counted_and_listed_in_the_batch(env):
    ws, cfg, store = env
    first, second, third, *rest = batch(env)
    with_changeset(store, first.id, [("action.add", "applied"), ("fact", "applied"), ("note", "applied")])
    with_changeset(store, second.id, [("fact", "applied"), ("text.draft", "applied"), ("question.add", "applied")])
    with_changeset(store, third.id, [("note", "applied")])
    finish(store, rest)
    (line,) = lines_of(env, "intake_review")
    assert line.count == 2, "the request that filed only a note has nothing to look at"
    assert line.outcome == {"actions_added": 1, "drafts": 1, "questions": 1}
    assert [(i.kind, i.what) for i in line.items] == [
        ("batch_item", "action"),
        ("batch_item", "draft"),
        ("batch_item", "question"),
    ]
    assert len(line.changesets) == 2


def test_a_request_handed_in_alone_is_one_batch_of_what_needs_a_look(env):
    ws, cfg, store = env
    with store.transaction() as tx:
        plain = tx.create(
            "request",
            {"task": "notes", "origin": "pm", "state": "queued", "created_at": NOW.isoformat()},
            review_batches._PM,
        ).id
    with_changeset(store, plain, [("fact", "applied"), ("action.add", "applied"), ("action.add", "applied")])
    (line,) = lines_of(env, "review")
    assert (line.count, [i.what for i in line.items]) == (2, ["action", "action"])
    assert len(line.changesets) == 1


def test_all_looks_good_confirms_the_batch_with_one_confirmed_signal_for_each_request_and_the_line_leaves(env):
    ws, cfg, store = env
    first, second, third, *rest = batch(env)
    with_changeset(store, first.id, [("action.add", "applied")])
    with_changeset(store, second.id, [("question.add", "applied")])
    with_changeset(store, third.id, [("fact", "applied")])
    finish(store, rest)
    (line,) = lines_of(env, "intake_review")
    before = len(every_line(ws, store, cfg))
    done = review_batches.confirm(store, line.changesets, NOW)
    assert len(done.changesets) == 2 and len(done.signals) == 2
    signals = [s.data for s in store.read().list("signal") if s.data["kind"] == "confirmed"]
    assert sorted(s["refs"][0] for s in signals) == sorted([first.id, second.id])
    assert all(s["note"] is None for s in signals)
    assert lines_of(env, "intake_review") == []
    assert len(every_line(ws, store, cfg)) == before - 1
    # Pressing it again does nothing.
    again = review_batches.confirm(store, line.changesets, NOW)
    assert (again.changesets, again.signals) == ([], [])
    # Undo puts the batch back and marks the signals as taken back.
    assert review_batches.unconfirm(store, done.changesets, done.signals) == 2
    assert len(lines_of(env, "intake_review")) == 1
    assert {s.data["note"] for s in store.read().list("signal") if s.data["kind"] == "confirmed"} == {
        review_batches.TAKEN_BACK
    }


def test_opening_a_batch_marks_nothing_seen_and_never_splits_it(env):
    """The batch's requests stay one line until it is confirmed: nothing about reading it changes the records."""
    ws, cfg, store = env
    first, second, *rest = batch(env)
    with_changeset(store, first.id, [("action.add", "applied")])
    with_changeset(store, second.id, [("action.add", "applied")])
    finish(store, rest)
    before = [(x.key, x.count) for x in every_line(ws, store, cfg)]
    assert source_intake.unseen(store.read()).get("m")
    assert [(x.key, x.count) for x in every_line(ws, store, cfg)] == before
    assert len(lines_of(env, "intake_review")) == 1 and lines_of(env, "review") == []


def test_a_batch_that_still_waits_for_a_yes_keeps_its_line_for_that_alone_after_it_is_confirmed(env):
    ws, cfg, store = env
    first, *rest = batch(env)
    with_changeset(store, first.id, [("action.add", "applied"), ("project.add", "held")])
    finish(store, rest)
    (line,) = lines_of(env, "intake_review")
    assert sorted(i.kind for i in line.items) == ["batch_item", "held"]
    review_batches.confirm(store, line.changesets, NOW)
    (still,) = lines_of(env, "intake_review")
    assert [i.kind for i in still.items] == ["held"] and still.changesets == []
    assert still.outcome == {"held": 1}


def test_a_reply_sent_back_stays_in_its_batch_so_a_correction_adds_no_line(env):
    from engine.dispatcher import send_back

    ws, cfg, store = env
    first, second, *rest = batch(env)
    with_changeset(store, first.id, [("action.add", "applied")])
    with_changeset(store, second.id, [("action.add", "applied")])
    finish(store, rest)
    (line,) = lines_of(env, "intake_review")
    before = len(every_line(ws, store, cfg))
    redo = send_back(store, store.read().get("request", first.id).data["changeset"], "Not a to-do", NOW)
    assert store.read().get("request", redo).data["intake"] == "m"
    assert len(every_line(ws, store, cfg)) <= before
    (after,) = lines_of(env, "intake_review", "review")
    assert after.kind == "intake_review" and after.count == 1 and line.count == 2


def _old_batches(env, how_many, days):
    """Plain requests, each with a to-do to look at, handed in `days` days before now."""
    ws, cfg, store = env
    made = []
    for n in range(how_many):
        with store.transaction() as tx:
            made.append(
                tx.create(
                    "request",
                    {
                        "task": "notes",
                        "origin": "pm",
                        "state": "queued",
                        "created_at": (NOW - timedelta(days=days + n)).isoformat(),
                    },
                    review_batches._PM,
                ).id
            )
        with_changeset(store, made[-1], [("action.add", "applied")])
    return made


def test_batches_left_unopened_fold_into_one_line_oldest_first(env):
    ws, cfg, store = env
    cfg.ui.today.fold_batches_after_days = 3
    made = _old_batches(env, 3, 5)
    (line,) = lines_of(env, "batches", "review")
    assert line.kind == "batches" and line.count == 3 and line.group == "review"
    assert [p.request for p in line.parts] == list(reversed(made)), "the oldest first"
    assert len(line.changesets) == 3
    assert line.since == line.parts[0].since


def test_one_old_batch_and_a_new_one_are_not_folded(env):
    ws, cfg, store = env
    cfg.ui.today.fold_batches_after_days = 3
    _old_batches(env, 1, 5)
    _old_batches(env, 1, 0)
    assert sorted(x.kind for x in lines_of(env, "batches", "review")) == ["review", "review"]


def test_the_fold_can_be_turned_off(env):
    ws, cfg, store = env
    cfg.ui.today.fold_batches_after_days = 0
    _old_batches(env, 3, 9)
    assert [x.kind for x in lines_of(env, "batches", "review")] == ["review"] * 3


def test_the_routes_confirm_and_undo_a_batch_and_what_changed_reads_filed_checked_and_unchecked(tmp_path):
    from fastapi.testclient import TestClient

    from api.app import create_app
    from engine.ai.adapters.stub import set_responder
    from engine.workspace import init_workspace
    from tests.conftest import DEMO_B
    from tests.test_today_queue import TOKEN, hand_in

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/", "storage.backups.automatic": False})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui")
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        base, worker = "/api", app.state.worker
        request = hand_in(client, base, worker, "production-checkin")

        def line():
            # What needs no decision is Handled's batch, not a line of Today.
            found = [*client.get(f"{base}/today/queue").json(), *client.get(f"{base}/handled/batches").json()]
            return next((x for x in found if x["key"] == f"review:{request}"), None)

        def review():
            return next(i for i in client.get(f"{base}/changes").json() if i["id"] == request)["review"]

        shown = line()
        assert shown["count"] == 3 and len(shown["items"]) == 3 and shown["changesets"] == [shown["changeset"]]
        assert {i["kind"] for i in shown["items"]} == {"batch_item"}
        assert {i["what"] for i in shown["items"]} == {"action"}
        assert review() == "unchecked"
        done = client.post(f"{base}/changesets/confirm", json={"changesets": shown["changesets"]}).json()
        assert len(done["signals"]) == 1 and line() is None and review() == "checked"
        signal = app.state.store.read().get("signal", done["signals"][0]).data
        assert (signal["kind"], signal["refs"], signal["changeset"]) == ("confirmed", [request], shown["changeset"])
        back = client.post(f"{base}/changesets/unconfirm", json=done).json()
        assert back == {"reopened": 1} and line() is not None and review() == "unchecked"
        assert app.state.store.read().get("signal", done["signals"][0]).data["note"] == review_batches.TAKEN_BACK
        assert client.post(f"{base}/changesets/confirm", json={"changesets": ["CS-999"]}).status_code == 404
    set_responder(None)


def test_not_right_on_one_item_sends_back_that_item_alone_and_it_leaves_the_review_at_once(env):
    from engine.dispatcher import send_back

    ws, cfg, store = env
    with store.transaction() as tx:
        plain = tx.create(
            "request",
            {"task": "notes", "origin": "pm", "state": "queued", "created_at": NOW.isoformat()},
            review_batches._PM,
        ).id
    cs_id = with_changeset(store, plain, [("action.add", "applied"), ("action.add", "applied")])
    (line,) = lines_of(env, "review")
    assert [i.op for i in line.items] == [0, 1]
    redo = send_back(store, cs_id, "Not a to-do", NOW, ops=[0])
    # The rejected item is undone and gone from the review; its sibling still waits for a look, in the same change.
    outcomes = {o["index"]: o["status"] for o in store.read().get("changeset", cs_id).data["ops"]}
    assert outcomes == {0: "undone", 1: "applied"}
    (after,) = lines_of(env, "review")
    assert [i.op for i in after.items] == [1] and after.count == 1
    # The redo is told which item the note is about.
    note = store.read().get("request", redo).data["note"]
    assert "action.add 0" in note and "Not a to-do" in note


def test_a_to_do_sent_back_leaves_the_to_do_list_at_once(env):
    from engine.applier import apply_as_person
    from engine.dispatcher import send_back
    from engine.names import People

    ws, cfg, store = env
    me = People(store, cfg).pm
    op = {
        "op": "action.add",
        "text": "Send the spine options",
        "owners": [me],
        "evidence": {"quote": "send the spine options"},
    }
    cs_id = apply_as_person(store, cfg, [op], "Added a to-do", note="send the spine options")
    (todo,) = [r.id for r in store.read().list("action") if r.data["text"] == "Send the spine options"]
    send_back(store, cs_id, "Not a to-do", NOW, ops=[0])
    # The to-do the assistant made is gone from the records the To-dos screen lists.
    assert all(
        r.data["text"] != "Send the spine options" or r.data["status"] != "open" for r in store.read().list("action")
    )
    assert store.read().get("changeset", cs_id).data["ops"][0]["status"] == "undone", todo


def test_a_to_do_in_a_review_carries_its_owner_and_project_beside_its_source(env):
    from engine.names import People

    ws, cfg, store = env
    view = store.read()
    me = People(store, cfg).pm
    project = view.list("project")[0].id
    first, *rest = batch(env)
    with store.transaction() as tx:
        todo = tx.create(
            "action",
            {"text": "Send the spine options", "owners": [{"person": me}], "project": project},
            review_batches._PM,
        ).id
    cs_id = with_changeset(store, first.id, [("action.add", "applied")])
    found = store.read().get("changeset", cs_id)
    ops = [{**found.data["ops"][0], "records": [{"kind": "action", "id": todo}]}]
    with store.transaction() as tx:
        tx.update("changeset", cs_id, {"ops": ops}, review_batches._PM, read_version=found.version)
    finish(store, rest)
    (line,) = lines_of(env, "intake_review")
    (row,) = line.items
    assert (row.person, row.project) == (me, project)
    assert row.title is not None, "the source the to-do came from"


def test_a_draft_in_a_review_carries_the_drafted_text(env):
    ws, cfg, store = env
    first, *rest = batch(env)
    cs_id = with_changeset(store, first.id, [("text.draft", "applied")])
    found = store.read().get("changeset", cs_id)
    ops = [{**found.data["ops"][0], "op": {"op": "text.draft", "text": "Week one: the spine."}}]
    with store.transaction() as tx:
        tx.update("changeset", cs_id, {"ops": ops}, review_batches._PM, read_version=found.version)
    finish(store, rest)
    (line,) = lines_of(env, "intake_review")
    assert [i.draft for i in line.items] == ["Week one: the spine."]


# ---- B3.1: a correction settles to one line with the same items in order ------------------------------------------


def _label(store, cs_id, index, label):
    found = store.read().get("changeset", cs_id)
    ops = [{**o, "label": label} if o["index"] == index else o for o in found.data["ops"]]
    with store.transaction() as tx:
        tx.update("changeset", cs_id, {"ops": ops}, review_batches._PM, read_version=found.version)


def _plain_request(store):
    with store.transaction() as tx:
        return tx.create(
            "request",
            {"task": "notes", "origin": "pm", "state": "queued", "created_at": NOW.isoformat()},
            review_batches._PM,
        ).id


def test_a_correction_in_a_plain_review_settles_to_one_line_with_the_replacement_in_place(env):
    """The plain `review` carry path: the items kept from the attempt that was sent back stand around the replacement,
    each once, in their first order, and the line says which earlier line it replaces so an open panel can follow."""
    from engine.dispatcher import retire_earlier_attempts, send_back

    ws, cfg, store = env
    plain = _plain_request(store)
    cs_id = with_changeset(store, plain, [("action.add", "applied")] * 3)
    for n in range(3):
        _label(store, cs_id, n, f"First try {n}")
    (before,) = lines_of(env, "review")
    assert [i.text for i in before.items] == ["First try 0", "First try 1", "First try 2"]
    redo = send_back(store, cs_id, "Not the second", NOW, ops=[1])
    redo_cs = with_changeset(store, redo, [("action.add", "applied")])
    _label(store, redo_cs, 0, "Its replacement")
    retire_earlier_attempts(store, redo)
    (after,) = lines_of(env, "review")
    assert after.key == f"review:{redo}" and after.replaces == [before.key]
    assert [i.text for i in after.items] == ["First try 0", "Its replacement", "First try 2"]
    assert len({i.key for i in after.items}) == 3 and after.count == 3
    assert sorted(after.changesets) == sorted([redo_cs, cs_id])
    # Asking again gives the same line, not a second one.
    assert [i.text for i in lines_of(env, "review")[0].items] == [i.text for i in after.items]


def test_a_correction_in_an_intake_batch_lists_the_replacement_in_place_and_once(env):
    from engine.dispatcher import send_back

    ws, cfg, store = env
    first, second, *rest = batch(env)
    cs_id = with_changeset(store, first.id, [("action.add", "applied")] * 3)
    for n in range(3):
        _label(store, cs_id, n, f"First try {n}")
    with_changeset(store, second.id, [("action.add", "applied")])
    _label(store, store.read().get("request", second.id).data["changeset"], 0, "Another mail's to-do")
    finish(store, rest)
    redo = send_back(store, cs_id, "Not the second", NOW, ops=[1])
    redo_cs = with_changeset(store, redo, [("action.add", "applied"), ("action.add", "applied")])
    _label(store, redo_cs, 0, "Its replacement")
    _label(store, redo_cs, 1, "First try 2")  # the redo also made one of the kept items again
    with store.transaction() as tx:
        cur = tx.get("request", first.id)
        tx.update(
            "request", first.id, {"state": "done", "superseded_by": redo}, review_batches._PM, read_version=cur.version
        )
    (line,) = lines_of(env, "intake_review")
    texts = [i.text for i in line.items]
    assert texts == ["First try 0", "Its replacement", "First try 2", "Another mail's to-do"], texts
    assert len({i.key for i in line.items}) == len(texts)


# ---- B3.6: a refused item is never one to look over ----------------------------------------------------------------


def test_a_batch_of_only_refused_items_counts_none_to_look_over_and_has_nothing_to_keep(env):
    ws, cfg, store = env
    plain = _plain_request(store)
    with_changeset(store, plain, [("action.add", "refused"), ("action.add", "refused")])
    (line,) = lines_of(env, "review")
    assert line.outcome == {"refused": 2} and line.changesets == []
    assert [i.what for i in line.items] == ["refused", "refused"]


def test_a_mixed_batch_counts_only_what_was_done_to_look_over_and_keeps_only_that(env):
    ws, cfg, store = env
    plain = _plain_request(store)
    cs_id = with_changeset(
        store, plain, [("action.add", "applied"), ("action.add", "refused"), ("action.add", "applied")]
    )
    (line,) = lines_of(env, "review")
    assert line.outcome == {"actions_added": 2, "refused": 1} and line.count == 2
    assert line.changesets == [cs_id]
    assert sorted(i.what for i in line.items) == ["action", "action", "refused"]


def test_dismissing_a_batch_of_only_refused_items_takes_it_off_today_with_a_dismissed_signal_and_undo_restores_it(env):
    from engine import quality

    ws, cfg, store = env
    plain = _plain_request(store)
    cs_id = with_changeset(store, plain, [("action.add", "refused"), ("action.add", "refused")])
    assert len(lines_of(env, "review")) == 1
    done = review_batches.dismiss(store, [cs_id], NOW)
    assert done.changesets == [cs_id] and lines_of(env, "review") == []
    (signal,) = [s.data for s in store.read().list("signal")]
    assert (signal["kind"], signal["changeset"]) == ("dismissed", cs_id)
    # It is neither a confirmation nor a correction, so nothing that counts either reads it.
    assert signal["kind"] != "confirmed" and "dismissed" not in quality.CORRECTIONS
    assert review_batches.dismiss(store, [cs_id], NOW).changesets == [], "pressing it twice does nothing"
    assert review_batches.unconfirm(store, done.changesets, done.signals) == 1
    assert len(lines_of(env, "review")) == 1
    assert store.read().get("signal", done.signals[0]).data["note"] == review_batches.TAKEN_BACK


def test_dismissing_a_batch_that_did_something_is_refused(env):
    ws, cfg, store = env
    plain = _plain_request(store)
    cs_id = with_changeset(store, plain, [("action.add", "applied"), ("action.add", "refused")])
    with pytest.raises(ValueError, match="can't be dismissed"):
        review_batches.dismiss(store, [cs_id], NOW)
    assert len(lines_of(env, "review")) == 1 and store.read().list("signal") == []
