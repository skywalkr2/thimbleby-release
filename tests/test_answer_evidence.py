"""An answer that points at evidence is judged with it, or kept open with what couldn't be read named (design 6.8, 6.25;
S-0936). The run judging a written answer reads the saved links and files the answer's own words name, within Ask's
bound, on the question's side and the request's permissions, nothing fetched. It may close the question citing one; a
reference that wasn't read, or a reply that leans on material the run wasn't given, keeps the question open and is named
where the person sees the outcome."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pytest
import time_machine
from fastapi.testclient import TestClient
from pydantic import ValidationError

from engine import answer_effect, intake, open_items, pointed_parts, sides, today_queue
from engine import packet as packets
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.dispatcher import process
from engine.open_items import open_questions
from engine.storage import Store, WriteContext
from engine.today_queue import queue
from engine.workspace import init_workspace
from tests.conftest import DEMO_A, without_first_go
from tests.test_pointed_parts import NAME, SITE, save_source, saved_mail

NOW = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)
TODAY = date(2026, 10, 20)
PAGE = f"{SITE}/pages/ticket-comment"
GONE = f"{SITE}/pages/never-saved"
PERSON = WriteContext(actor="pm", trust="trusted", op="test.answer_evidence")
TITLE = "Which day does the print run start?"
POINTER = "See my comment on the ticket"


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_A, git=False)
    without_first_go(ws.config_dir)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    here, there = sides.side_ids(store.read(), cfg)[:2]
    yield ws, cfg, store, here, there
    store.close()
    set_responder(None)


@pytest.fixture
def app(tmp_path):
    from api.app import create_app

    ws = init_workspace(tmp_path / "ws", template=DEMO_A, git=False)
    without_first_go(ws.config_dir)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    application = create_app(ws, cfg, "t", start_worker=False)
    store = application.state.store
    here, there = sides.side_ids(store.read(), cfg)[:2]
    yield TestClient(application, headers={"Authorization": "Bearer t"}), ws, cfg, store, here, there
    set_responder(None)


def ask(env, side=None, **more) -> str:
    """A question to the person, on a side's project."""
    _, cfg, store, here, _ = env
    with store.transaction() as tx:
        return tx.create(
            "question",
            {"to": cfg.workspace.user.person, "title": TITLE, "projects": [side or here], **more},
            PERSON,
        ).id


def answer(env, qid: str, words: str) -> str:
    """The person answers, as the Answer route does: the words are stored and handed in as a note about the question."""
    ws, cfg, store, _, _ = env
    with store.transaction() as tx:
        cur = tx.get("question", qid)
        tx.update("question", qid, {"status": "answered", "answer": words}, PERSON, read_version=cur.version)
    return intake.note_as_input(ws, store, cfg, item=("question", qid), text=words, route="answered", now=NOW)


def run(env, request: str, ops: list[dict], seen: list | None = None):
    ws, cfg, store, _, _ = env

    def respond(task):
        if seen is not None:
            seen.append(task)
        return json.dumps({"summary": "Looked at what the answer points at.", "ops": ops})

    set_responder(respond)
    return process(ws, store, cfg, Router(cfg, store, env={}), request, now=NOW)


def request_of(store, request: str) -> dict:
    return store.read().get("request", request).data


def question_of(store, qid: str) -> dict:
    return store.read().get("question", qid).data


def packet_of(env, request: str):
    return packets.build(env[0], env[2], env[1], request, TODAY)


def done(qid: str, quote: str, answer_words: str = "Monday the 3rd.") -> dict:
    return {"op": "question.done", "id": qid, "answer": answer_words, "evidence": {"quote": quote}}


def keep_open(qid: str, *words: str) -> dict:
    return {"op": "question.keep_open", "id": qid, "unread": list(words)}


def redone(store, request: str):
    return next((r for r in store.read().list("request") if r.data.get("returned_from") == request), None)


# ---- reading what the answer points at ----


