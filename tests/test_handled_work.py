"""What the assistant did (design 7.20, 7.7): results listed under their day with time, source and side; a result opened
into every step with how it stands now, which writes nothing; Ask to reconsider, one rerun with a receipt and one Undo;
the count under the side choice and since the person last looked; and what is a line of Today instead. Everything here
is made up."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import yaml

from engine import review_batches, sides
from engine.storage import WriteContext
from engine.today_queue import queue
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
    source: str | None,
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
    assert row["source"] == "Inbox" and datetime.fromisoformat(row["at"]) == NOW and row["steps"] == 1
    assert row["side"] == sides.UNASSIGNED, "the side the source serves is on each row"
    assert view["counts"]["work"] == 2 and view["kept_days"] == cfg.watch.handled_keep_days


def test_everything_that_came_in_or_was_asked_for_is_a_row_and_what_is_not_a_result_is_none(app):
    ws, cfg, store, client, base = app
    came_in = make_result(store, make_source(ws, store, key="a"))[0]
    new = make_result(store, make_source(ws, store, key="b"), state="review")[0]
    queued = make_result(store, make_source(ws, store, key="c"), state="queued")[0]
    nothing = make_result(store, make_source(ws, store, key="d"), ops=[])[0]
    refused = make_result(store, make_source(ws, store, key="e"), ops=[("action.add", "refused", None)])[0]
    handed_in = make_result(store, make_source(ws, store, key="f"), origin="pm")[0]
    on_a_screen = make_result(store, None, origin="pm")[0]
    waits = make_result(store, make_source(ws, store, key="h"), ops=[("action.add", "held", None)])[0]
    gone = make_result(
        store, make_source(ws, store, key="g"), at=NOW - timedelta(days=cfg.watch.handled_keep_days + 3)
    )[0]
    rows = {r["id"]: r for d in work(client, base)["days"] for r in d["items"]}
    assert set(rows) == {came_in, new, refused, handed_in, waits}
    for left_out in (queued, nothing, on_a_screen, gone):
        assert left_out not in rows
    assert rows[refused]["standing"] == "not_done" and rows[refused]["steps"] == 1
    assert rows[waits]["standing"] == "asks" and rows[came_in]["standing"] == "done"
    assert rows[handed_in]["came"] == "asked" and rows[came_in]["came"] == "in"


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
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    config["sources"][0]["sides"] = [side]
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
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
    client.get(f"{base}/handled/work/new")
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


# ---- B5a.5: what is only done is not a line on Today ----


def review_request(store, ops, *, source=None, **fields):
    """A request waiting for the person's look, as the assistant leaves it, with the ops' outcomes."""
    request, changeset = make_result(store, source, state="review", ops=ops, **fields)
    return request, changeset


def lines(app, kind=None):
    ws, cfg, store, client, base = app
    return [line for line in queue(ws, store, cfg, NOW) if kind is None or line.kind == kind]


def with_op_names(store, changeset, names):
    """Give the ops of a changeset the op names the review counts (the fixture ops are generic)."""
    with store.transaction() as tx:
        cur = tx.get("changeset", changeset)
        ops = [{**o, "op": {**o["op"], "op": names[o["index"]]}} for o in cur.data["ops"]]
        tx.update("changeset", changeset, {"ops": ops}, _CTX, read_version=cur.version)


def test_what_was_only_done_is_never_a_line_on_today_whatever_else_its_change_asks(app):
    ws, cfg, store, client, base = app
    done, _ = review_request(store, [("action.add", "applied", QUOTE)], source=make_source(ws, store))
    assert lines(app, "review") == []
    assert [r["id"] for d in work(client, base)["days"] for r in d["items"]] == [done]
    assert all(line["request"] != done for line in client.get(f"{base}/today/queue").json())


def test_a_batch_with_something_refused_stays_on_today_until_it_is_dismissed_and_comes_back_with_undo(app):
    ws, cfg, store, client, base = app
    request, changeset = review_request(
        store,
        [("action.add", "applied", QUOTE), ("action.add", "refused", None)],
        source=make_source(ws, store, key="r"),
    )
    assert [line.request for line in lines(app, "review")] == [request]
    # Opening the list does not take the line away: what could not be recorded is still for the person to see.
    assert client.post(f"{base}/waiting/looked", json={"screen": "handled"}).status_code == 200
    assert [line.request for line in lines(app, "review")] == [request]
    done = client.post(f"{base}/changesets/dismiss", json={"changesets": [changeset]})
    assert done.status_code == 200 and lines(app, "review") == []
    signal = store.read().get("signal", done.json()["signals"][0]).data
    assert signal["kind"] == "dismissed" and signal["refs"] == [request]
    assert store.read().get("changeset", changeset).data["ops"][0]["status"] == "applied", "what was done stays"
    assert client.post(f"{base}/changesets/bring-back", json=done.json()).json() == {"reopened": 1}
    assert [line.request for line in lines(app, "review")] == [request]


def test_a_change_that_asks_the_person_something_is_answered_never_dismissed(app):
    ws, cfg, store, client, base = app
    _, changeset = review_request(store, [("action.add", "held", None)], source=make_source(ws, store, key="h"))
    assert client.post(f"{base}/changesets/dismiss", json={"changesets": [changeset]}).status_code >= 400
    assert not store.read().get("changeset", changeset).data["reviewed"]


def test_routine_is_only_what_was_done_never_what_was_refused():
    class Line:
        kind = "review"
        deciding: list[str] = []
        outcome = {"actions_added": 2, "drafts": 1}

    assert review_batches.routine(Line)
    Line.deciding = ["question:Q-1"]
    assert review_batches.routine(Line), "what it asks is a line of its own"
    for words in ({"held": 1, "actions_added": 1}, {"refused": 1}, {}):
        Line.outcome = words
        assert not review_batches.routine(Line)
    Line.outcome = {"questions": 1}
    Line.kind = "refused"
    assert not review_batches.routine(Line)


# ---- S-1976: looked at once shown, and nothing to approve ----


@pytest.mark.parametrize("screen", ["handled", "changed"])
def test_opening_a_list_of_what_was_done_counts_all_of_it_as_looked_at_with_no_signal(app, screen):
    ws, cfg, store, client, base = app
    new, changeset = review_request(store, [("action.add", "applied", QUOTE)], source=make_source(ws, store, key="a"))
    asks, asking = review_request(store, [("action.add", "held", None)], source=make_source(ws, store, key="b"))
    assert client.get(f"{base}/waiting").json()["changed"]["total"] == 2
    assert client.get(f"{base}/handled/work/new").json() == {"new": 2}
    signals = len(store.read().list("signal"))
    assert client.post(f"{base}/waiting/looked", json={"screen": screen}).status_code == 200
    for cs_id in (changeset, asking):
        found = store.read().get("changeset", cs_id).data
        assert found["reviewed"] is True and found["reviewed_by"] == "app", "shown, never the person's own check"
    assert store.read().get("request", new).data["state"] == "done"
    assert store.read().get("changeset", asking).data["ops"][0]["status"] == "held", "a question is still a question"
    assert len(store.read().list("signal")) == signals, "being shown something says nothing about whether it was right"
    assert client.get(f"{base}/waiting").json()["changed"]["total"] == 0
    if screen == "handled":
        assert client.get(f"{base}/handled/work/new").json() == {"new": 0}
    rows = {c["id"]: c for c in client.get(f"{base}/changes").json()}
    assert rows[new]["views"] == [] and rows[new]["review"] == "seen"


@pytest.mark.parametrize("route", ["changesets/{cs}/looks-good", "changesets/confirm", "changesets/{cs}/reopen"])
def test_there_is_no_way_to_approve_what_was_done(app, route):
    ws, cfg, store, client, base = app
    _, changeset = make_result(store, make_source(ws, store))
    assert client.post(f"{base}/{route.format(cs=changeset)}", json={}).status_code in (404, 405)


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
    # The tab counts the work taken care of: an item not read yet is said on its own line and is never in that count.
    assert len(view["unread"]) == 1
    assert view["counts"]["work"] == 0
    with store.transaction() as tx:
        cur = tx.get("request", waiting)
        tx.update("request", waiting, {"state": "done"}, _CTX, read_version=cur.version)
    assert work(client, base)["unread"] == []
    assert work(client, base)["counts"]["work"] == 0


# ---- S-1977: a row opens into every single thing ----


def test_a_row_opens_into_every_step_with_how_each_ended(app):
    ws, cfg, store, client, base = app
    request, changeset = make_result(
        store,
        make_source(ws, store),
        ops=[
            ("fact", "applied", QUOTE),
            ("question.add", "applied", None),
            ("lesson.add", "applied", None),
            ("lesson.add", "applied", None),
            ("action.close", "held", None),
            ("action.add", "undone", None),
            ("action.add", "refused", None),
        ],
    )
    lesson = {
        "origin": "input",
        "text": "A proof is a printed sample.",
        "activated": "input",
        "learned_at": NOW.isoformat(),
    }
    with store.transaction() as tx:
        asked = tx.create(
            "question",
            {"title": "Which day suits?", "to": "The printer", "status": "answered", "answer": "Tuesday"},
            _CTX,
        ).id
        used = tx.create("lesson", {**lesson, "status": "active", "kept_at": NOW.isoformat()}, _CTX).id
        out = tx.create("lesson", {**lesson, "status": "retired"}, _CTX).id
        cur = tx.get("changeset", changeset)
        refs = {1: ("question", asked), 2: ("lesson", used), 3: ("lesson", out)}
        ops = [
            {**o, "records": [{"kind": refs[i][0], "id": refs[i][1]}] if i in refs else []}
            for i, o in enumerate(cur.data["ops"])
        ]
        tx.update("changeset", changeset, {"ops": ops, "status": "held"}, _CTX, read_version=cur.version)
    got = client.get(f"{base}/handled/work/{request}").json()
    assert got["standing"] == "asks" and got["can_reconsider"] is True
    assert [i["index"] for i in got["items"]] == list(range(7)), "nothing is left out"
    assert [i["status"] for i in got["items"]] == [o["status"] for o in ops]
    assert [i["ended"] for i in got["items"]] == [None, "answered", None, "taken_out", "waiting", None, None]
    assert got["items"][1]["answer"] == "Tuesday"
    assert [i["learned"] for i in got["items"]] == [False, False, True, True, False, False, False]
    # Each step in full, with its Undo, is the same index of the change.
    full = client.get(f"{base}/changes/{request}").json()["changeset"]
    assert {o["index"] for o in full["ops"]} == {i["index"] for i in got["items"]}


def test_a_row_stays_when_everything_in_it_was_taken_back_and_says_so(app):
    ws, cfg, store, client, base = app
    request, changeset = make_result(store, make_source(ws, store), ops=[("action.add", "undone", None)])
    with store.transaction() as tx:
        cur = tx.get("changeset", changeset)
        tx.update("changeset", changeset, {"status": "undone"}, _CTX, read_version=cur.version)
    (row,) = [r for d in work(client, base)["days"] for r in d["items"]]
    assert row["id"] == request and row["standing"] == "undone" and row["steps"] == 1


def test_the_home_screens_count_is_what_was_done_since_the_person_last_looked(app):
    ws, cfg, store, client, base = app
    make_result(store, make_source(ws, store, key="a"))
    assert client.get(f"{base}/handled/work/new").json() == {"new": 1}
    client.post(f"{base}/waiting/looked", json={"screen": "handled"})
    assert client.get(f"{base}/handled/work/new").json() == {"new": 0}
    late, changeset = make_result(store, make_source(ws, store, key="b"), at=NOW - timedelta(days=1))
    with store.transaction() as tx:
        cur = tx.get("changeset", changeset)
        later = (NOW + timedelta(hours=1)).isoformat()
        tx.update("changeset", changeset, {"created_at": later}, _CTX, read_version=cur.version)
    assert client.get(f"{base}/handled/work/new").json() == {"new": 1}, "by when it was done, not when it came in"
