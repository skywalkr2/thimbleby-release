"""Handled's work taken care of (design 7.20, 7.7; B5a): results listed under their day with time, source and side; a
result's detail and View source, which write nothing; Ask to reconsider, one rerun with a receipt and one Undo; the
count under the side choice; the batches that need no decision leave Today for Handled, a decision stays; Dismiss on
a routine batch; and the three reading events that move independently. Everything here is made up."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import yaml

from engine import review_batches, sides
from engine.handled_work import NOT_READ, READ_UNCHECKED, reading_state
from engine.storage import WriteContext
from engine.today_queue import queue, routine_queue
from tests.test_handled import code_mail, get, start

_CTX = WriteContext(actor="engine", trust="trusted", op="test.handled_work")
NOW = datetime.now(UTC).replace(microsecond=0)
QUOTE = "settle the back-cover copy by Wednesday"
SOURCE_TEXT = f"Hello, we will {QUOTE} and send it on."


@pytest.fixture
def app(tmp_path):
    ws, cfg, store, client, base = start(tmp_path, [code_mail(1)])
    yield ws, cfg, store, client, base
    store.close()


def make_source(ws, store, *, key="k1", watched_source="m", text=SOURCE_TEXT, title="Back cover") -> str:
    digest = (key * 64)[:64]
    (ws.sources_dir / f"{digest}.txt").write_text(text, encoding="utf-8")
    with store.transaction() as tx:
        return tx.create(
            "source",
            {
                "received_at": NOW.isoformat(),
                "kind": "email",
                "title": title,
                "content_hash": digest,
                "trust": "untrusted",
                "watched": {"source": watched_source, "key": key, "change": "new"},
            },
            _CTX,
        ).id


def make_result(
    store,
    source: str,
    *,
    state="done",
    ops=None,
    reviewed=False,
    at=None,
    intake=None,
    summary="Added the back-cover task.",
    **fields,
) -> tuple[str, str]:
    """A finished request of an outside input with its change: returns (request, changeset)."""
    ops = ops if ops is not None else [("action.add", "applied", QUOTE)]
    with store.transaction() as tx:
        req = tx.create(
            "request",
            {
                "task": "extract",
                "origin": "input",
                "state": state,
                "source": source,
                "created_at": (at or NOW).isoformat(),
                **({"intake": intake} if intake else {}),
                **fields,
            },
            _CTX,
        )
        cs = tx.create(
            "changeset",
            {
                "request": req.id,
                "summary": summary,
                "topic": "Back cover copy",
                "ops": [
                    {
                        "index": i,
                        "op": {"op": name, "text": f"Task {i}", **({"evidence": {"quote": quote}} if quote else {})},
                        "status": status,
                        "label": f"Task {i}",
                        "group": f"g{i}",
                        "records": [],
                    }
                    for i, (name, status, quote) in enumerate(ops)
                ],
                "status": "applied",
                "trust": "untrusted",
                "reviewed": reviewed,
                "created_at": NOW.isoformat(),
            },
            _CTX,
        )
        cur = tx.get("request", req.id)
        tx.update("request", req.id, {"changeset": cs.id}, _CTX, read_version=cur.version)
    return req.id, cs.id


def work(client, base, **params):
    shown = client.get(f"{base}/handled/work", params=params)
    assert shown.status_code == 200, shown.text
    return shown.json()


def ids_of(view):
    return [r["id"] for d in view["days"] for r in d["items"]]


def state_of(store):
    """Everything a read must leave alone: each record's version, the ledger and the signals."""
    view = store.read()
    kinds = ("request", "changeset", "source", "signal", "snapshot", "action", "question")
    return (
        {(k, r.id): r.version for k in kinds for r in view.list(k)},
        len(view.ledger()),
    )


# ---- B5a.1: the list ----