def test_an_answer_that_names_a_saved_link_reads_it_on_the_first_run_and_on_the_redone_run(env):
    ws, cfg, store, here, _ = env
    source = save_source(env, "Print run starts Monday the 3rd.", kind="watched:folder", project=here, url=PAGE)
    qid = ask(env)
    request = answer(env, qid, f"It is written up at {PAGE}")
    packet = packet_of(env, request)
    assert "Print run starts Monday the 3rd." in packet.task.request
    assert f'source="{source}"' in packet.task.request
    assert packet.pointed is not None and [r.source for r in packet.pointed.read] == [source]
    # the run that returned nothing is redone with the line that tells it so; that line names no link, the answer does
    run(env, request, [])
    again = redone(store, request)
    assert again is not None and again.data["note"] == answer_effect.RETURN_LINE.format(title=f"“{TITLE}”")
    text = packet_of(env, again.id).task.request
    assert "Print run starts Monday the 3rd." in text and f'source="{source}"' in text


def test_an_answer_that_names_a_saved_file_reads_that_file(env):
    _, _, _, here, _ = env
    saved_mail(env, attachments={NAME: "Words only the saved file holds."}, project=here)
    qid = ask(env)
    request = answer(env, qid, f"The date is in {NAME}")
    text = packet_of(env, request).task.request
    assert "Words only the saved file holds." in text and f'file="{NAME}"' in text


def test_a_page_on_another_side_is_never_matched_counted_or_named_beyond_could_not_be_read(env):
    _, _, store, here, there = env
    save_source(env, "Words that belong to the other side.", kind="watched:folder", project=there, url=PAGE)
    qid = ask(env)
    request = answer(env, qid, f"It is written up at {PAGE}")
    packet = packet_of(env, request)
    assert "Words that belong to the other side." not in packet.task.request + packet.task.stable
    assert not packet.pointed.read
    assert [(u.words, u.reason) for u in packet.pointed.unread] == [(PAGE, pointed_parts.UNREADABLE)]
    # exactly the record a link that was never saved makes
    never = answer(env, ask(env), f"It is written up at {PAGE}")
    assert packet_of(env, never).pointed.as_record() == packet.pointed.as_record()
    # and the same page asked about on the side it belongs to is read
    elsewhere = answer(env, ask(env, side=there), f"It is written up at {PAGE}")
    assert "Words that belong to the other side." in packet_of(env, elsewhere).task.request


def test_the_number_of_parts_read_for_an_answer_stays_within_the_ask_bound(env):
    _, cfg, store, here, _ = env
    cfg.steward.conversation.pointed_parts = 1
    for n in range(2):
        save_source(env, f"Words of page {n}.", kind="watched:folder", project=here, url=f"{SITE}/p/{n}")
    request = answer(env, ask(env), f"See {SITE}/p/0 and {SITE}/p/1")
    found = packet_of(env, request).pointed
    assert len(found.read) == 1 and [(u.words, u.reason) for u in found.unread] == [(f"{SITE}/p/1", "limit")]


def test_an_answer_that_names_nothing_reads_nothing_and_a_link_in_a_pasted_item_is_not_followed(env):
    _, _, store, here, _ = env
    save_source(env, "Words of a saved page.", kind="watched:folder", project=here, url=PAGE)
    plain = answer(env, ask(env), "Monday the 3rd.")
    assert not packet_of(env, plain).pointed.any
    # an item the person only handed in is not an answer: its links are not followed
    handed = intake.hand_in(env[0], store, note="File this.", pasted=f"A message about {PAGE}", cfg=env[1])
    assert not packet_of(env, handed.request).pointed.any


# ---- closing from evidence ----


