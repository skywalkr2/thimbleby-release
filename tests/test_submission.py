"""One press of Hand in is one piece of work (S-1992): the note, what was pasted and every file go in together or not at
all, are read once and together, and make one change with one Undo. Names come from the fixtures; the AI is the stub and
nothing reaches a network."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import redo, submission
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.ai.task import AiError
from engine.applier import PASTED_ENDING_WAITS, release, undo
from engine.corrections import request_change
from engine.dispatcher import process, retry, send_back
from engine.extract import fixtures
from engine.held_ask import reason_of
from engine.intake import IntakeError, source_text, waiting_hand_ins
from engine.project_knows import knows
from engine.stages import approve_stage_request
from engine.storage import WriteContext
from tests.test_capture import NOW, PICTURE, SOUND, workspace

READS = {"image_models": ["default"]}
NOTE = "This came from the supplier."
PASTED = "The hall is booked for the ninth."


@pytest.fixture(autouse=True)
def _no_responder():
    yield
    set_responder(None)


@pytest.fixture
def opened(tmp_path):
    ws, cfg, store = workspace(tmp_path, ai=READS)
    yield ws, cfg, store
    store.close()


def given(name, data=None):
    if name.endswith(".docx"):
        return submission.GivenFile(name, "", data or fixtures.document(body=f"Words of {name}."))
    return submission.GivenFile(name, "", data or (SOUND if name.endswith(".m4a") else PICTURE))


def handed(opened, **what):
    ws, cfg, store = opened
    return submission.hand_in(ws, store, cfg, Router(cfg, store, env={}), now=NOW, **what)


def run(opened, request):
    ws, cfg, store = opened
    return process(ws, store, cfg, Router(cfg, store, env={}), request, now=NOW)


def answers(asked, *, picture="The plan says Tuesday.", spoken="Ring them on Friday.", ops=None):
    """The stub's answers, with every task it was asked kept in `asked`."""

    def answer(task):
        asked.append(task)
        if task.image is not None:
            return picture(task) if callable(picture) else picture
        if task.audio is not None:
            return spoken
        found = ops or [
            {"op": "note", "text": "The hall is booked.", "evidence": {"quote": PASTED}},
            {"op": "note", "text": "The plan is for Tuesday.", "evidence": {"quote": "The plan says Tuesday."}},
        ]
        return json.dumps({"summary": "Filed what came in.", "ops": found})

    set_responder(answer)
    return asked


def requests(store):
    return store.read().list("request")


def text_of(opened, source):
    ws, _, store = opened
    return source_text(ws, store, source)


# ---- one submission is one request -----------------------------------------------------------------------------------


def test_a_note_a_paste_two_documents_and_a_picture_are_one_request_one_change_and_one_undo(opened):
    ws, cfg, store = opened
    asked = answers([])
    done = handed(opened, note=NOTE, pasted=PASTED, files=[given("a.docx"), given("plan.png"), given("b.docx")])
    (request,) = requests(store)
    assert request.id == done.request and request.data["note"] == NOTE
    (source,) = store.read().list("source")
    assert source.data["trust"] == "untrusted"

    cs = run(opened, done.request)
    assert [t.kind for t in asked] == ["read-image", "notes"]
    whole = asked[-1].request
    for words in (PASTED, "Words of a.docx.", "The plan says Tuesday.", "Words of b.docx."):
        assert words in whole and text_of(opened, done.source).count(words) == 1
    assert f"<note>\n{NOTE}\n</note>" in whole and "not read" not in whole
    assert [r.id for r in requests(store)] == [done.request]
    assert [c.id for c in store.read().list("changeset")] == [cs]
    assert len(store.read().list("note")) == 2
    undo(store, cs)
    assert not store.read().list("note")
    text = text_of(opened, done.source)
    assert text.startswith(PASTED)
    assert text.index("a.docx") < text.index("plan.png") < text.index("b.docx")
    assert len(list(ws.sources_dir.glob("*.txt"))) == 1  # the text from before the picture was read is gone


def test_words_and_a_file_handed_in_on_a_project_are_what_is_known_about_it(opened):
    """A project nobody has told anything about offers both; each lands on that project with nothing chosen again."""
    ws, cfg, store = opened
    answers([], ops=[])
    project = store.read().list("project")[0].id
    before = {s["key"]: s["inputs"] for s in knows(store.read(), project, cfg)["sources"]}
    run(opened, handed(opened, pasted=PASTED, project=project).request)
    run(opened, handed(opened, files=[given("berths.docx")], project=project).request)
    assert all(project in s.data["projects"] for s in store.read().list("source"))
    after = knows(store.read(), project, cfg)["sources"]
    assert sum(s["inputs"] for s in after) == sum(before.values()) + 2