def test_results_are_listed_under_their_day_with_time_source_and_side_and_each_has_a_title_and_sentence(app):
    ws, cfg, store, client, base = app
    sides.set_business(ws, store, cfg, "Second Side Example", kind="business")
    today = make_result(store, make_source(ws, store, key="a"), at=NOW)[0]
    older = make_result(store, make_source(ws, store, key="b"), at=NOW - timedelta(days=2))[0]
    view = work(client, base)
    assert [d["day"] for d in view["days"]] == sorted((d["day"] for d in view["days"]), reverse=True)
    assert len(view["days"]) == 2 and ids_of(view) == [today, older]
    row = view["days"][0]["items"][0]
    assert row["title"] == "Back cover" and row["sentence"] == "Added the back-cover task."
    assert row["source"] == "Inbox" and datetime.fromisoformat(row["at"]) == NOW and row["made"] == 1
    assert row["side"] == sides.UNASSIGNED, "the side the source serves is on each row"
    assert view["counts"]["work"] == 2 and view["kept_days"] == cfg.watch.handled_keep_days


def test_what_is_not_a_result_is_not_listed_work(app):
    ws, cfg, store, client, base = app
    keep = make_result(store, make_source(ws, store, key="a"))[0]
    waiting = make_result(store, make_source(ws, store, key="b"), state="review")[0]
    queued = make_result(store, make_source(ws, store, key="c"), state="queued")[0]
    nothing = make_result(store, make_source(ws, store, key="d"), ops=[])[0]
    refused = make_result(store, make_source(ws, store, key="e"), ops=[("action.add", "refused", None)])[0]
    own = make_result(store, make_source(ws, store, key="f"), origin="pm")[0]
    gone = make_result(
        store, make_source(ws, store, key="g"), at=NOW - timedelta(days=cfg.watch.handled_keep_days + 3)
    )[0]
    listed = ids_of(work(client, base))
    assert listed == [keep]
    for left_out in (waiting, queued, nothing, refused, own, gone):
        assert left_out not in listed


def test_the_search_narrows_results_by_their_words_and_the_side_choice_narrows_them_and_the_count(app):
    ws, cfg, store, client, base = app
    a = make_result(store, make_source(ws, store, key="a", title="Printer quote"), summary="Added the printer task.")[0]
    make_result(store, make_source(ws, store, key="b", title="Lunch"), summary="Moved lunch.")
    assert ids_of(work(client, base, q="printer")) == [a]
    assert ids_of(work(client, base, q="zzz-none")) == []
    side = sides.set_business(ws, store, cfg, "Second Side Example", kind="business").project
    personal = sides.personal_project(store.read(), cfg)
    assert len(ids_of(work(client, base, side=sides.UNASSIGNED))) == 2
    for chosen in (side, personal):
        view = work(client, base, side=chosen)
        assert ids_of(view) == [] and view["counts"]["work"] == 0
        assert client.get(f"{base}/handled/counts", params={"side": chosen}).json()["work"] == 0
    path = ws.config_dir / "watch.yaml"
    config = yaml.safe_load(path.read_text())
    config["sources"][0]["sides"] = [side]
    path.write_text(yaml.safe_dump(config))
    mine = work(client, base, side=side)
    assert len(ids_of(mine)) == 2 and mine["counts"]["work"] == 2
    assert client.get(f"{base}/handled/counts", params={"side": side}).json()["work"] == 2
    assert {r["side"] for d in mine["days"] for r in d["items"]} == {side}
    assert ids_of(work(client, base, side=sides.UNASSIGNED)) == []


def test_the_handled_count_takes_the_side_as_the_list_does_for_every_list(app):
    ws, cfg, store, client, base = app
    side = sides.set_business(ws, store, cfg, "Second Side Example", kind="business").project
    for chosen in (side, sides.UNASSIGNED):
        counted = client.get(f"{base}/handled/counts", params={"side": chosen}).json()
        listed = get(client, base, tab="set_aside", side=chosen)["counts"]
        assert {k: counted[k] for k in ("set_aside", "read", "work")} == listed