def test_a_run_closes_the_question_citing_the_saved_page_and_the_fact_names_that_saved_input(env):
    _, _, store, here, _ = env
    source = save_source(env, "Print run starts Monday the 3rd.", kind="watched:folder", project=here, url=PAGE)
    qid = ask(env)
    request = answer(env, qid, f"It is written up at {PAGE}")
    assert run(env, request, [done(qid, "Print run starts Monday the 3rd.")]) is not None
    closed = question_of(store, qid)
    assert closed["status"] == "answered" and closed["answer"] == "Monday the 3rd."
    (fact,) = [f for f in store.read().list("fact") if "Monday the 3rd." in f.data["text"]]
    assert fact.data["source"] == source and fact.data["evidence"]["source"] == source
    assert fact.data["evidence"]["quote"] == "Print run starts Monday the 3rd."
    assert redone(store, request) is None


def test_a_run_closes_the_question_citing_the_saved_file(env):
    _, _, store, here, _ = env
    source = saved_mail(env, attachments={NAME: "The print run starts Monday the 3rd."}, project=here)
    qid = ask(env)
    request = answer(env, qid, f"The date is in {NAME}")
    run(env, request, [done(qid, "The print run starts Monday the 3rd.")])
    assert question_of(store, qid)["status"] == "answered"
    (fact,) = [f for f in store.read().list("fact") if "Monday the 3rd." in f.data["text"]]
    assert fact.data["source"] == source


def test_a_quote_that_is_in_neither_the_answer_nor_a_part_read_is_refused_and_nothing_is_closed(env):
    _, _, store, here, _ = env
    save_source(env, "Print run starts Monday the 3rd.", kind="watched:folder", project=here, url=PAGE)
    qid = ask(env)
    request = answer(env, qid, f"It is written up at {PAGE}")
    run(env, request, [done(qid, "Print run starts on the 9th.")])
    assert not [f for f in store.read().list("fact") if "Monday the 3rd." in f.data["text"]]
    # the run changed nothing, so it is redone once with the line that tells it so; the question waits for that run
    assert redone(store, request) is not None


def test_a_close_resting_on_a_part_from_outside_keeps_the_trust_rule_for_outside_content(env):
    _, _, store, here, _ = env
    save_source(env, "Print run starts Monday the 3rd.", kind="watched:folder", project=here, url=PAGE)
    qid = ask(env)
    request = answer(env, qid, f"It is written up at {PAGE}")
    packet = packet_of(env, request)
    assert packet.untrusted_material  # a page that is outside content marks the run untrusted
    run(env, request, [done(qid, "Print run starts Monday the 3rd.")])
    (fact,) = [f for f in store.read().list("fact") if "Monday the 3rd." in f.data["text"]]
    assert fact.data["trust"] == "untrusted"
    ran = store.read().list("changeset")[-1].data
    assert ran["trust"] == "untrusted" and [o["status"] for o in ran["ops"]] == ["applied"]
    assert request_of(store, request)["state"] == "review"  # it is the person's to look over, as outside content is
    # the answer's own words alone are the person's, so the same close from them is trusted
    own = answer(env, ask(env), "The print run starts Monday the 3rd.")
    qid2 = request_of(store, own)["about"]["id"]
    run(env, own, [done(qid2, "The print run starts Monday the 3rd.")])
    assert store.read().list("changeset")[-1].data["trust"] == "trusted"


# ---- a reference not read keeps the question open ----


def test_a_link_that_wasnt_read_keeps_the_question_open_whatever_else_the_answer_says(env):
    _, _, store, _, _ = env
    qid = ask(env)
    words = f"Monday the 3rd, see {GONE} for the rest"
    request = answer(env, qid, words)
    seen: list = []
    run(env, request, [done(qid, "Monday the 3rd")], seen)
    reopened = question_of(store, qid)
    assert reopened["status"] == "open" and reopened["answer"] is None
    # nothing was redone and no silent stop was made: the references are what the person is told
    assert redone(store, request) is None and request_of(store, request)["state"] != "needs_you"
    assert not [x for x in queue(env[0], store, env[1], NOW) if x.kind == "no_effect"]
    assert request_of(store, request)["pointed"]["unread"] == [{"words": GONE, "reason": "unreadable"}]
    # the run was told which part couldn't be read, as written, on its return round
    assert any("couldn't be read here" in t.request and GONE in t.request for t in seen[1:])
    assert not [f for f in store.read().list("fact") if "Monday the 3rd" in f.data["text"]]


