"""Intake replays from the reference lessons (S-1038 review): an input that settles an open question, a negative replay
for an ending read from an update, a pasted exchange between two people, a mixed summary and an unreadable standard.
Each starts from the person's own hand-in and is scored on the records as they end up. Names, ids and words come from
the fixtures. Where the behaviour is the assistant's judgment the stand-in answers from a script: the test proves what
the core gives the assistant (the open items, the speakers, the marks) and what it refuses, never the script's answer
as if it were a model's."""

from __future__ import annotations

import json

import pytest

from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.dispatcher import process
from engine.intake import hand_in, own_words_in
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records
from tests.test_corrections import pm_of
from tests.test_endings_need_delivery import NOW, data, someone_elses


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()
    set_responder(None)


QUESTIONS = fixture_records(DEMO_B, "question")
ACTIONS = fixture_records(DEMO_B, "action")


def turn(env, answers, *, pasted):
    """Hand `pasted` in; the assistant answers with these changesets in turn (the last repeats). Returns the changeset's
    id, its ops with their outcomes and every task the assistant was asked."""
    ws, cfg, store = env
    queue = [json.dumps(a) for a in answers]
    tasks: list = []

    def responder(task):
        tasks.append(task)
        return queue.pop(0) if len(queue) > 1 else queue[0]

    set_responder(responder)
    handed = hand_in(ws, store, pasted=pasted, now=NOW)
    cs_id = process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=NOW)
    return cs_id, store.read().get("changeset", cs_id).data["ops"], tasks


_TEST = WriteContext(actor="pm", trust="trusted", op="test.intake-replays")


def open_ids(store, kind, **equals):
    return sorted(
        r.id
        for r in store.read().list(kind)
        if r.data.get("status", "open") == "open" and all(r.data.get(k) == v for k, v in equals.items())
    )


def add_question(store, to, title):
    with store.transaction() as tx:
        return tx.create("question", {"to": to, "title": title, "status": "open", "kind": "question"}, _TEST).id


def settling_setup(env):
    """The open question the input answers, a near match of it and another question that stay, and an open action of
    the person's that the input also mentions."""
    ws, cfg, store = env
    settled, unrelated = QUESTIONS[0], QUESTIONS[1]
    mine = next(
        a
        for a in ACTIONS
        if a.get("status", "open") == "open" and a.get("owners") and a["owners"][0]["person"] == pm_of(cfg)
    )
    near = add_question(store, settled["to"], settled["title"].replace("acknowledgments", "dedication"))
    said = "The acknowledgments page is final, no more names are coming."
    done = {"op": "question.done", "id": settled["id"], "answer": "Final", "evidence": {"quote": said}}
    return settled, unrelated, mine, near, said, done


def test_an_input_that_settles_one_open_question_closes_it_keeps_a_near_match_open_and_the_open_action_once(env):
    ws, cfg, store = env
    settled, unrelated, mine, near, said, done = settling_setup(env)
    asked = f"{mine['text']}."
    cs_id, ops, tasks = turn(env, [{"summary": "Answered.", "ops": [done]}], pasted=f"{said} {asked}")
    # What the core gave the assistant: each open question and the open action, to compare the input with.
    for line in (settled["title"], unrelated["title"], near_title(store, near), mine["text"]):
        assert line in tasks[0].stable, f"the open items the input is compared with hold {line!r}"
    assert [o["status"] for o in ops] == ["applied"]
    assert data(store, settled["id"], "question")["status"] == "answered"
    assert open_ids(store, "question") == sorted([unrelated["id"], near]), "the near match and the other stay open"
    same = [r.id for r in store.read().list("action") if r.data["text"] == mine["text"]]
    assert same == [mine["id"]] and data(store, mine["id"])["status"] == "open", "one open action, not two"


def copy_of(mine, asked):
    return {
        "op": "action.add",
        "text": mine["text"],
        "owners": [mine["owners"][0]["person"]],
        "evidence": {"quote": asked},
    }


def test_a_copy_of_the_open_action_the_assistant_proposes_goes_back_once_naming_it_and_is_dropped(env):
    """S-1040: a copy of a to-do that is already open goes back to the assistant once, naming the open one; whether the
    two are the same stays the assistant's call, and here it drops the copy. The question the input settles is
    answered."""
    ws, cfg, store = env
    settled, unrelated, mine, near, said, done = settling_setup(env)
    asked = f"{mine['text']}."
    first = {"summary": "Answered, and a to-do.", "ops": [done, copy_of(mine, asked)]}
    second = {"summary": "Answered; the to-do is already open.", "ops": [done]}
    cs_id, ops, tasks = turn(env, [first, second], pasted=f"{said} {asked}")
    assert len(tasks) == 2, "sent back once"
    returned = tasks[1].request
    assert mine["id"] in returned and "looks like open action" in returned, "the return names the open to-do"
    same = [r.id for r in store.read().list("action") if r.data["text"] == mine["text"] and r.data["status"] == "open"]
    assert same == [mine["id"]], "one open action carries these words"
    assert data(store, settled["id"], "question")["status"] == "answered"
    assert open_ids(store, "question") == sorted([unrelated["id"], near]), "the near match and the other stay open"