# ---- B5a.2, B5a.3: a result's detail and View source ----


def test_a_result_opens_to_its_sentence_its_items_and_the_exact_source_at_the_quote(app):
    ws, cfg, store, client, base = app
    source = make_source(ws, store)
    request, changeset = make_result(store, source)
    got = client.get(f"{base}/handled/work/{request}").json()
    assert got["sentence"] == "Added the back-cover task." and got["changeset"] == changeset
    assert [i["title"] for i in got["items"]] == ["Task 0"]
    # The input opened is the one the result cites, and the quote is in it word for word.
    assert got["source"] == source and got["quote"] == QUOTE
    opened = client.get(f"{base}/sources/{got['source']}").json()
    assert opened["id"] == source and got["quote"] in opened["text"]


def test_viewing_a_result_and_its_source_writes_no_record_signal_or_ledger_row(app):
    ws, cfg, store, client, base = app
    source = make_source(ws, store)
    request, _ = make_result(store, source)
    before = state_of(store)
    client.get(f"{base}/handled/work")
    client.get(f"{base}/handled/work/{request}")
    client.get(f"{base}/sources/{source}")
    client.get(f"{base}/handled/batches")
    assert state_of(store) == before


def test_a_request_that_is_not_a_result_has_no_detail_and_cannot_be_reconsidered(app):
    ws, cfg, store, client, base = app
    request, _ = make_result(store, make_source(ws, store), state="queued")
    assert client.get(f"{base}/handled/work/{request}").status_code == 404
    assert client.post(f"{base}/handled/work/{request}/reconsider").status_code == 404


# ---- B5a.4: Ask Reginald to reconsider ----


def reruns(store, request):
    return [r for r in store.read().list("request") if r.data.get("previous") == request]


def test_reconsider_starts_one_named_rerun_and_a_second_click_or_tab_queues_nothing_more(app):
    ws, cfg, store, client, base = app
    request, changeset = make_result(store, make_source(ws, store))
    first = client.post(f"{base}/handled/work/{request}/reconsider")
    assert first.status_code == 200
    receipt = first.json()
    assert receipt["title"] == "Back cover" and receipt["already"] is False
    (rerun,) = reruns(store, request)
    assert rerun.id == receipt["request"] and rerun.data["state"] == "queued" and rerun.data["task"] == "extract"
    assert rerun.data["source"] == store.read().get("request", request).data["source"]
    # The person asked: a signal names the work they asked about.
    asked = [s.data for s in store.read().list("signal") if s.data["kind"] == "pulled_back"]
    assert [s["changeset"] for s in asked] == [changeset] and asked[0]["refs"] == [request]
    # A second click, or a second tab, queues nothing more and gets the same rerun back.
    again = client.post(f"{base}/handled/work/{request}/reconsider").json()
    assert again["already"] is True and again["request"] == rerun.id
    assert len(reruns(store, request)) == 1
    assert len([s for s in store.read().list("signal") if s.data["kind"] == "pulled_back"]) == 1
    assert client.get(f"{base}/handled/work/{request}").json()["reconsidering"] == rerun.id


def test_undo_takes_the_rerun_back_only_while_it_has_not_started_and_the_work_can_then_be_asked_again(app):
    ws, cfg, store, client, base = app
    request, _ = make_result(store, make_source(ws, store))
    rerun = client.post(f"{base}/handled/work/{request}/reconsider").json()["request"]
    assert client.post(f"{base}/handled/work/{rerun}/reconsider/undo").status_code == 200
    taken = store.read().get("request", rerun).data
    assert taken["dismissed"] and taken["state"] == "done"
    assert client.get(f"{base}/handled/work/{request}").json()["reconsidering"] is None
    second = client.post(f"{base}/handled/work/{request}/reconsider").json()
    assert second["already"] is False and second["request"] != rerun
    with store.transaction() as tx:
        cur = tx.get("request", second["request"])
        tx.update("request", cur.id, {"state": "running"}, _CTX, read_version=cur.version)
    started = client.post(f"{base}/handled/work/{second['request']}/reconsider/undo")
    assert started.status_code == 409, "once the assistant has started, it can't be taken back"