def test_a_link_that_wasnt_read_also_keeps_it_open_when_the_run_does_other_work(env):
    _, _, store, _, _ = env
    qid = ask(env)
    request = answer(env, qid, f"Monday the 3rd, see {GONE}")
    note = {"op": "note", "text": "The print run date came in an answer.", "evidence": {"quote": "Monday the 3rd"}}
    run(env, request, [note, done(qid, "Monday the 3rd")])
    assert question_of(store, qid)["status"] == "open" and question_of(store, qid)["answer"] is None
    assert redone(store, request) is None


def test_a_read_page_beside_an_unread_one_still_leaves_the_question_open(env):
    _, _, store, here, _ = env
    save_source(env, "Print run starts Monday the 3rd.", kind="watched:folder", project=here, url=PAGE)
    qid = ask(env)
    request = answer(env, qid, f"See {PAGE} and {GONE}")
    run(env, request, [done(qid, "Print run starts Monday the 3rd.")])
    assert question_of(store, qid)["status"] == "open"
    assert [u["words"] for u in request_of(store, request)["pointed"]["unread"]] == [GONE]


def test_a_page_that_is_on_another_side_is_named_only_as_could_not_be_read_here(env):
    _, _, store, _, there = env
    save_source(env, "Words that belong to the other side.", kind="watched:folder", project=there, url=PAGE)
    qid = ask(env)
    request = answer(env, qid, f"Monday the 3rd, see {PAGE}")
    run(env, request, [done(qid, "Monday the 3rd")])
    kept = request_of(store, request)["pointed"]
    assert kept["read"] == [] and kept["unread"] == [{"words": PAGE, "reason": "unreadable"}]
    assert question_of(store, qid)["status"] == "open"


# ---- a free-text pointer ----


def test_a_reply_that_leans_on_material_it_names_no_link_for_keeps_the_question_open_with_those_words_named(env):
    _, _, store, _, _ = env
    qid = ask(env)
    request = answer(env, qid, POINTER)
    run(env, request, [keep_open(qid, POINTER)])
    reopened = question_of(store, qid)
    assert reopened["status"] == "open" and reopened["answer"] is None
    assert request_of(store, request)["pointed"] == {"read": [], "unread": [{"words": POINTER, "reason": "unreadable"}]}
    assert redone(store, request) is None
    assert not [x for x in queue(env[0], store, env[1], NOW) if x.kind == "no_effect"]
    assert not [f for f in store.read().list("fact") if "Which day" in f.data["text"]]


def test_an_answer_that_settles_nothing_reopens_the_assistants_question_without_waiting(env):
    """The answer being judged put the state and the answer on the question, so opening it again, reworded or with
    what couldn't be read, is not a change to something the person set. A title they typed themselves still asks."""
    from engine.storage import WriteContext

    _, cfg, store, here, _ = env

    def asked() -> str:
        made = WriteContext(actor="ai:stub", trust="untrusted", op="question.add")
        with store.transaction() as tx:
            return tx.create("question", {"to": cfg.workspace.user.person, "title": TITLE, "projects": [here]}, made).id

    def reword(qid: str) -> dict:
        return {"op": "question.update", "id": qid, "title": "Which day, the 3rd or the 10th?"}

    qid = asked()
    run(env, answer(env, qid, "Yes please"), [reword(qid)])
    found = question_of(store, qid)
    assert (found["status"], found["title"]) == ("open", "Which day, the 3rd or the 10th?")

    qid = asked()
    run(env, answer(env, qid, POINTER), [keep_open(qid, POINTER)])
    assert question_of(store, qid)["status"] == "open"

    qid = asked()
    with store.transaction() as tx:
        cur = tx.get("question", qid)
        tx.update("question", qid, {"title": "My own words?"}, PERSON, read_version=cur.version)
    run(env, answer(env, qid, "Yes please"), [reword(qid)])
    assert question_of(store, qid)["title"] == "My own words?"