def test_a_copy_the_assistant_keeps_after_its_one_return_is_not_sent_back_again(env):
    """The return is bounded: one return on the first model, the stronger model once (a check that keeps failing
    escalates), one return there, and then the answer stands. Whether the copy is the same to-do stays the assistant's
    call, so a copy it keeps through both is added; it is never sent round again."""
    ws, cfg, store = env
    settled, unrelated, mine, near, said, done = settling_setup(env)
    asked = f"{mine['text']}."
    kept = {"summary": "Answered, and a to-do.", "ops": [done, copy_of(mine, asked)]}
    cs_id, ops, tasks = turn(env, [kept], pasted=f"{said} {asked}")
    returns = [t for t in tasks if "Your previous answer had these problems" in t.request]
    assert len(tasks) == 4 and len(returns) == 2, "one return on each model, then the answer stands"
    assert all(mine["id"] in t.request for t in returns)
    assert [o["status"] for o in ops] == ["applied", "applied"]
    assert data(store, settled["id"], "question")["status"] == "answered"


def test_a_to_do_that_only_shares_some_words_with_an_open_one_is_added_without_a_return(env):
    """A genuinely different to-do is no copy: it is added at once, beside the open one."""
    ws, cfg, store = env
    settled, unrelated, mine, near, said, done = settling_setup(env)
    other = "Book the venue for the launch dinner"
    add = {"op": "action.add", "text": other, "owners": [mine["owners"][0]["person"]], "evidence": {"quote": other}}
    answer = {"summary": "Answered, and a to-do.", "ops": [done, add]}
    cs_id, ops, tasks = turn(env, [answer], pasted=f"{said} {other}.")
    assert len(tasks) == 1, "nothing to send back"
    texts = [r.data["text"] for r in store.read().list("action") if r.data["status"] == "open"]
    assert other in texts and mine["text"] in texts


def near_title(store, question_id):
    return store.read().get("question", question_id).data["title"]


def test_an_answer_whose_words_are_not_in_the_input_closes_nothing(env):
    ws, cfg, store = env
    settled = QUESTIONS[0]
    answer = {"op": "question.done", "id": settled["id"], "answer": "Final", "evidence": {"quote": "Every name is in."}}
    cs_id, ops, tasks = turn(env, [{"summary": "s", "ops": [answer]}], pasted="Thanks for the update, talk soon.")
    assert [o["status"] for o in ops] == ["refused"]
    assert data(store, settled["id"], "question")["status"] == "open"


# ---- S-1043: an update that matches another owner's action only by its title closes nothing ------------------------


def test_an_update_that_names_another_owners_action_only_by_its_title_closes_nothing(env):
    """The core does close an action from an input, but never by itself: an ending read from what came in waits for
    the person's Keep, and a close that credits someone else with no word of delivery is sent back to the assistant
    first. Here the assistant keeps the close after the return; the action is still open and its owner uncredited."""
    ws, cfg, store = env
    target = someone_elses(cfg)
    said = target["text"]  # the update shares the title and nothing else: no word of delivery
    close = {"op": "action.close", "id": target["id"], "evidence": {"quote": said}}
    cs_id, ops, tasks = turn(env, [{"summary": "An ending.", "ops": [close]}], pasted=said)
    assert len(tasks) == 2, "a close crediting another owner with no word of delivery is put back to the assistant"
    assert (
        f"Closing {target['id']} credits" in tasks[1].request
        and "says nothing of it being delivered" in tasks[1].request
    )
    assert [o["status"] for o in ops] == ["held"], "the answer stands, and an ending from an input waits for the person"
    kept = data(store, target["id"])
    assert kept["status"] == "open" and not kept.get("done_by"), "nothing closed, nobody credited"


def test_an_ending_read_from_an_input_never_applies_without_the_person_whatever_its_words(env):
    ws, cfg, store = env
    target = someone_elses(cfg)
    said = f"{target['text']}: she sent it yesterday"  # delivery words and the title: still the person's to keep
    close = {"op": "action.close", "id": target["id"], "evidence": {"quote": said}}
    cs_id, ops, tasks = turn(env, [{"summary": "An ending.", "ops": [close]}], pasted=said)
    assert [o["status"] for o in ops] == ["held"]
    assert data(store, target["id"])["status"] == "open"


# ---- S-1039: a pasted exchange between two people keeps each line's speaker ------------------------------------


def two_people(store, cfg):
    """Two people other than the person, as the fixtures hold them."""
    others = [p.data["full_name"] for p in store.read().list("person") if p.id != pm_of(cfg)]
    return others[0], others[1]


def exchange(first, second, *, stamped):
    mark = ("[10:32] ", "[10:35] ") if stamped else ("", "")
    return (
        f"{mark[0]}{first}: I will send the file on Friday.\n"
        "It is already at the printer.\n"
        f"{mark[1]}{second}: I can check the proof tomorrow."
    )