def test_undoing_the_asking_leaves_no_live_pulled_back_lesson_and_is_itself_recorded(app):
    from engine import learn

    ws, cfg, store, client, base = app
    request, _ = make_result(store, make_source(ws, store))
    rerun = client.post(f"{base}/handled/work/{request}/reconsider").json()["request"]
    (asked,) = [s for s in store.read().list("signal") if s.data["kind"] == "pulled_back"]
    queued = learn.learn_request(store.read(), asked.id)
    assert queued is not None and not queued.data.get("dismissed") and queued.data["state"] != "done"
    assert client.post(f"{base}/handled/work/{rerun}/reconsider/undo").status_code == 200
    # Learning that had not run is cancelled, so the asking teaches nothing.
    after = learn.learn_request(store.read(), asked.id)
    assert after.data["state"] == "done" and after.data["waiting"] == learn.NETTED_WAITING
    # The Undo is on record: the rerun is set aside by the person, and the ledger names it.
    taken = store.read().get("request", rerun)
    assert taken.data["dismissed"] and any(
        e.get("op") == "handled.reconsider.undo" for e in map(dict, store.read().ledger())
    )


def test_a_failed_signal_write_leaves_no_rerun_behind_and_a_later_ask_still_works(app, monkeypatch):
    from engine import handled_work, learn

    ws, cfg, store, client, base = app
    request, _ = make_result(store, make_source(ws, store))

    def refuse(*args, **kwargs):
        raise RuntimeError("the signal could not be written")

    with monkeypatch.context() as m:
        m.setattr(learn, "record", refuse)
        with pytest.raises(RuntimeError):
            handled_work.reconsider(store, cfg, request, NOW)
    assert reruns(store, request) == []
    assert [s for s in store.read().list("signal") if s.data["kind"] == "pulled_back"] == []
    made, already = handled_work.reconsider(store, cfg, request, NOW)
    assert already is False and [r.id for r in reruns(store, request)] == [made]


def test_a_taken_back_asking_no_longer_counts_as_a_correction_anywhere_it_is_counted(app):
    from engine import quality

    ws, cfg, store, client, base = app
    request, _ = make_result(store, make_source(ws, store))
    rerun = client.post(f"{base}/handled/work/{request}/reconsider").json()["request"]
    (asked,) = [s for s in store.read().list("signal") if s.data["kind"] == "pulled_back"]
    assert quality.counts(asked)
    client.post(f"{base}/handled/work/{rerun}/reconsider/undo")
    (after,) = [s for s in store.read().list("signal") if s.data["kind"] == "pulled_back"]
    assert after.id == asked.id and after.data["note"] == "taken back" and not quality.counts(after)


# ---- B5a.5: routine acknowledgements leave Today for Handled ----


def review_request(store, ops, *, source=None, **fields):
    """A request waiting for the person's look, as the assistant leaves it, with the ops' outcomes."""
    request, changeset = make_result(store, source, state="review", ops=ops, **fields)
    return request, changeset


def lines(app, kind=None):
    ws, cfg, store, client, base = app
    today = [line for line in queue(ws, store, cfg, NOW) if kind is None or line.kind == kind]
    routine = [line for line in routine_queue(ws, store, cfg, NOW) if kind is None or line.kind == kind]
    return today, routine


def with_op_names(store, changeset, names):
    """Give the ops of a changeset the op names the review counts (the fixture ops are generic)."""
    with store.transaction() as tx:
        cur = tx.get("changeset", changeset)
        ops = [{**o, "op": {**o["op"], "op": names[o["index"]]}} for o in cur.data["ops"]]
        tx.update("changeset", changeset, {"ops": ops}, _CTX, read_version=cur.version)