def test_the_free_text_pointer_joins_the_references_that_were_not_read_without_repeating_one(env):
    _, _, store, _, _ = env
    qid = ask(env)
    words = f"{POINTER} and {GONE}"
    request = answer(env, qid, words)
    run(env, request, [keep_open(qid, POINTER, POINTER.upper().replace("SEE", "See"), GONE)])
    assert [u["words"] for u in request_of(store, request)["pointed"]["unread"]] == [GONE, POINTER]


def test_a_complete_answer_that_mentions_the_ticket_in_passing_closes_on_its_own_words(env):
    _, _, store, _, _ = env
    qid = ask(env)
    request = answer(env, qid, "Monday the 3rd, as the ticket says too.")
    run(env, request, [done(qid, "Monday the 3rd")])
    assert question_of(store, qid)["status"] == "answered"
    assert not request_of(store, request).get("pointed")


def test_keep_open_is_refused_for_words_that_are_not_in_the_answer(env):
    _, _, store, _, _ = env
    qid = ask(env)
    request = answer(env, qid, POINTER)
    run(env, request, [keep_open(qid, "See the notes in the shared folder")])
    assert not request_of(store, request).get("pointed")
    assert redone(store, request) is not None  # nothing was recorded, so the run is redone once, as for any empty run


def test_keep_open_is_refused_on_any_question_but_the_one_being_judged(env):
    _, _, store, _, _ = env
    judged, other = ask(env), ask(env, title="Which colour is the cover?")
    request = answer(env, judged, POINTER)
    run(env, request, [keep_open(other, POINTER)])
    assert not request_of(store, request).get("pointed")
    assert question_of(store, other)["status"] == "open"


def test_keep_open_is_refused_from_any_run_that_is_not_judging_an_answer(env):
    ws, cfg, store, here, _ = env
    qid = ask(env)
    source = save_source(env, POINTER, kind="watched:folder", project=here)
    with store.transaction() as tx:
        request = tx.create(
            "request",
            {
                "task": "notes",
                "source": source,
                "origin": "input",
                "state": "queued",
                "waiting": "With the assistant",
                "created_at": NOW.isoformat(),
            },
            PERSON,
        ).id
    run(env, request, [keep_open(qid, POINTER)])
    assert not request_of(store, request).get("pointed")
    # nor a person's note that is not an answer
    other = intake.note_as_input(
        ws, store, cfg, item=("question", qid), text=POINTER, route="change_requested", now=NOW
    )
    run(env, other, [keep_open(qid, POINTER)])
    assert not request_of(store, other).get("pointed")


def test_keep_open_carries_no_power_to_close_reword_or_read(env):
    from engine.ops import TIERS, QuestionKeepOpenOp

    with pytest.raises(ValidationError):
        QuestionKeepOpenOp.model_validate({"op": "question.keep_open", "id": "Q-1", "unread": ["x"], "answer": "y"})
    for extra in ({"title": "A new title"}, {"text": "More"}, {"to": "PER-1"}, {"status": "answered"}, {"url": PAGE}):
        with pytest.raises(ValidationError):
            QuestionKeepOpenOp.model_validate({"op": "question.keep_open", "id": "Q-1", "unread": ["x"], **extra})
    for bad in ([], [""], ["  "], ["x" * 301]):
        with pytest.raises(ValidationError):
            QuestionKeepOpenOp.model_validate({"op": "question.keep_open", "id": "Q-1", "unread": bad})
    assert TIERS["question.keep_open"] == "data"