def handed_in_words(env, pasted):
    """The person's words handed in as their own (a dropped file, a voice note): the request, answered by a recorder."""
    ws, cfg, store = env
    tasks: list = []
    set_responder(lambda task: (tasks.append(task), json.dumps({"summary": "Nothing to do.", "ops": []}))[1])
    handed = own_words_in(ws, store, cfg, text=pasted, title="An exchange", kind="note", now=NOW)
    process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=NOW)
    return handed, tasks


def test_a_pasted_exchange_keeps_every_line_with_its_speaker_through_the_save_and_the_packet(env):
    ws, cfg, store = env
    first, second = two_people(store, cfg)
    pasted = exchange(first, second, stamped=False)
    cs_id, ops, tasks = turn(env, [{"summary": "Nothing to do.", "ops": []}], pasted=pasted)
    (source,) = store.read().list("source")
    assert (ws.sources_dir / f"{source.data['content_hash']}.txt").read_text(encoding="utf-8") == pasted
    assert pasted in tasks[0].request, "the lines reach the assistant whole, the continuation line under its speaker"
    lines = pasted.splitlines()
    assert tasks[0].request.index(lines[0]) < tasks[0].request.index(lines[1]) < tasks[0].request.index(lines[2])


def test_a_stamped_exchange_the_person_hands_in_is_marked_as_repeating_other_people(env):
    ws, cfg, store = env
    first, second = two_people(store, cfg)
    pasted = exchange(first, second, stamped=True)
    handed, tasks = handed_in_words(env, pasted)
    source = store.read().get("source", handed.source)
    assert source.data["reported"] is True, "another speaker's words are never the person's own"
    assert pasted in tasks[0].request and 'reported="yes"' in tasks[0].request


def test_a_plain_exchange_the_person_hands_in_is_marked_as_repeating_other_people(env):
    ws, cfg, store = env
    first, second = two_people(store, cfg)
    handed, tasks = handed_in_words(env, exchange(first, second, stamped=False))
    assert store.read().get("source", handed.source).data["reported"] is True
    assert 'reported="yes"' in tasks[0].request


# ---- S-1042: a draft asked to follow a standard it could not read ----------------------------------------------


def ask_with_an_unreadable_standard(tmp_path, answers):
    """The person attaches a standard the core can't read, and asks for a draft that follows it. Returns the attach
    answer, the message's response and every task the assistant was asked."""
    from fastapi.testclient import TestClient

    from tests.test_conversation_attachments import PROJECT, answering, app_with, attach, run

    application, ws, cfg = app_with(tmp_path, readers=False)
    store = application.state.store
    broken = None
    with TestClient(application, headers={"Authorization": "Bearer t"}) as client:
        broken = attach(client, "standard.bin", b"\x00\x01\x02 not a document", "application/octet-stream")
        unused = [{"name": broken.json()["name"], "reason": broken.json()["reason"]}]
        sent = client.post(
            f"/api/records/project/{PROJECT['id']}/conversation",
            json={
                "message": "Draft the release notes so they follow the attached standard.",
                "attached": [],
                "unused": unused,
            },
        )
        assert sent.status_code == 200, sent.text
        seen: list = []
        answering(seen)
        run(ws, cfg, store, sent.json()["id"])
        shown = client.get(f"/api/records/project/{PROJECT['id']}/conversation").json()["turns"][0]
    return broken.json(), shown, seen, store, sent.json()["id"]


def test_a_standard_that_cannot_be_read_is_named_to_the_person_under_their_message(tmp_path):
    broken, shown, seen, store, message = ask_with_an_unreadable_standard(tmp_path, None)
    assert broken["status"] == "kept" and broken["reason"], "kept, with the reason it wasn't used"
    assert {a["name"]: a["state"] for a in shown["attachments"]} == {"standard.bin": "not_used"}
    assert len(seen) == 1, "the message still goes"


def test_the_assistant_is_told_which_named_file_could_not_be_read(tmp_path):
    broken, shown, seen, store, message = ask_with_an_unreadable_standard(tmp_path, None)
    request = seen[0].request
    line = next(line for line in request.splitlines() if "standard.bin" in line)
    assert "couldn't be read here" in line, "named as not read, so the draft claims nothing from it"


def test_lines_that_start_with_a_label_or_one_person_only_are_not_another_persons_words():
    """S-1039: only lines that name at least two saved people count; "Note:" and "Todo:" name nobody saved, and two
    names of one person are one speaker."""
    from engine.config.schema import ReportedSpeech
    from engine.intake import repeats_someone

    speech = ReportedSpeech()
    names = {"ana": "person-ana", "ana person": "person-ana", "ben": "person-ben"}
    assert repeats_someone("Ana: I will send it.\nBen: I can check it.", speech, names)
    one_person = "Ana: I will send it.\nAna Person: and the proof."
    assert not repeats_someone(one_person, speech, names), "one person under two names is one speaker"
    assert not repeats_someone("Note: call the printer.\nTodo: send the file.", speech, names)
    assert not repeats_someone("Ana: send the file.\nAna: and the proof.", speech, names)
    assert not repeats_someone("Ana: I will send it.\nBen: I can check it.", speech)