def test_a_batch_that_needs_no_decision_is_not_on_today_and_is_listed_by_handled(app):
    ws, cfg, store, client, base = app
    request, changeset = review_request(store, [("action.add", "applied", QUOTE)], source=make_source(ws, store))
    today, routine = lines(app, "review")
    assert [line.request for line in today] == [] and [line.request for line in routine] == [request]
    listed = client.get(f"{base}/handled/batches").json()
    assert [line["request"] for line in listed] == [request] and listed[0]["kind"] == "review"
    assert all(line["request"] != request for line in client.get(f"{base}/today/queue").json())


def test_a_batch_with_something_held_or_refused_stays_on_today_with_its_own_action(app):
    ws, cfg, store, client, base = app
    held, _ = review_request(
        store, [("action.add", "applied", QUOTE), ("action.add", "held", None)], source=make_source(ws, store, key="h")
    )
    refused, _ = review_request(
        store,
        [("action.add", "applied", QUOTE), ("action.add", "refused", None)],
        source=make_source(ws, store, key="r"),
    )
    today, routine = lines(app, "review")
    assert {line.request for line in today} == {held, refused} and routine == []
    assert client.get(f"{base}/handled/batches").json() == []


def test_folded_batches_are_reached_from_handled_and_not_a_pointer_row_on_today(app):
    ws, cfg, store, client, base = app
    old = (NOW - timedelta(days=cfg.ui.today.fold_batches_after_days + 1)).isoformat()
    for key in ("x", "y", "z"):
        review_request(
            store,
            [("action.add", "applied", QUOTE)],
            source=make_source(ws, store, key=key),
            at=datetime.fromisoformat(old),
        )
    today, routine = lines(app)
    assert not [line for line in today if line.kind in ("review", "batches", "intake_review")]
    folded = [line for line in routine if line.kind == "batches"]
    assert len(folded) == 1 and folded[0].count == 3 and len(folded[0].changesets) == 3
    shown = client.get(f"{base}/handled/batches").json()
    assert [line["kind"] for line in shown] == ["batches"] and len(shown[0]["parts"]) == 3


def test_dismiss_on_a_routine_batch_records_dismissed_with_undo_and_refuses_one_that_holds_a_yes(app):
    ws, cfg, store, client, base = app
    request, changeset = review_request(store, [("action.add", "applied", QUOTE)], source=make_source(ws, store))
    held_request, held_cs = review_request(
        store, [("action.add", "held", None)], source=make_source(ws, store, key="h")
    )
    refused = client.post(f"{base}/changesets/dismiss", json={"changesets": [held_cs], "routine": True})
    assert refused.status_code >= 400 and not store.read().get("changeset", held_cs).data["reviewed"]
    plain = client.post(f"{base}/changesets/dismiss", json={"changesets": [changeset]})
    assert plain.status_code >= 400, "outside Handled a batch with something applied is not dismissed"
    done = client.post(f"{base}/changesets/dismiss", json={"changesets": [changeset], "routine": True})
    assert done.status_code == 200
    body = done.json()
    assert store.read().get("changeset", changeset).data["reviewed"]
    signal = store.read().get("signal", body["signals"][0]).data
    assert signal["kind"] == "dismissed" and signal["refs"] == [request]
    assert [line["request"] for line in client.get(f"{base}/handled/batches").json()] == []
    undone = client.post(
        f"{base}/changesets/unconfirm", json={"changesets": body["changesets"], "signals": body["signals"]}
    )
    assert undone.status_code == 200 and not store.read().get("changeset", changeset).data["reviewed"]
    assert [line["request"] for line in client.get(f"{base}/handled/batches").json()] == [request]