def test_keep_open_and_a_close_of_the_same_question_in_one_change_close_nothing(env):
    _, _, store, _, _ = env
    qid = ask(env)
    request = answer(env, qid, f"Monday the 3rd, {POINTER}")
    run(env, request, [done(qid, "Monday the 3rd"), keep_open(qid, POINTER)])
    assert question_of(store, qid)["status"] == "open" and question_of(store, qid)["answer"] is None
    assert [u["words"] for u in request_of(store, request)["pointed"]["unread"]] == [POINTER]
    assert not [f for f in store.read().list("fact") if "Monday the 3rd" in f.data["text"]]


def test_taking_keep_open_back_takes_the_named_words_back_and_changes_nothing_else(env):
    from engine.applier import undo

    _, _, store, _, _ = env
    qid = ask(env)
    request = answer(env, qid, POINTER)
    cs = run(env, request, [keep_open(qid, POINTER)])
    assert request_of(store, request)["pointed"]["unread"]
    undo(store, cs)
    assert not (request_of(store, request).get("pointed") or {}).get("unread")
    assert question_of(store, qid)["status"] == "open"


# ---- shown where the person sees the outcome ----


def test_the_questions_list_names_what_couldnt_be_read_beside_the_reopened_question(env):
    ws, cfg, store, here, _ = env
    qid = ask(env)
    request = answer(env, qid, f"{POINTER} and {GONE}")
    run(env, request, [keep_open(qid, POINTER)])
    (row,) = [q for q in open_questions(store, cfg, TODAY) if q.id == qid]
    assert row.state == "yours"
    assert [(u["words"], u["reason"]) for u in row.pointed["unread"]] == [
        (GONE, "unreadable"),
        (POINTER, "unreadable"),
    ]
    assert row.pointed["project"] is None or isinstance(row.pointed["project"], str)


def test_a_question_nobody_answered_or_one_answered_again_shows_nothing_left_over(env):
    from engine import answer_pointed

    ws, cfg, store, here, _ = env
    qid = ask(env)
    request = answer(env, qid, POINTER)
    run(env, request, [keep_open(qid, POINTER)])
    assert answer_pointed.shown(store, cfg, [qid])
    fresh = ask(env, title="Another question?")
    assert answer_pointed.shown(store, cfg, [fresh]) == {}
    # a newer answer that read everything shows nothing, even though the old run still names its gap
    second = answer(env, qid, "Monday the 3rd.")
    run(env, second, [done(qid, "Monday the 3rd.")])
    assert answer_pointed.shown(store, cfg, [qid]) == {}
    # and the question being open again with the older run's gap is not shown once the person answers anew
    third = ask(env, title="A third question?")
    run(env, answer(env, third, POINTER), [keep_open(third, POINTER)])
    again = answer(env, third, "Tuesday the 4th.")
    assert request_of(store, again)["state"] == "queued"
    assert answer_pointed.shown(store, cfg, [third]) == {}
    # nor once a newer answer that settled nothing reopens or rewords it: only the newest judged answer counts
    fourth = ask(env, title="A fourth question?")
    run(env, answer(env, fourth, POINTER), [keep_open(fourth, POINTER)])
    reworded = answer(env, fourth, "Either day.")
    run(env, reworded, [{"op": "question.update", "id": fourth, "title": "Which day, Monday or Tuesday?"}])
    assert question_of(store, fourth)["status"] == "open" and answer_pointed.shown(store, cfg, [fourth]) == {}
    fifth = ask(env, title="A fifth question?")
    run(env, answer(env, fifth, POINTER), [keep_open(fifth, POINTER)])
    note = {"op": "note", "text": "A day came up.", "evidence": {"quote": "Some day"}}
    run(env, answer(env, fifth, "Some day soon."), [note])
    assert question_of(store, fifth)["status"] == "open" and answer_pointed.shown(store, cfg, [fifth]) == {}


