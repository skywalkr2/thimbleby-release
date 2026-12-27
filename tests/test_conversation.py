"""A conversation on a record (design 6.25, 6.32): the person talks to the assistant from a to-do, question, person,
project or calendar entry. Each message is an ask about that record, estimated and held for the person's go above the
configured amount, answered with prose and, when it proposes changes, a changeset each op of which the person keeps
or drops inline; the conversation stays on the record. The AI is the stub; names and ids come from the fixtures."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from engine import conversation
from engine import packet as packets
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.config.schema import Price
from engine.dispatcher import process
from engine.storage import Store, StoreError
from engine.workspace import init_workspace
from tests.conftest import DEMO_A, DEMO_B, fixture_records, without_first_go

NOW = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)
PEOPLE = fixture_records(DEMO_B, "person")
ACTION = next(a for a in fixture_records(DEMO_B, "action") if a.get("status", "open") == "open")
PROJECT = fixture_records(DEMO_B, "project")[0]


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    without_first_go(ws.config_dir)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()
    set_responder(None)


@pytest.fixture
def app_in_a_workspace(tmp_path):
    """The app on the fixture with two sides, with the ids of two of them."""
    from api.app import create_app
    from engine import sides

    ws = init_workspace(tmp_path / "ws", template=DEMO_A, git=False)
    without_first_go(ws.config_dir)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    application = create_app(ws, cfg, "t", start_worker=False)
    store = application.state.store
    here, there = sides.side_ids(store.read(), cfg)[:2]
    yield TestClient(application, headers={"Authorization": "Bearer t"}), ws, cfg, store, here, there
    set_responder(None)


@pytest.fixture
def app(tmp_path):
    from api.app import create_app

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    application = create_app(ws, cfg, "t", start_worker=False)
    c = TestClient(application, headers={"Authorization": "Bearer t"})
    yield c, application.state.store, application.state.worker
    set_responder(None)


def reply(text: str, cites: list[str], *ops):
    """Make the stub answer every ask with one answer and the given ops; returns the packets it was shown."""
    seen = []

    def respond(task):
        seen.append(task)
        return json.dumps(
            {
                "summary": "Answered.",
                "ops": [{"op": "answer", "text": text, "cites": [{"quote": c} for c in cites]}, *ops],
            }
        )

    set_responder(respond)
    return seen


def say(env, message="What is this waiting on?", kind="action", record=ACTION["id"]) -> str:
    _, _, store = env
    return conversation.say(store, kind, record, message)


# ---- saying something ----


def test_a_message_is_an_ask_about_the_record_with_the_persons_own_words(env):
    _, _, store = env
    made = say(env, "  What is this waiting on?  ")
    data = store.read().get("request", made).data
    assert data["task"] == "ask" and data["origin"] == "pm" and data["state"] == "queued"
    assert data["about"] == {"kind": "action", "id": ACTION["id"]} and data["note"] == "What is this waiting on?"


@pytest.mark.parametrize("kind", ["action", "question", "person", "project", "event"])
def test_every_kind_the_conversation_names_can_be_talked_about(env, kind):
    _, _, store = env
    found = next(iter(store.read().list(kind)), None)
    if found is None:
        pytest.skip(f"the fixtures have no {kind}")
    assert store.read().get("request", conversation.say(store, kind, found.id, "Tell me about it.")).data["about"] == {
        "kind": kind,
        "id": found.id,
    }


def test_a_record_that_isnt_there_a_kind_that_cant_be_talked_about_and_no_words_are_refused(env):
    _, _, store = env
    with pytest.raises(StoreError, match="no action"):
        conversation.say(store, "action", "ACT-9999", "Hello")
    with pytest.raises(StoreError, match="a page of its own"):
        conversation.say(store, "snapshot", "SNAP-1", "Hello")
    with pytest.raises(StoreError, match="Say something"):
        conversation.say(store, "action", ACTION["id"], "   ")


# ---- what the assistant is sent ----


def test_the_packet_has_the_record_and_the_message_and_the_record_can_be_quoted(env):
    ws, cfg, store = env
    made = say(env)
    built = packets.build(ws, store, cfg, made, NOW.date())
    text = built.task.request
    assert "# The record this conversation is about" in text and ACTION["id"] in text and ACTION["text"] in text
    assert text.rstrip().endswith("<question>\nWhat is this waiting on?\n</question>")
    assert "# Earlier in this conversation" not in text
    assert ACTION["text"] in built.raw_input or ACTION["text"] in text
    assert built.knowledge is not None and built.cites == "help"


def test_earlier_exchanges_come_word_for_word_when_recent_and_as_one_short_line_when_older(env):
    ws, cfg, store = env
    cfg.steward.conversation.recent_turns = 1
    cfg.steward.conversation.older_turn_chars = 30
    first = say(env, "Who asked for this to be done, and when did they ask?")
    second = say(env, "Is it blocking anything else?")
    with store.transaction() as tx:
        for request, said in ((first, "Nobody asked."), (second, "It blocks nothing.")):
            tx.create("answer", {"request": request, "text": said, "cites": []}, conversation._ASK)
    third = say(env, "Then should I drop it?")
    text = packets.build(ws, store, cfg, third, NOW.date()).task.request
    earlier = text.split("# Earlier in this conversation\n", 1)[1].split("<question>", 1)[0]
    assert "- You were asked earlier: Who asked for this to be done…" in earlier and "when did they ask" not in earlier
    assert "- Asked: Is it blocking anything else?\n  You answered: It blocks nothing." in earlier
    assert "Nobody asked." not in earlier, "an older exchange is only its question's short line"


def test_the_conversation_is_kept_on_the_record_oldest_first_and_other_records_have_their_own(env):
    _, _, store = env
    other = next(a for a in store.read().list("action") if a.id != ACTION["id"] and a.data["status"] == "open")
    a = say(env, "First")
    b = say(env, "Second")
    c = say(env, "Elsewhere", record=other.id)
    assert [r.id for r in conversation.turns(store.read(), "action", ACTION["id"])] == [a, b]
    assert [r.id for r in conversation.turns(store.read(), "action", other.id)] == [c]


def test_a_records_conversation_and_its_sources_parse_no_request_for_other_work(env, monkeypatch):
    import engine.storage.store as store_mod
    from engine import conversation_sources
    from engine.storage import WriteContext

    ws, cfg, store = env
    a = say(env, "First")
    b = say(env, "Second")
    with store.transaction() as tx:
        for _ in range(40):
            tx.create(
                "request",
                {
                    "task": "summarize",
                    "state": "done",
                    "created_at": NOW.isoformat(),
                    "origin": "schedule",
                    "waiting": "",
                },
                WriteContext(actor="engine", trust="trusted", op="test"),
            )
    parsed = []
    real = store_mod._stored

    def counted(row):
        record = real(row)
        if record.kind == "request" and record.data.get("task") != "ask":
            parsed.append(record.id)
        return record

    monkeypatch.setattr(store_mod, "_stored", counted)
    view = store.read()
    assert [r.id for r in conversation.turns(view, "action", ACTION["id"])] == [a, b]
    assert conversation.thread_turns(view, a) == []
    conversation_sources.drew_on(ws, store, cfg, "action", ACTION["id"])
    assert parsed == []  # none of the 40 requests for other work was read


# ---- the answer, with its changes inline ----


def test_an_answer_is_prose_that_cites_the_record_and_is_kept_on_the_record(app):
    c, store, worker = app
    reply("It waits on the printer.", [ACTION["text"]])
    made = c.post(f"/api/records/action/{ACTION['id']}/conversation", json={"message": "What is this waiting on?"})
    assert made.status_code == 200
    worker.run_pending()
    view = c.get(f"/api/records/action/{ACTION['id']}/conversation").json()
    (turn,) = view["turns"]
    assert turn["id"] == made.json()["id"] and turn["about"] == {"kind": "action", "id": ACTION["id"]}
    assert turn["answer"]["text"] == "It waits on the printer."
    assert turn["answer"]["cites"][0]["quote"] == ACTION["text"] and turn["ops"] == []
    assert turn["answer"]["cites"][0]["record"]["id"] == ACTION["id"], "the words are the to-do's own"
    assert store.read().list("run")[-1].data["knowledge"], "the run wrote its knowledge log"


def test_a_conversation_on_a_record_is_not_in_the_general_ask_list(app):
    c, _, worker = app
    reply("Fine.", [ACTION["text"]])
    c.post(f"/api/records/action/{ACTION['id']}/conversation", json={"message": "Hello?"})
    c.post("/api/ask", json={"question": "What is the weather?"})
    worker.run_pending()
    assert [a["question"] for a in c.get("/api/asks").json()] == ["What is the weather?"]


def test_changes_the_assistant_proposes_are_listed_with_the_answer_and_dropping_one_undoes_only_it(app):
    c, store, worker = app
    me = store.read().get("person", PEOPLE[0]["id"]).id
    ops = [
        {
            "op": "action.add",
            "text": "Confirm the print date",
            "owners": [me],
            "project": PROJECT["id"],
            "evidence": {"quote": "Please add: confirm the print date"},
        },
        {
            "op": "action.add",
            "text": "Check the proof",
            "owners": [me],
            "project": PROJECT["id"],
            "evidence": {"quote": "Please add: confirm the print date"},
        },
    ]
    reply("Added two to-dos.", [ACTION["text"]], *ops)
    c.post(
        f"/api/records/action/{ACTION['id']}/conversation",
        json={"message": "Please add: confirm the print date"},
    )
    worker.run_pending()
    (turn,) = c.get(f"/api/records/action/{ACTION['id']}/conversation").json()["turns"]
    assert [o["title"] for o in turn["ops"]] == ["Confirm the print date", "Check the proof"]
    assert {o["status"] for o in turn["ops"]} == {"applied"} and turn["reviewed"] is False
    first, second = turn["ops"]
    texts = lambda: {a.data["text"] for a in store.read().list("action")}  # noqa: E731
    assert {"Confirm the print date", "Check the proof"} <= texts()
    dropped = c.post(f"/api/changesets/{turn['changeset']}/undo", json={"ops": [second["index"]]})
    assert dropped.status_code == 200 and dropped.json()["restored"] == [second["index"]]
    assert "Check the proof" not in texts() and "Confirm the print date" in texts()
    (after,) = c.get(f"/api/records/action/{ACTION['id']}/conversation").json()["turns"]
    assert {o["index"]: o["status"] for o in after["ops"]} == {first["index"]: "applied", second["index"]: "undone"}
    assert [s.data["kind"] for s in store.read().list("signal")].count("undone") >= 1


def test_the_conversation_of_a_missing_record_or_an_unsupported_kind_is_not_found(app):
    c, _, _ = app
    assert c.get("/api/records/action/ACT-9999/conversation").status_code == 404
    assert c.get("/api/records/snapshot/SNAP-1/conversation").status_code == 404
    assert c.post("/api/records/action/ACT-9999/conversation", json={"message": "Hi"}).status_code == 409


# ---- estimated and held for the go ----


def test_a_message_is_estimated_and_waits_for_the_go_above_the_amount_to_confirm(env):
    ws, cfg, store = env
    use = cfg.ai.tiers["routine"].use
    cfg.ai.prices[use] = Price(input_per_million=500_000.0, output_per_million=500_000.0)
    cfg.ai.budgets.per_run_usd = 1_000_000.0
    cfg.ai.budgets.confirm_above_usd = 0.0
    seen = reply("Fine.", [ACTION["text"]])
    made = say(env)
    process(ws, store, cfg, Router(cfg, store, env={}), made, now=NOW)
    held = store.read().get("request", made).data
    assert (held["state"], held["approval"]) == ("needs_you", "required") and held["estimate_usd"] > 0
    assert seen == [], "nothing was sent before the go"


# ---- a question back, and Continue in a conversation ----


def _answer(store, request: str, text: str, *, asks: str | None = None, cites=()) -> None:
    with store.transaction() as tx:
        tx.create(
            "answer",
            {"request": request, "text": text, "cites": list(cites), **({"asks": asks} if asks else {})},
            conversation._ASK,
        )


def test_the_answer_op_keeps_what_it_asks_the_person_and_only_when_it_has_one(env):
    ws, cfg, store = env
    asking = {"op": "answer", "text": "Part of it.", "cites": [{"quote": ACTION["text"]}], "asks": " Which  printer? "}
    set_responder(lambda task: json.dumps({"summary": "Asked.", "ops": [asking]}))
    first = say(env)
    process(ws, store, cfg, Router(cfg, store, env={}), first, now=NOW)
    (kept,) = store.read().find("answer", {"request": first})
    assert kept.data["asks"] == "Which printer?"
    reply("Plain.", [ACTION["text"]])
    second = say(env, "And now?")
    process(ws, store, cfg, Router(cfg, store, env={}), second, now=NOW)
    (plain,) = store.read().find("answer", {"request": second})
    assert not plain.data.get("asks")


def test_a_reply_to_the_assistants_question_carries_the_exchange_into_the_next_packet(env):
    ws, cfg, store = env
    cfg.steward.conversation.recent_turns = 1
    cfg.steward.conversation.older_turn_chars = 20
    first = say(env, "Who should get the proof copies, and by which date?")
    _answer(store, first, "I can answer part of that.", asks="Which printer is it?")
    second = say(env, "The one on the second floor, please.")
    _answer(store, second, "Then it goes to them.")
    third = say(env, "Is there anything else open on the same list?")
    _answer(store, third, "Nothing.")
    fourth = say(env, "Anything due this week at all?")
    _answer(store, fourth, "No.")
    fifth = say(env, "Thanks.")
    text = packets.build(ws, store, cfg, fifth, NOW.date()).task.request
    earlier = text.split("# Earlier in this conversation\n", 1)[1].split("<question>", 1)[0]
    # recent_turns is 1, so the first two exchanges would be cut to a short line; the question back and its reply
    # stay whole.
    assert "- Asked: Who should get the proof copies, and by which date?" in earlier
    assert "  You asked them: Which printer is it?" in earlier
    assert "- Their reply to your question: The one on the second floor, please." in earlier
    # Another older exchange is still only its question's short line, and the latest one is whole.
    assert "- You were asked earlier: Is there anything e…" in earlier and "on the same list" not in earlier
    assert "- Asked: Anything due this week at all?\n  You answered: No." in earlier
    # When the message being answered is itself the reply, the packet says so beside the question.
    fifth_first = say(
        env, "Another thing?", record=next(a for a in store.read().list("action") if a.id != ACTION["id"]).id
    )
    _answer(store, fifth_first, "Part.", asks="Which one?")
    reply_to = say(env, "That one.", record=next(a for a in store.read().list("action") if a.id != ACTION["id"]).id)
    said = packets.build(ws, store, cfg, reply_to, NOW.date()).task.request
    assert "You asked them: Which one?" in said and "their reply to your last question" in said


def test_continuing_a_quick_ask_carries_the_question_and_its_permitted_context_and_starts_no_request(env):
    ws, cfg, store = env
    words = "Fictional minutes: the printer is booked for the twelfth."
    other = "Fictional note from elsewhere: nothing to do with this."
    import hashlib

    from engine.storage import WriteContext

    def saved(text: str) -> str:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        ws.sources_dir.mkdir(parents=True, exist_ok=True)
        (ws.sources_dir / f"{digest}.txt").write_text(text, encoding="utf-8")
        with store.transaction() as tx:
            return tx.create(
                "source",
                {
                    "received_at": "2026-10-01T09:00:00+00:00",
                    "kind": "watched:mailbox",
                    "title": text[:30],
                    "content_hash": digest,
                    "trust": "untrusted",
                    "projects": [],
                    "sensitivity": "internal",
                },
                WriteContext("watcher", "untrusted", "test.saved"),
            ).id

    read, unread = saved(words), saved(other)
    with store.transaction() as tx:
        made = tx.create(
            "request",
            {
                "task": "ask",
                "note": "When is the printer booked?",
                "origin": "pm",
                "state": "done",
                "created_at": NOW.isoformat(),
                "opened_from": {"kind": "action", "id": ACTION["id"]},
                "pointed": {"read": [{"source": read}], "unread": []},
                "dismissed": True,
            },
            conversation._ASK,
        ).id
    _answer(store, made, "It is booked.", asks="For which team?", cites=[{"quote": words, "source": read}])
    before = len(store.read().list("request"))
    placed = conversation.continue_ask(ws, store, cfg, made)
    assert placed == ("action", ACTION["id"])
    assert len(store.read().list("request")) == before, "continuing makes no request"
    assert store.read().list("run") == [], "and prices and runs nothing"
    first = store.read().get("request", made)
    assert first.data["about"] == {"kind": "action", "id": ACTION["id"]} and first.data["carries"] == [read]
    assert conversation.turns(store.read(), "action", ACTION["id"])[0].id == made
    assert conversation.continue_ask(ws, store, cfg, made) == placed and len(store.read().list("request")) == before
    # The person's reply is the next message: it holds the question, the answer, what it asked and the saved input.
    reply_id = say(env, "For the design team.")
    text = packets.build(ws, store, cfg, reply_id, NOW.date()).task.request
    assert "You asked them: For which team?" in text and words in text and other not in text
    assert unread not in (first.data["carries"])


def test_without_a_record_a_continued_ask_becomes_a_thread_and_each_reply_names_the_first(app_in_a_workspace):
    c, ws, cfg, store, here, there = app_in_a_workspace
    first = c.post("/api/ask", json={"question": "What is booked?", "side": here}).json()["id"]
    _answer(store, first, "Something is.", asks="Which one?")
    before = len(store.read().list("request"))
    got = c.post(f"/api/asks/{first}/continue")
    assert got.status_code == 200 and got.json() == {"about": None, "thread": first}
    assert len(store.read().list("request")) == before, "continuing made no request"
    # The reply is the next ask of the thread, and stays on the first ask's side whatever the screen says.
    second = c.post("/api/ask", json={"question": "The first one.", "thread": first, "side": there}).json()["id"]
    assert store.read().get("request", second).data["thread"] == first
    assert store.read().get("request", second).data["side"] == here
    rows = c.get("/api/asks").json()
    assert [r["id"] for r in rows] == [first], "the thread is one row"
    assert rows[0]["thread"] == first and [f["id"] for f in rows[0]["follow_ups"]] == [second]
    assert c.post("/api/ask", json={"question": "Nope.", "thread": second}).status_code == 404
    assert c.post("/api/asks/REQ-none/continue").status_code == 404


@pytest.mark.parametrize("read_both", [False, True])
def test_a_threads_next_packet_holds_the_question_back_and_nothing_from_another_side(app_in_a_workspace, read_both):
    import hashlib

    from engine.storage import WriteContext

    c, ws, cfg, store, here, there = app_in_a_workspace

    def saved(text: str, project: str) -> str:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        ws.sources_dir.mkdir(parents=True, exist_ok=True)
        (ws.sources_dir / f"{digest}.txt").write_text(text, encoding="utf-8")
        with store.transaction() as tx:
            return tx.create(
                "source",
                {
                    "received_at": "2026-10-01T09:00:00+00:00",
                    "kind": "watched:mailbox",
                    "title": text[:30],
                    "content_hash": digest,
                    "trust": "untrusted",
                    "projects": [project],
                    "sensitivity": "internal",
                },
                WriteContext("watcher", "untrusted", "test.saved"),
            ).id

    mine = saved("Fictional words from this side only.", here)
    theirs = saved("Fictional words from the other side only.", there)
    first = c.post("/api/ask", json={"question": "What is booked?", "side": here}).json()["id"]
    with store.transaction() as tx:
        cur = tx.get("request", first)
        tx.update(
            "request",
            first,
            {
                "state": "done",
                "pointed": {"read": [{"source": i} for i in ([mine, theirs] if read_both else [mine])], "unread": []},
                "provenance": {"sides": [here], "level": "internal", "unknown": False, "bound": True},
            },
            WriteContext("pm", "trusted", "ui"),
            read_version=cur.version,
        )
    _answer(store, first, "Something is.", asks="Which one?")
    assert c.post(f"/api/asks/{first}/continue").status_code == 200
    assert store.read().get("request", first).data["carries"] == [mine], "the other side's input is never carried"
    second = c.post("/api/ask", json={"question": "The first one.", "thread": first}).json()["id"]
    text = packets.build(ws, store, cfg, second, NOW.date()).task.request
    # What an ask that read the other side's input answered and asked back may hold that side's words (S-2562).
    assert ("You asked them: Which one?" in text) is not read_both
    assert ("Something is." in text) is not read_both and "What is booked?" in text
    assert "Fictional words from this side only." in text and "from the other side only" not in text