def test_routine_is_only_an_acknowledgement_never_a_decision():
    class Line:
        kind = "review"
        deciding: list[str] = []
        outcome = {"actions_added": 2, "drafts": 1}

    assert review_batches.routine(Line)
    for words in ({"held": 1, "actions_added": 1}, {"refused": 1}, {}):
        Line.outcome = words
        assert not review_batches.routine(Line)
    Line.outcome = {"questions": 1}
    Line.deciding = ["question:Q-1"]
    assert not review_batches.routine(Line), "a question put to the person on a line of its own is a decision"
    Line.deciding = []
    Line.kind = "refused"
    assert not review_batches.routine(Line)


# ---- B5a.6: the reading states ----


def test_what_the_app_sets_aside_or_closes_itself_stays_unchecked_until_the_person_checks_it():
    base = {"state": "done", "intake": "m", "changeset": "CS-1"}
    cs = {"status": "applied", "reviewed": False, "ops": []}
    for by_the_app in (
        {"set_aside": {"reason": "A newsletter."}},
        {"auto_closed": {"reason": "Nothing to do."}},
        {"set_aside": {"reason": "x"}, "auto_closed": {"reason": "y"}},
    ):
        assert reading_state({**base, **by_the_app}, cs)["checked"] is False
    # Only the person's own act makes it checked: Looks good (the change reviewed) or Dismiss.
    assert reading_state({**base, "set_aside": {"reason": "x"}}, {**cs, "reviewed": True})["checked"] is True
    assert reading_state({**base, "auto_closed": {"reason": "y"}, "dismissed": True}, cs)["checked"] is True


def test_dismissed_is_written_only_by_the_persons_own_routes(app):
    """`checked` reads `dismissed`, so nothing automatic may write it: the engine's own work on a request leaves it
    unset, and the person's Dismiss route sets it."""
    ws, cfg, store, client, base = app
    request, _ = make_result(store, make_source(ws, store), state="needs_you")
    assert not store.read().get("request", request).data.get("dismissed")
    version = store.read().get("request", request).version
    assert client.post(f"{base}/requests/{request}/dismiss", json={"read_version": version}).status_code == 200
    assert store.read().get("request", request).data["dismissed"] is True


def test_reading_applying_and_checking_are_three_separate_events():
    """Each event moves only its own answer: reading is the intake request finishing, applying is an item taking effect,
    the check is the person's own act (Looks good, or Dismiss)."""
    op = {"op": {"op": "action.add"}, "status": "applied"}
    unread = {"state": "queued", "intake": "m", "created_at": NOW.isoformat()}
    nothing = reading_state(unread, None)
    assert nothing == {"read": False, "applied": False, "checked": False, "word": NOT_READ}
    # The assistant reads it: only the reading moves (nothing applied, nothing checked by the person).
    read = reading_state({"state": "review", "intake": "m", "changeset": "CS-1"}, {"status": "held", "ops": []})
    assert read == {"read": True, "applied": False, "checked": False, "word": READ_UNCHECKED}
    # A change is applied: the reading state and the person's check both stay as they were.
    applied = reading_state(
        {"state": "review", "intake": "m", "changeset": "CS-1"}, {"status": "applied", "reviewed": False, "ops": [op]}
    )
    assert applied == {**read, "applied": True}
    # The person checks it: the reading state stays read, and what was applied stays applied.
    checked = reading_state(
        {"state": "done", "intake": "m", "changeset": "CS-1"}, {"status": "applied", "reviewed": True, "ops": [op]}
    )
    assert checked == {"read": True, "applied": True, "checked": True, "word": None}
    # The person's check without anything applied is still only the check.
    only_checked = reading_state({"state": "done", "intake": "m", "changeset": "CS-1"}, {"reviewed": True, "ops": []})
    assert (only_checked["read"], only_checked["applied"], only_checked["checked"]) == (True, False, True)
    # Dismissing an item that was never read does not make it read.
    dismissed = reading_state({**unread, "state": "done", "dismissed": True, "dismissed_from": "queued"}, None)
    assert (dismissed["read"], dismissed["checked"], dismissed["word"]) == (False, True, None)
    # Applied by an item that is not from an intake carries no word: the state is the intake item's only.
    assert reading_state({"state": "review", "changeset": "CS-1"}, {"ops": [op]})["word"] is None