def test_the_api_names_the_unread_references_for_the_questions_list_and_for_todays_question_card(app):
    client, ws, cfg, store, here, _ = app
    env = (ws, cfg, store, here, None)
    qid = ask(env)
    request = answer(env, qid, f"{POINTER}, and {GONE}")
    run(env, request, [keep_open(qid, POINTER)])
    items = client.get("/api/open-items").json()
    row = next(q for q in items["questions"] if q["id"] == qid)
    assert [(u["words"], u["reason"]) for u in row["pointed"]["unread"]] == [
        (GONE, "unreadable"),
        (POINTER, "unreadable"),
    ]
    followups = client.get("/api/followups").json()
    card = next(q for s in followups for q in s["questions"] if q["id"] == qid)
    assert [u["words"] for u in card["pointed"]["unread"]] == [GONE, POINTER]
    # a question with nothing to name carries nothing
    other = ask(env, title="Nothing was pointed at here?")
    row = next(q for q in client.get("/api/open-items").json()["questions"] if q["id"] == other)
    assert row["pointed"] is None


GOLDEN_CASES = [
    "answer-pointing-at-ticket-comment-keeps-the-question-open",
    "answer-that-waits-for-a-parcel-puts-the-question-off",
    "complete-answer-mentioning-the-ticket-in-passing-closes",
    "answer-naming-a-saved-file-closes-citing-the-file",
    "answer-naming-a-link-that-was-not-saved-keeps-the-question-open",
]


def test_the_golden_set_cases_of_this_story_pass_on_their_scripted_answers():
    from pathlib import Path

    from engine import evaluate

    demo = Path(__file__).resolve().parent / "workspaces" / "made-up-a"
    report = evaluate.evaluate(demo, stub=True, runs=1, only=GOLDEN_CASES)
    assert sorted(r.case for r in report.results) == sorted(GOLDEN_CASES)
    assert all(r.passed for r in report.results), [(r.case, r.missing, r.forbidden) for r in report.results]


class _Stopped(Exception):
    """The process stopping right after the run's change was kept."""


@pytest.mark.parametrize("unread", [True, False], ids=["a-link-not-read", "changed-something-else"])
def test_a_stop_right_after_the_change_is_kept_still_leaves_the_question_open(env, monkeypatch, unread):
    from engine.worker import requeue_interrupted

    _, _, store, _, _ = env
    qid = ask(env)
    request = answer(env, qid, f"Monday the 3rd, see {GONE}" if unread else "Monday the 3rd")
    note = {"op": "note", "text": "The print run date came in an answer.", "evidence": {"quote": "Monday the 3rd"}}

    def stop(*_args, **_kwargs):
        raise _Stopped

    monkeypatch.setattr(answer_effect, "after_run", stop)
    with pytest.raises(_Stopped):
        run(env, request, [done(qid, "Monday the 3rd")] if unread else [note])
    requeue_interrupted(store)
    reopened = question_of(store, qid)
    assert reopened["status"] == "open" and reopened["answer"] is None
    assert request_of(store, request)["state"] == "review"
    if unread:
        assert request_of(store, request)["pointed"]["unread"] == [{"words": GONE, "reason": "unreadable"}]


# ---- an answer that waits for something (S-3183) ----

PARCEL = "The parcel hasn't come yet, so I can't say"


def wait_for(qid: str, words: str = "The parcel hasn't come yet") -> dict:
    return {"op": "question.keep_open", "id": qid, "waits_for": words}


def note_on(env, todo: str, words: str) -> str:
    return intake.note_as_input(
        env[0], env[2], env[1], item=("action", todo), text=words, route="notes_edited", now=NOW
    )