def test_a_file_that_is_too_large_refuses_all_of_it_by_name_and_saves_nothing(opened):
    ws, cfg, store = opened
    cfg.storage.files.max_file_mb = 0.001
    big = given("big.png", PICTURE + b"0" * 5000)
    with pytest.raises(IntakeError, match="big.png is larger than"):
        handed(opened, note=NOTE, pasted=PASTED, files=[given("plan.png"), big])
    assert not requests(store) and not store.read().list("file") and not store.read().list("source")


def test_a_failure_while_it_is_saved_leaves_nothing_of_it(opened, monkeypatch):
    _, _, store = opened
    monkeypatch.setattr(submission, "save_pasted", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        handed(opened, note=NOTE, pasted=PASTED, files=[given("plan.png"), given("other.png")])
    assert not requests(store) and not store.read().list("file") and not store.read().list("source")


def test_the_same_press_sent_twice_is_handed_in_once_and_a_changed_sheet_is_not(opened):
    _, _, store = opened
    what = {"note": NOTE, "files": [given("plan.png")], "key": "sheet-1"}
    first, second = handed(opened, **what), handed(opened, **what)
    assert (first.request, first.source) == (second.request, second.source) and len(second.parts) == 1
    assert len(requests(store)) == 1 and len(store.read().list("file")) == 1
    assert handed(opened, **{**what, "note": "Another line."}).request != first.request


# ---- the readings are steps of it ------------------------------------------------------------------------------------


def test_a_stop_between_a_picture_and_the_whole_reads_nothing_twice(opened):
    _, _, store = opened

    def second_fails(task):
        if task.image.name == "two.png":
            raise KeyboardInterrupt
        return "The plan says Tuesday."

    answers([], picture=second_fails)
    done = handed(opened, note=NOTE, pasted=PASTED, files=[given("one.png"), given("two.png")])
    with pytest.raises(KeyboardInterrupt):
        run(opened, done.request)
    assert [p["state"] for p in store.read().get("request", done.request).data["parts"]] == ["read", "read", "waiting"]

    asked = answers([])
    assert run(opened, done.request)
    assert [t.image.name if t.image else t.kind for t in asked] == ["two.png", "notes"]
    assert text_of(opened, done.source).count("The plan says Tuesday.") == 2


def test_a_picture_with_the_same_name_as_another_takes_its_own_place(opened):
    seen = []

    def nth(task):
        seen.append(task)
        return f"Reading number {len(seen)}."

    answers([], picture=nth, ops=[{"op": "note", "text": "Two readings."}])
    done = handed(opened, files=[given("image.png"), given("image.png", PICTURE + b"2")])
    run(opened, done.request)
    text = text_of(opened, done.source)
    assert text.index("Reading number 1.") < text.index("Reading number 2.") and "not read" not in text


def test_a_voice_note_joins_the_persons_own_note_and_never_the_outside_content(opened):
    _, _, store = opened
    asked = answers([])
    done = handed(opened, note=NOTE, pasted=PASTED, files=[given("memo.m4a")])
    run(opened, done.request)
    assert store.read().get("request", done.request).data["note"] == f"{NOTE}\n\nRing them on Friday."
    assert "Ring them on Friday." not in text_of(opened, done.source)
    assert f"<note>\n{NOTE}\n\nRing them on Friday.\n</note>" in asked[-1].request


def test_a_voice_note_by_itself_is_read_as_a_note_and_is_listed_by_its_name_while_it_waits(opened):
    ws, _, store = opened
    asked = answers([], ops=[{"op": "note", "text": "Ring them on Friday."}])
    done = handed(opened, files=[given("memo.m4a")])
    assert done.source is None and [w.words for w in waiting_hand_ins(ws, store)] == ["memo.m4a"]
    run(opened, done.request)
    assert [t.kind for t in asked] == ["transcribe", "notes"] and len(requests(store)) == 1
    assert store.read().get("request", done.request).data["state"] == "review"


# ---- a part that can't be read ---------------------------------------------------------------------------------------


def test_a_part_nothing_can_read_is_kept_and_named_and_the_rest_is_read(tmp_path):
    opened = workspace(tmp_path, ai={"image_models": ["another-model"]})
    ws, cfg, store = opened
    try:
        asked = answers([])
        done = handed(
            opened, note=NOTE, pasted=PASTED, files=[given("plan.png"), given("odd.bin", b"\x00\x01\x02" * 40)]
        )
        assert [p["state"] for p in done.parts] == ["read", "unread", "unread"]
        assert {f.data["name"] for f in store.read().list("file")} == {"plan.png", "odd.bin"}
        run(opened, done.request)
        assert [t.kind for t in asked] == ["notes"]
        assert "Attached picture: plan.png (not read: none of your AI accounts can read pictures)" in asked[0].request
        assert "Attached file: odd.bin (not read: " in asked[0].request
        told = submission.unread_parts(cfg, store.read().get("request", done.request).data)
        assert len(told) == 2 and told[0]["line"].startswith("plan.png couldn't be read: none of your AI accounts")
    finally:
        store.close()


def test_a_note_with_only_a_file_nothing_can_read_stays_the_persons_own_and_says_which_one_is_missing(tmp_path):
    opened = workspace(tmp_path, ai={"image_models": ["another-model"]})
    _, _, store = opened
    try:
        asked = answers([], ops=[{"op": "note", "text": "It came from the supplier."}])
        done = handed(opened, note=NOTE, files=[given("plan.png")])
        assert done.source is None
        run(opened, done.request)
        assert "plan.png" in asked[0].request and "could not be read" in asked[0].request
    finally:
        store.close()


def test_only_files_nothing_can_read_are_kept_once_with_nothing_to_do(tmp_path):
    opened = workspace(tmp_path, ai={"image_models": ["another-model"]})
    _, _, store = opened
    try:
        for _ in range(2):
            done = handed(opened, files=[given("plan.png")], key="sheet-1")
            assert done.request is None and done.parts[0]["state"] == "unread"
        assert len(store.read().list("file")) == 1 and not requests(store)
    finally:
        store.close()


def test_a_picture_with_nothing_in_it_is_said_to_be_unread_and_the_rest_goes_on(opened):
    _, cfg, store = opened
    asked = answers([], picture="  ", ops=[{"op": "note", "text": "The hall is booked."}])
    done = handed(opened, pasted=PASTED, files=[given("blank.png")])
    assert run(opened, done.request)
    assert "Attached picture: blank.png (not read: nothing could be made out in it)" in asked[-1].request
    assert submission.unread_parts(cfg, store.read().get("request", done.request).data)


def test_a_picture_by_itself_with_nothing_in_it_stops_for_the_person_and_can_be_tried_again(opened):
    _, _, store = opened
    answers([], picture=" ")
    done = handed(opened, files=[given("blank.png")])
    assert run(opened, done.request) is None
    stopped = store.read().get("request", done.request).data
    assert stopped["state"] == "needs_you" and "blank.png couldn't be read" in stopped["waiting"]
    asked = answers([], ops=[{"op": "note", "text": "Tuesday."}])
    retry(store, done.request)
    assert run(opened, done.request) and [t.kind for t in asked] == ["read-image", "notes"]


def test_a_picture_that_keeps_failing_is_tried_again_and_then_left_out(opened):
    _, cfg, store = opened

    def down(task):
        raise AiError("provider_down", "no answer")

    answers([], picture=down, ops=[{"op": "note", "text": "The hall is booked."}])
    done = handed(opened, pasted=PASTED, files=[given("plan.png")])
    for _ in range(cfg.dispatch.retries):
        assert run(opened, done.request) is None
        assert store.read().get("request", done.request).data["state"] == "queued"
    assert run(opened, done.request)
    assert store.read().get("request", done.request).data["parts"][1]["state"] == "unread"


# ---- one hold and one go ---------------------------------------------------------------------------------------------


def test_a_paused_account_holds_all_of_it_with_one_line_and_then_pays_for_each_reading_once(opened):
    _, _, store = opened
    calls = []

    def paused_at_the_whole(task):
        calls.append(task.kind)
        if task.image is not None:
            return "The plan says Tuesday."
        raise AiError("rate_limited", "limit reached", retry_after=3600)

    set_responder(paused_at_the_whole)
    done = handed(opened, note=NOTE, pasted=PASTED, files=[given("plan.png")])
    run(opened, done.request)
    held = store.read().get("request", done.request).data
    assert held["state"] == "queued" and held["cause"]["kind"] == "paused" and len(requests(store)) == 1
    answers(calls_after := [])
    ws, cfg, _ = opened
    from datetime import timedelta

    process(ws, store, cfg, Router(cfg, store, env={}), done.request, now=NOW + timedelta(days=2))
    assert calls.count("read-image") == 1 and [t.kind for t in calls_after].count("read-image") == 0


def test_one_go_with_one_figure_covers_the_readings_and_the_whole(tmp_path):
    opened = workspace(tmp_path, price=2.0, ai=READS, budgets={"confirm_above_usd": 0.0001, "per_run_usd": 5})
    ws, cfg, store = opened
    try:
        asked = answers([])
        done = handed(opened, note=NOTE, pasted=PASTED, files=[given("plan.png"), given("memo.m4a")])
        assert run(opened, done.request) is None and not asked
        held = store.read().get("request", done.request)
        assert held.data["approval"] == "required"
        router = Router(cfg, store, env={})
        waits = submission.steps(ws, store, cfg, router, held.data, "internal", frozenset())
        assert held.data["estimate_usd"] > sum(s.estimate for s in waits.steps) > 0
        approve_stage_request(store, done.request, held.version)
        assert run(opened, done.request)
        assert [t.kind for t in asked] == ["read-image", "transcribe", "notes"]
    finally:
        store.close()


def test_nothing_is_sent_before_the_first_go(tmp_path):
    opened = workspace(tmp_path, ai=READS, budgets={"first_go": True})
    _, _, store = opened
    try:
        asked = answers([])
        done = handed(opened, pasted=PASTED, files=[given("plan.png")])
        assert run(opened, done.request) is None and not asked
        assert store.read().get("request", done.request).data["approval"] == "required"
    finally:
        store.close()


# ---- whose words the whole of it is ----------------------------------------------------------------------------------


STRANGER = "Someone Nobody Knows"


def questions(store):
    return [q for q in store.read().list("question") if (q.data.get("resolves") or {}).get("kind") == "document_author"]


def me(cfg, store):
    return store.read().get("person", cfg.workspace.user.person).data["full_name"]


def document(name, by):
    return submission.GivenFile(name, "", fixtures.document(body=f"Words of {name}.", by=by))


def test_a_source_is_the_persons_own_only_when_every_part_is(opened):
    _, cfg, store = opened
    mine = me(cfg, store)

    def trust(**what):
        source = handed(opened, **what).source
        return store.read().get("source", source).data["trust"]

    assert trust(files=[document("a.docx", mine), document("b.docx", mine)], note="I wrote these") == "trusted"
    assert trust(files=[document("a.docx", STRANGER), document("b.docx", STRANGER)], mine=True) == "trusted"
    assert trust(files=[document("a.docx", mine), document("b.docx", mine)], pasted=PASTED) == "untrusted"
    assert trust(files=[document("a.docx", mine), given("plan.png")], mine=True) == "untrusted"
    assert trust(files=[document("a.docx", mine), document("c.docx", STRANGER)], note="Please file") == "untrusted"
    assert not questions(store)


def test_whose_a_document_is_is_asked_only_when_the_answer_settles_the_whole(opened):
    ws, cfg, store = opened
    from engine import document_author

    handed(opened, files=[document("a.docx", STRANGER), document("b.docx", "Another Stranger")])
    handed(opened, files=[document("c.docx", STRANGER), given("plan.png")])
    assert not questions(store)
    handed(opened, files=[document("d.docx", STRANGER), document("e.docx", me(cfg, store))])
    assert not questions(store)
    done = handed(opened, files=[document("f.docx", me(cfg, store)), document("g.docx", me(cfg, store))])
    (question,) = questions(store)
    assert [i["title"] for i in question.data["resolves"]["items"]] == ["f.docx", "g.docx"]
    document_author.answer(ws, store, cfg, question.id, True, now=NOW)
    assert store.read().get("source", done.source).data["trust"] == "trusted"


def test_an_answer_about_one_of_two_documents_never_makes_both_the_persons_own(opened):
    """Two files nobody is named in are one question; a later file by one of those names never stands for both."""
    from engine.document_author import Whose, _settle_versions
    from engine.names import People

    _, cfg, store = opened
    items = [
        {"title": "a", "digest": "1", "source": "SRC-9", "authors": [STRANGER]},
        {"title": "b", "digest": "2", "source": "SRC-9", "authors": [me(cfg, store)]},
    ]
    found = _settle_versions(store, People(store, cfg), cfg, {"items": items})
    assert found["SRC-9"] == Whose(False, STRANGER, None)


# ---- the route -------------------------------------------------------------------------------------------------------


def sheet(files=(), **head):
    head["files"] = [{"name": n, "media_type": t, "size": len(d)} for n, t, d in files]
    return json.dumps(head).encode() + b"\n" + b"".join(d for _, _, d in files)


def test_the_route_takes_everything_in_one_request_and_refuses_a_large_file_by_name(opened, tmp_path):
    ws, cfg, store = opened
    store.close()
    app = create_app(ws, cfg, "token", ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": "Bearer token"}) as client:
        files = [("plan.png", "image/png", PICTURE), ("a.docx", "", fixtures.document(body="Words with\na line."))]
        done = client.post("/api/handin/sheet", content=sheet(files, note=NOTE, pasted=PASTED, key="k"))
        assert done.status_code == 200, done.text
        assert [(f["name"], f["state"]) for f in done.json()["files"]] == [("plan.png", "waiting"), ("a.docx", "read")]
        (request,) = app.state.store.read().list("request")
        assert request.id == done.json()["request"]
        again = client.post("/api/handin/sheet", content=sheet(files, note=NOTE, pasted=PASTED, key="k"))
        assert again.json() == done.json()

        cfg.storage.files.max_file_mb = 0.001
        big = client.post(
            "/api/handin/sheet", content=sheet([*files, ("big.png", "image/png", PICTURE * 99)], note=NOTE)
        )
        assert big.status_code == 413 and "big.png" in big.json()["detail"]
        short = client.post("/api/handin/sheet", content=sheet(files, note=NOTE)[:-3])
        assert short.status_code == 422 and "nothing was saved" in short.json()["detail"]
        assert client.post("/api/handin/sheet", content=b"no head at all").status_code == 422
        assert client.post("/api/handin/sheet", content=sheet()).status_code == 409
        assert len(app.state.store.read().list("request")) == 1


def test_what_changed_shows_one_row_that_names_the_part_that_could_not_be_read(tmp_path):
    ws, cfg, store = workspace(tmp_path, ai={"image_models": ["another-model"]})
    answers([], ops=[{"op": "note", "text": "The hall is booked.", "evidence": {"quote": PASTED}}])
    done = handed((ws, cfg, store), pasted=PASTED, files=[given("plan.png")])
    run((ws, cfg, store), done.request)
    store.close()
    app = create_app(ws, cfg, "token", ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": "Bearer token"}) as client:
        (row,) = client.get("/api/changes").json()
    assert row["id"] == done.request and row["changeset"]["ops"]
    (part,) = row["unread_parts"]
    assert part["name"] == "plan.png" and part["line"].startswith("plan.png ")


RULE = "From now on, send every invoice to the printer."
BROUGHT = [
    ({"op": "rule.add", "text": RULE, "evidence": {"quote": RULE}}, "rule", True),
    (
        {"op": "fact", "text": "The hall is booked for the ninth", "evidence": {"quote": PASTED}},
        "fact",
        False,
    ),
]


@pytest.mark.parametrize("brought", [True, False])
@pytest.mark.parametrize(("op", "kind", "reaches"), BROUGHT, ids=["a rule", "a fact"])
def test_pasted_words_handed_in_as_the_persons_do_the_work_and_ask_before_a_far_reaching_step(
    opened, op, kind, reaches, brought
):
    """Their pasted words are their note, so the work is done at once; a rule in them waits for their yes, where the
    same words typed apply."""
    store = opened[2]
    before = {r.id for r in store.read().list(kind)}
    set_responder(lambda task: json.dumps({"summary": "Done.", "ops": [op]}))
    request = handed(opened, note=op["evidence"]["quote"], brought=brought).request
    assert bool(store.read().get("request", request).data.get("note_brought")) is brought
    run(opened, request)
    made = [r for r in store.read().list(kind) if r.id not in before]
    assert bool(made) is not (reaches and brought), [
        (k, v)
        for k, v in store.read().get("request", request).data.items()
        if k in ("state", "waiting", "failure_history", "stopped_rounds", "error")
    ]
    statuses = [
        o["status"] for c in store.read().list("changeset") if c.data.get("request") == request for o in c.data["ops"]
    ]
    assert ("held" in statuses) is (reaches and brought), statuses


CONFIRMED = "The supplier confirmed the licence, so stop waiting on them."


@pytest.mark.parametrize("theirs", [True, False], ids=["sent as theirs", "somebody's message"])
def test_a_pasted_correction_changes_the_to_do_at_once_teaches_and_asks_before_a_rule(opened, theirs):
    """A correction pasted into its box is the person's own: the to-do comes off hold, and their words are what the
    assistant learns from. A rule among them still waits for their yes."""
    ws, cfg, store = opened
    held = {"since": "2026-10-01", "waiting_for": "the supplier confirming the licence"}
    with store.transaction() as tx:
        todo = tx.create(
            "action",
            {"text": "Move the licence over", "owners": [{"person": cfg.workspace.user.person}], "on_hold": held},
            WriteContext(actor="pm", trust="trusted", op="test"),
        ).id
    words = f"{CONFIRMED} {RULE}"
    ops = [
        {"op": "action.unhold", "id": todo, "evidence": {"quote": CONFIRMED}},
        {
            "op": "record.set",
            "kind": "action",
            "id": todo,
            "field": "text",
            "value": "Finish the licence paperwork",
            "evidence": {"quote": CONFIRMED},
        },
        {"op": "rule.add", "text": RULE, "evidence": {"quote": RULE}},
    ]
    set_responder(lambda task: json.dumps({"summary": "Done.", "ops": ops}))
    said = (words, "") if theirs else ("", words)
    request, signal = request_change(ws, store, cfg, "action", todo, *said, brought=theirs)
    assert (store.read().get("signal", signal).data["note"] == words) is theirs
    run(opened, request)
    statuses = [
        o["status"] for c in store.read().list("changeset") if c.data.get("request") == request for o in c.data["ops"]
    ]
    if theirs:
        assert statuses == ["applied", "applied", "held"]
        now = store.read().get("action", todo).data
        assert not now.get("on_hold") and now["text"] == "Finish the licence paperwork"
    else:
        assert statuses[-1] == "held", statuses


@pytest.mark.parametrize("brought", [True, False], ids=["pasted", "typed"])
@pytest.mark.parametrize("step", ["action.close", "action.drop"])
def test_a_pasted_correction_asks_before_it_ends_another_to_do(opened, step, brought):
    """The to-do the correction is about is finished or dropped at once, and another one waits for a yes when the words
    were pasted. A change to another one that ends nothing is made at once, and typed words end both."""
    ws, cfg, store = opened
    mine = [{"person": cfg.workspace.user.person}]
    with store.transaction() as tx:
        by = WriteContext(actor="pm", trust="trusted", op="test")
        texts = ("Move the licence over", "Book the hall", "Order the chairs")
        this, other, third = (tx.create("action", {"text": t, "owners": mine}, by).id for t in texts)
    words = "The licence and the hall are both settled, and we need forty chairs."
    evidence = {"evidence": {"quote": words}}
    chairs = {"op": "record.set", "kind": "action", "id": third, "field": "text", "value": "Order forty chairs"}
    ends = [{"op": step, "id": i, **({"reason": "Settled"} if step == "action.drop" else {})} for i in (this, other)]
    set_responder(lambda task: json.dumps({"summary": "Done.", "ops": [{**o, **evidence} for o in (*ends, chairs)]}))
    request, _ = request_change(ws, store, cfg, "action", this, words, "", brought=brought)
    run(opened, request)
    view = store.read()
    [cs] = [c for c in view.list("changeset") if c.data.get("request") == request]
    assert [o["status"] for o in cs.data["ops"]] == ["applied", "held" if brought else "applied", "applied"]
    assert (view.get("action", other).data["status"] == "open") is brought
    if brought:
        assert reason_of(cs.data["ops"][1]) == PASTED_ENDING_WAITS
        release(store, cfg, cs.id, 1)
        assert store.read().get("action", other).data["status"] != "open"


@pytest.mark.parametrize("since", ["typed", "typed, then done again", "pasted", "the old words"])
def test_a_typed_yes_on_a_line_sent_back_ends_it_without_asking_again(opened, since):
    """S-2980: a pasted correction waits before it ends another to-do; once the person types that it is so and sends the
    line back, it is done. Words pasted into that box too, or a step that rests on the first ones, ask as before."""
    ws, cfg, store = opened
    mine = [{"person": cfg.workspace.user.person}]
    with store.transaction() as tx:
        by = WriteContext(actor="pm", trust="trusted", op="test")
        this, other = (tx.create("action", {"text": t, "owners": mine}, by).id for t in ("Move it", "Book the hall"))
    words, yes = "The licence and the hall are both settled.", "Yes, the hall is booked, close it"
    quote = [words]
    set_responder(
        lambda task: json.dumps(
            {"summary": "Done.", "ops": [{"op": "action.close", "id": other, "evidence": {"quote": quote[0]}}]}
        )
    )
    request, _ = request_change(ws, store, cfg, "action", this, words, "", brought=True)
    run(opened, request)
    [cs] = [c for c in store.read().list("changeset") if c.data.get("request") == request]
    assert cs.data["ops"][0]["status"] == "held"
    quote[0] = words if since == "the old words" else yes
    again = send_back(store, cs.id, yes, ops=[0], brought=since == "pasted")
    if since == "typed, then done again":
        with store.transaction() as tx:
            by = WriteContext(actor="pm", trust="trusted", op="test")
            sent = tx.get("request", again)
            tx.update("request", again, {"state": "done", "waiting": None}, by, read_version=sent.version)
            again = redo.again_in(tx, sent, "Look at this once more.", by, datetime.now(UTC), previous=again)
    run(opened, again)
    assert (store.read().get("action", other).data["status"] != "open") is since.startswith("typed")


@pytest.mark.parametrize("typed", ["", "See what they wrote."], ids=["mail alone", "below a typed line"])
@pytest.mark.parametrize("step", ["action.close", "action.drop"])
def test_a_message_pasted_into_a_correction_asks_before_it_ends_another_to_do(opened, step, typed):
    """A correction made by pasting somebody's message ends the to-do it is about at once, and asks before it ends
    another one, also one that was itself made from a message."""
    ws, cfg, store = opened
    mine = [{"person": cfg.workspace.user.person}]
    with store.transaction() as tx:
        by = WriteContext(actor="assistant", trust="untrusted", op="test")
        texts = ("Pay the hall deposit", "Pay the spring room deposit")
        this, other = (tx.create("action", {"text": t, "owners": mine}, by).id for t in texts)
    closing = step == "action.close"
    now = "is paid, thank you" if closing else "is no longer needed, so please drop it"
    said = (f"The hall deposit {now}.", f"The spring room deposit {now}.")
    mail = f"From: Osric Pell <osric@elsewhere.example>\nSubject: Rooms\n\n{said[0]}\n{said[1]}\n\nOsric"
    why = {} if closing else {"reason": "No longer needed"}
    ends = [{"op": step, "id": i, **why, "evidence": {"quote": q}} for i, q in zip((this, other), said, strict=True)]
    set_responder(lambda task: json.dumps({"summary": "Done.", "ops": ends}))
    request, _ = request_change(ws, store, cfg, "action", this, typed, mail)
    run(opened, request)
    view = store.read()
    [cs] = [c for c in view.list("changeset") if c.data.get("request") == request]
    assert [o["status"] for o in cs.data["ops"]] == ["applied", "held"]
    assert reason_of(cs.data["ops"][1]) == PASTED_ENDING_WAITS
    assert view.get("action", other).data["status"] == "open"
    release(store, cfg, cs.id, 1)
    assert store.read().get("action", other).data["status"] != "open"


#: What the words say (of the person `{who}`), and the step they become.
WAITS = {
    "a paid account": ("We changed banks, so Northgate is now paid to account 5512", "fact"),
    "a first address": ("{who}'s address is new@other.example.", "person.contact"),
    "who approves": ("{who} approves all invoices from now on.", "routing.add"),
}


@pytest.mark.parametrize("brought", [True, False], ids=["pasted", "typed"])
@pytest.mark.parametrize("case", WAITS)
def test_pasted_words_never_change_who_is_paid_reached_or_in_charge_by_themselves(opened, case, brought):
    """A pasted message may be somebody else's though it was left as the person's own: the account they had stays the
    one in use, nobody gets a new address, and nobody is put in charge, until they say yes. Typed, it applies."""
    ws, cfg, store = opened
    them = next(
        p for p in store.read().list("person") if not p.data.get("how_to_reach") and p.id != cfg.workspace.user.person
    )
    kept = "Northgate is paid to account 4410"
    set_responder(
        lambda task: json.dumps(
            {"summary": "Done.", "ops": [{"op": "fact", "text": kept, "evidence": {"quote": kept}}]}
        )
    )
    run(opened, handed(opened, note=kept).request)
    old = next(f for f in store.read().list("fact") if f.data["text"] == kept)
    words, name = WAITS[case][0].format(who=them.data["full_name"]), WAITS[case][1]
    given = {
        "fact": {"text": words, "supersedes": old.id},
        "person.contact": {"person": them.id, "kind": "email", "value": "new@other.example"},
        "routing.add": {"text": words, "topic": "approving invoices", "person": them.id},
    }
    op = {"op": name, **given[name], "evidence": {"quote": words}}
    set_responder(lambda task: json.dumps({"summary": "Done.", "ops": [op]}))
    run(opened, handed(opened, note=words, brought=brought).request)
    view = store.read()
    assert len(view.list("changeset")) == 2, "the answer was read"
    replaced = any(f.data.get("supersedes") == old.id for f in view.list("fact"))
    reached = "new@other.example" in json.dumps(view.get("person", them.id).data)
    leads = any(r.data.get("status") == "active" and "invoices" in r.data["topic"] for r in view.list("routing_entry"))
    done = {"a paid account": replaced, "a first address": reached, "who approves": leads}
    assert done == {name: name == case and not brought for name in done}, done


#: What a pasted correction may teach, and whether it waits: who is in charge does, what something is about doesn't.
TAUGHT = {
    "who approves": ("routing.add", "approves invoices.", True),
    "a lesson about who is in charge": ("lesson.add", "is now in charge of invoices.", True),
    "a lesson about what somebody does": ("lesson.add", "reviews all the supplier invoices.", True),
    "what mail is about": ("lesson.add", "", False),
    "what a thing does": ("lesson.add", "The east door leads to the lobby.", False),
}


@pytest.mark.parametrize("brought", [True, False], ids=["pasted", "typed"])
@pytest.mark.parametrize("case", TAUGHT)
def test_what_a_pasted_correction_teaches_never_puts_somebody_in_charge_by_itself(opened, case, brought):
    """The learning after a pasted correction reads the same pasted words: who does or approves a kind of work waits
    for a yes there too, and an ordinary lesson is in use at once. Typed, each is in use at once."""
    from engine import learn

    ws, cfg, store = opened
    with store.transaction() as tx:
        todo = tx.create(
            "action",
            {"text": "Pay the hall invoice", "owners": [{"person": cfg.workspace.user.person}]},
            WriteContext(actor="pm", trust="trusted", op="test"),
        ).id
    them = next(p for p in store.read().list("person") if p.id != cfg.workspace.user.person)
    name, rest, waits = TAUGHT[case]
    who = them.data["full_name"]
    words = (rest if rest.startswith("The ") else f"{who} {rest}") if rest else "Hall mail is about the spring move."
    _request, signal = request_change(ws, store, cfg, "action", todo, words, brought=brought)
    assert bool(store.read().get("signal", signal).data.get("pasted")) is brought
    op = {"op": name, "text": words, "evidence": {"quote": words}}
    if name == "routing.add":
        op.update(topic="approving invoices", person=them.id)
    (queued,) = [r for r in store.read().list("request") if r.data["task"] == learn.TASK]
    set_responder(lambda task: json.dumps({"summary": "Learned.", "topic": "invoices", "ops": [op]}))
    run(opened, queued.id)
    (ended,) = [c for c in store.read().list("changeset") if c.data.get("request") == queued.id]
    expected = "held" if waits and brought else "applied"
    assert [o["status"] for o in ended.data["ops"]] == [expected], ended.data["ops"]
    kind = "routing_entry" if name == "routing.add" else "lesson"
    active = [r for r in store.read().list(kind) if r.data["status"] == "active" and r.data["text"] == words]
    assert bool(active) is (expected == "applied")


@pytest.mark.parametrize("brought", [True, False], ids=["pasted", "typed"])
def test_a_new_owner_said_in_pasted_words_marks_the_correction_as_pasted(opened, brought):
    """Handed-in words that give a to-do the assistant made to somebody else are a correction to learn from; pasted
    ones say so, and the learning after them reads that."""
    from engine import learn

    ws, cfg, store = opened
    with store.transaction() as tx:
        todo = tx.create(
            "action",
            {"text": "Pay the hall deposit", "owners": [{"person": cfg.workspace.user.person}]},
            WriteContext(actor="assistant", trust="trusted", op="test"),
        ).id
    them = next(p for p in store.read().list("person") if p.id != cfg.workspace.user.person)
    words = f"{them.data['full_name']} pays the hall deposit from now on."
    op = {"op": "action.owners", "id": todo, "owners": [them.id], "evidence": {"quote": words}}
    set_responder(lambda task: json.dumps({"summary": "Done.", "ops": [op]}))
    run(opened, handed(opened, note=words, brought=brought).request)
    assert [o["person"] for o in store.read().get("action", todo).data["owners"]] == [them.id]
    (signal,) = [s for s in store.read().list("signal") if s.data["kind"] == "change_requested"]
    assert bool(signal.data.get("pasted")) is brought
    (queued,) = [r for r in store.read().list("request") if r.data["task"] == learn.TASK]
    assert learn.from_pasted(store.read(), queued.data) is brought