def test_an_intake_item_not_read_yet_is_listed_with_its_state_and_leaves_once_read(app):
    ws, cfg, store, client, base = app
    source = make_source(ws, store, key="n")
    with store.transaction() as tx:
        waiting = tx.create(
            "request",
            {
                "task": "extract",
                "origin": "input",
                "state": "queued",
                "source": source,
                "intake": "m",
                "created_at": NOW.isoformat(),
            },
            _CTX,
        ).id
    view = work(client, base)
    assert [(u["id"], u["reading"], u["source"]) for u in view["unread"]] == [(waiting, "not_read", "Inbox")]
    assert ids_of(view) == [], "an item not read is not a result"
    with store.transaction() as tx:
        cur = tx.get("request", waiting)
        tx.update("request", waiting, {"state": "done"}, _CTX, read_version=cur.version)
    assert work(client, base)["unread"] == []


def test_a_read_intake_item_awaiting_review_is_read_unchecked_on_its_batch_and_a_plain_batch_has_no_state(app):
    ws, cfg, store, client, base = app
    request, _ = review_request(
        store, [("action.add", "applied", QUOTE)], source=make_source(ws, store, key="i"), intake="m"
    )
    shown = client.get(f"{base}/handled/batches").json()
    assert [line["kind"] for line in shown] == ["intake_review"] and shown[0]["source"] == "m"
    state = reading_state(
        store.read().get("request", request).data,
        store.read().get("changeset", store.read().get("request", request).data["changeset"]).data,
    )
    assert state["word"] == READ_UNCHECKED


def test_a_change_the_app_closes_by_itself_is_never_the_persons_check_and_looks_good_is(app):
    """S-0965: the record says who marked a change reviewed. The two automatic paths (a read with nothing to do, an
    answer that changed nothing else) are the app's; only the person's own Looks good counts as their check, in the
    reading state and in what a row of What changed says."""
    from engine import handled_work
    from engine.dispatcher import close_nothing_to_do, looks_good

    ws, cfg, store, client, base = app
    source = make_source(ws, store)
    asked, changed = make_result(store, source, state="review", ops=[], intake="m")
    close_nothing_to_do(store, changed)
    cs = store.read().get("changeset", changed).data
    assert cs["reviewed"] is True and cs["reviewed_by"] == "app"
    request = store.read().get("request", asked).data
    state = reading_state(request, cs)
    assert state["checked"] is False and state["word"] == READ_UNCHECKED
    assert not review_batches.person_checked(cs)

    # A look-worthy change the app marked reviewed is filed, never "checked"; the person's own mark is.
    look = {"status": "applied", "ops": [{"op": {"op": "question.add"}, "status": "applied"}]}
    assert review_batches.review_of({**look, "reviewed": True, "reviewed_by": "app"}) == "filed"
    assert review_batches.review_of({**look, "reviewed": True, "reviewed_by": "person"}) == "checked"
    assert review_batches.review_of({**look, "reviewed": True}) == "checked", "marked before the record said who"
    assert review_batches.review_of({**look, "reviewed": False}) == "unchecked"

    again, second = make_result(store, source, state="review", ops=[("action.add", "applied", QUOTE)], intake="m")
    looks_good(store, second)
    cs = store.read().get("changeset", second).data
    assert cs["reviewed"] is True and cs["reviewed_by"] == "person"
    assert reading_state(store.read().get("request", again).data, cs)["checked"] is True
    row = next(r for r in handled_work.results(ws, store, cfg, NOW) if r["id"] == again)
    assert row["checked"] is True