def test_an_answer_that_says_what_it_waits_for_puts_the_question_off_until_when_is_said(env):
    ws, cfg, store, _, _ = env
    days = timedelta(days=cfg.steward.attention.answer_waits_days)
    with time_machine.travel(NOW, tick=True):
        qid = ask(env)
        run(env, answer(env, qid, PARCEL), [wait_for(qid)])
        found = question_of(store, qid)
        assert (found["status"], found.get("answer"), found.get("kept_open_by")) == ("open", None, None)
        held = found["held_for"]
        until = (TODAY + days).isoformat()
        assert (held["on"], held["words"], held["waits"]) == (until, "The parcel hasn't come yet", True)
        assert not any(line.question == qid for line in today_queue.queue(ws, store, cfg, NOW))
        row = next(q for q in open_items.open_questions(store, cfg, TODAY) if q.id == qid)
        assert (row.state, row.held_until) == ("later", until)
        # Nothing told of it: it is asked again on that day.
        assert any(line.question == qid for line in today_queue.queue(ws, store, cfg, NOW + days))


def test_news_of_the_to_do_a_waiting_question_is_about_brings_it_back_and_other_news_doesnt(env):
    _, cfg, store, here, _ = env
    words = "It has to be done by December 20"
    with time_machine.travel(NOW, tick=True):
        with store.transaction() as tx:
            lamp, desk = (
                tx.create(
                    "action",
                    {"text": t, "status": "open", "owners": [{"person": cfg.workspace.user.person}], "project": here},
                    PERSON,
                ).id
                for t in ("Hang the lamp", "Sand the desk")
            )
        qid = ask(env, would_change={"what": "field", "record": lamp, "field": "due"})
        run(env, answer(env, qid, PARCEL), [wait_for(qid)])
        for todo, back in ((desk, False), (lamp, True)):
            due = {"op": "action.move", "id": todo, "due": "2026-12-20", "evidence": {"quote": words}}
            run(env, note_on(env, todo, words), [due])
            assert store.read().get("action", todo).data["due"] == "2026-12-20"
            assert (question_of(store, qid).get("held_for") is None) is back, todo
        assert question_of(store, qid)["status"] == "open"


def test_a_new_message_in_the_same_conversation_brings_a_waiting_question_back(tmp_path):
    from tests.test_answers_to_my_mail import Box

    box = Box(tmp_path)
    me = box.cfg.workspace.user.person
    box.puts("inbox", "p1", "shop@example.com", "Your lamp", "Which door should the lamp go to?", 30)
    box.read("inbox")
    first = next(s.id for s in box.store.read().list("source") if (s.data.get("watched") or {}).get("key") == "p1")
    held = {"on": "2099-01-01", "since": "2026-01-01", "words": "The parcel hasn't come yet", "waits": True}
    with box.store.transaction() as tx:
        fields = {
            "to": me,
            "title": "Did the lamp arrive whole?",
            "kind": "question",
            "status": "open",
            "source": first,
        }
        qid = tx.create("question", {**fields, "held_for": held}, PERSON).id
    box.puts("inbox", "x1", "hall@example.com", "The hall", "The hall is free in May.", 5)
    box.read("inbox")
    assert question_of(box.store, qid)["held_for"]["waits"]
    box.puts("inbox", "p2", "shop@example.com", "Your lamp", "It is at your door.", 4, references=["<p1@example.com>"])
    box.read("inbox")
    assert question_of(box.store, qid).get("held_for") is None
    box.store.close()


def test_words_that_arent_in_the_answer_put_nothing_off(env):
    _, _, store, _, _ = env
    qid = ask(env)
    run(env, answer(env, qid, PARCEL), [wait_for(qid, "until the spring")])
    assert question_of(store, qid).get("held_for") is None


def test_a_question_to_somebody_else_is_never_put_off_by_an_answer_that_waits(env):
    _, cfg, store, _, _ = env
    someone = next(p.id for p in store.read().list("person") if p.id != cfg.workspace.user.person)
    qid = ask(env, to=someone, sent_at=NOW.isoformat())
    run(env, answer(env, qid, PARCEL), [wait_for(qid)])
    assert question_of(store, qid).get("held_for") is None
