"""Replies owed (design 6.32, 6.35): a message that asks the person something becomes one action marked as a reply owed,
automatic mail and mail the person sent never do, each open one is a Today line with a draft under it and its choices,
and each ends the way a person would end it: their own sent mail on the thread to the asker is read by the assistant
beside the ask, which closes it only when the mail answers it; an answer from someone else waits for Keep and names who
gave it. Names, ids and texts come from the fixtures."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import held_ask, reply_lines, watch
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.dispatcher import process
from engine.intake import hand_in
from engine.names import People
from engine.storage import Store, WriteContext
from engine.today_queue import queue
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records

NOW = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)
_TEST = WriteContext(actor="pm", trust="trusted", op="test.reply-lines")
TOKEN = "reply-lines-token"
ASK = "Can you tell me when the interior proofs will ship?"
DRAFT = "The interior proofs ship on November 3 (the printer's published schedule)."


def person(role: str) -> dict:
    return next(p for p in fixture_records(DEMO_B, "person") if p.get("role") == role)


def me(cfg) -> str:
    return cfg.workspace.user.person


def named(record: dict, address: str) -> tuple[str, str]:
    return record["full_name"], address


def address_of(record: dict) -> str:
    return record["how_to_reach"]["email"]


ASKER = person("Editor")  # the fixture gives this person an address
ANOTHER = person("Cover designer")
MY_ADDRESS = "the.person@example.com"
ANOTHER_ADDRESS = "another.recipient@example.com"


def mail(sender: tuple[str, str], to: list[tuple[str, str]], subject: str, body: str, cc=(), extra=()) -> str:
    """A message as a mail source writes its text: the header lines, a blank line, then the body."""
    write = lambda pair: f"{pair[0]} <{pair[1]}>"  # noqa: E731
    lines = [f"From: {write(sender)}", f"To: {', '.join(write(p) for p in to)}"]
    if cc:
        lines.append(f"Cc: {', '.join(write(p) for p in cc)}")
    return "\n".join([*lines, f"Subject: {subject}", *extra, "", body])


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC"})
    store = Store(ws.db_path, cfg=cfg)
    with store.transaction() as tx:  # the person's own address and a second recipient's, as their records hold them
        for pid, address in ((me(cfg), MY_ADDRESS), (ANOTHER["id"], ANOTHER_ADDRESS)):
            found = tx.get("person", pid)
            reach = {**found.data.get("how_to_reach", {}), "email": address}
            tx.update("person", pid, {"how_to_reach": reach}, _TEST, read_version=found.version)
    yield ws, cfg, store
    store.close()
    set_responder(None)


SUBJECT = "Interior proofs"


def asked(env, *, sender=None, text=None, subject=SUBJECT, body=ASK):
    """Hand in a pasted message to the person and let the model add the reply owed; returns the changeset's outcome op
    and the input's source id."""
    ws, cfg, store = env
    sender = sender or named(ASKER, address_of(ASKER))
    text = text if text is not None else mail(sender, [("The person", MY_ADDRESS)], subject, body)
    quote = body.strip().splitlines()[0] if body.strip() else "x"
    op = {
        "op": "action.add",
        "text": "Tell the shop when the interior proofs ship",
        "reply": DRAFT,
        "reply_owed": True,
        "owners": [me(cfg)],
        "evidence": {"quote": quote},
    }
    set_responder(lambda task: json.dumps({"summary": "A reply is owed.", "ops": [op]}))
    handed = hand_in(ws, store, pasted=text, now=NOW)
    cs_id = process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=NOW)
    (outcome,) = store.read().get("changeset", cs_id).data["ops"]
    return outcome, handed.source


def owed(store) -> list:
    return [a for a in store.read().list("action") if a.data.get("reply_owed")]


def lines(env, now=NOW, **match):
    ws, cfg, store = env
    return [x for x in queue(ws, store, cfg, now) if all(getattr(x, k) == v for k, v in match.items())]


def reply_lines_of(env, now=NOW):
    return lines(env, now, kind="reply")


# ---- who really wrote (S-1447) ---------------------------------------------------------------------------------------

STRANGER_ADDRESS = "a.stranger@example.net"


def test_a_reply_line_for_an_unknown_sender_shows_its_address_and_carries_no_prefilled_draft_from_facts(env):
    ws, cfg, store = env
    asked(env, sender=("A Stranger", STRANGER_ADDRESS))
    (owed_one,) = reply_lines.plan(ws, store.read(), NOW, People(store, cfg))
    assert (owed_one.sender, owed_one.sender_address, owed_one.alike) == ("A Stranger", STRANGER_ADDRESS, None)
    assert owed_one.reply is None and owed_one.reply_unread == DRAFT  # drafted, and not offered as the reply
    (line,) = reply_lines_of(env)
    assert line.sender_address == STRANGER_ADDRESS and line.reply is None and line.reply_unread == DRAFT


def test_a_stranger_using_the_name_of_someone_you_know_is_told_apart_from_them(env):
    ws, cfg, store = env
    asked(env, sender=(ASKER["full_name"], STRANGER_ADDRESS))
    (owed_one,) = reply_lines.plan(ws, store.read(), NOW, People(store, cfg))
    assert owed_one.asker is None and owed_one.alike == ASKER["id"]
    assert owed_one.sender_address == STRANGER_ADDRESS and owed_one.reply is None


def test_the_persons_own_reply_to_a_stranger_is_theirs_to_send(env):
    from engine.applier import apply_as_person

    ws, cfg, store = env
    asked(env, sender=("A Stranger", STRANGER_ADDRESS))
    (action,) = owed(store)
    with store.transaction() as tx:
        tx.update("action", action.id, {"reply_reviewed": True}, _TEST, read_version=action.version)
    (owed_one,) = reply_lines.plan(ws, store.read(), NOW, People(store, cfg))
    assert owed_one.reply == DRAFT and owed_one.reply_unread is None
    assert owed_one.sender_address == STRANGER_ADDRESS  # still said, before Copy too
    # Once the address is on someone's record, the line is to that person.
    known = store.read().get("person", ANOTHER["id"]).data["how_to_reach"]
    op = {"op": "person.contact", "person": ANOTHER["id"], "kind": "email", "value": STRANGER_ADDRESS}
    assert known and apply_as_person(store, cfg, [op], "Added an address")
    (owed_one,) = reply_lines.plan(ws, store.read(), NOW, People(store, cfg))
    assert owed_one.asker == ANOTHER["id"] and owed_one.sender_address is None


# ---- which actions are replies owed ----------------------------------------------------------------------------------


def test_a_reply_owed_from_a_message_gets_its_fields(env):
    ws, cfg, store = env
    outcome, source = asked(env)
    assert outcome["status"] == "applied"
    (action,) = owed(store)
    assert action.data["replies_to"] == source and action.data["asker"] == ASKER["id"]
    assert action.data["reply"] == DRAFT and action.data["reply_reviewed"] is False
    assert [o["person"] for o in action.data["owners"]] == [me(cfg)]


def test_an_action_the_model_does_not_mark_has_none_of_those_fields(env):
    ws, cfg, store = env
    set_responder(
        lambda task: json.dumps(
            {
                "summary": "A to-do.",
                "ops": [
                    {
                        "op": "action.add",
                        "text": "Review the proofs",
                        "owners": [me(cfg)],
                        "evidence": {"quote": "Please review the proofs"},
                    }
                ],
            }
        )
    )
    handed = hand_in(ws, store, pasted="Please review the proofs", now=NOW)
    process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=NOW)
    (action,) = [a for a in store.read().list("action") if a.data["text"] == "Review the proofs"]
    assert (action.data["reply_owed"], action.data["replies_to"], action.data["asker"]) == (False, None, None)


OTHER_ADDRESS = "the.person.at.work@example.com"


@pytest.mark.parametrize(
    ("sender", "extra"),
    [
        (named(ASKER, address_of(ASKER)), ("Auto-Submitted: auto-replied",)),
        (("The person", MY_ADDRESS), ()),
        (("The person", OTHER_ADDRESS), ()),
    ],
    ids=["automatic mail", "mail the person sent", "mail from another address of theirs"],
)
def test_a_reply_owed_to_nobody_is_kept_as_a_plain_to_do(env, sender, extra):
    """Nobody waits for the reply, but the thing to do is real: only the reply, the asker and the message to answer are
    left out."""
    ws, cfg, store = env
    with store.transaction() as tx:
        mine = tx.get("person", me(cfg))
        reach = {**(mine.data.get("how_to_reach") or {}), "email": [MY_ADDRESS, OTHER_ADDRESS]}
        tx.update("person", mine.id, {"how_to_reach": reach}, _TEST, read_version=mine.version)
    text = mail(sender, [("The person", MY_ADDRESS)], SUBJECT, ASK, extra=extra)
    outcome, _ = asked(env, text=text, body=ASK)
    assert outcome["status"] == "applied" and not outcome.get("reason"), outcome
    assert owed(store) == []
    kept = store.read().get("action", outcome["records"][0]["id"]).data
    assert (kept["reply_owed"], kept["replies_to"], kept["asker"], kept["reply"]) == (False, None, None, None)
    assert kept["status"] == "open" and kept["owners"][0]["person"] == me(cfg)


def listed(env, body):
    """Hand in a message from the asker that the service marked as sent to a list (a snapshot with `bulk`, and the
    source pointing at it); returns what was handed in."""
    ws, cfg, store = env
    text = mail(named(ASKER, address_of(ASKER)), [("The person", MY_ADDRESS)], SUBJECT, body)
    handed = hand_in(ws, store, pasted=text, now=NOW)
    with store.transaction() as tx:
        source = tx.get("source", handed.source)
        tx.update(
            "source",
            handed.source,
            {"watched": {"source": "lists", "key": "m1", "change": "new"}},
            _TEST,
            read_version=source.version,
        )
        tx.create(
            "snapshot",
            {
                "source": "lists",
                "key": "m1",
                "title": SUBJECT,
                "content_hash": source.data["content_hash"],
                "seen_at": NOW,
                "message": {"bulk": True},
            },
            _TEST,
        )
    return handed


def test_a_list_mark_is_a_hint_in_the_packet_and_never_refuses_a_reply_owed(env):
    ws, cfg, store = env
    handed = listed(env, ASK)
    from engine.packet import build

    packet = build(ws, store, cfg, handed.request, NOW.date())
    assert 'sent_to_a_list="yes"' in packet.task.request
    set_responder(
        lambda task: json.dumps(
            {
                "summary": "A reply is owed.",
                "ops": [{**reply_op(cfg, ASK), "text": "Tell the shop when the interior proofs ship"}],
            }
        )
    )
    cs_id = process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=NOW)
    (outcome,) = store.read().get("changeset", cs_id).data["ops"]
    assert outcome["status"] == "applied" and len(owed(store)) == 1


def test_an_auto_reply_on_a_list_is_still_owed_no_reply_by_the_rules(env):
    ws, cfg, store = env
    text = mail(
        named(ASKER, address_of(ASKER)),
        [("The person", MY_ADDRESS)],
        "Automatic reply: " + SUBJECT,
        ASK,
        extra=("Auto-Submitted: auto-replied",),
    )
    assert "no reply is owed" in reply_lines.refusal(store.read(), cfg, text, NOW)
    text = mail(("The person", MY_ADDRESS), [named(ASKER, address_of(ASKER))], SUBJECT, ASK)
    assert "no reply is owed" in reply_lines.refusal(store.read(), cfg, text, NOW)
    assert (
        reply_lines.refusal(
            store.read(), cfg, mail(named(ASKER, address_of(ASKER)), [("The person", MY_ADDRESS)], SUBJECT, ASK), NOW
        )
        is None
    )


def test_a_subject_that_begins_like_an_out_of_office_notice_does_not_refuse_a_real_ask(env):
    """A colleague can write "Out of office: ..." as a plain subject: with no automatic-reply header it is a person's
    mail and a reply may be owed. The headers decide, not the subject."""
    _, cfg, store = env
    asker = named(ASKER, address_of(ASKER))
    for subject in ("Out of office: can you cover Tuesday?", "Automatic reply: " + SUBJECT):
        text = mail(asker, [("The person", MY_ADDRESS)], subject, ASK)
        assert reply_lines.refusal(store.read(), cfg, text, NOW) is None, subject
    marked = mail(asker, [("The person", MY_ADDRESS)], "Out of office", ASK, extra=("Auto-Submitted: auto-replied",))
    assert "no reply is owed" in reply_lines.refusal(store.read(), cfg, marked, NOW)
    precedence = mail(asker, [("The person", MY_ADDRESS)], SUBJECT, ASK, extra=("Precedence: bulk",))
    assert reply_lines.refusal(store.read(), cfg, precedence, NOW) is None  # a bulk mark is a hint, never a refusal


WAIVER = "Thanks, that settles it. No need to reply."


def ask_in_turn(env, answers: list[list[dict]], *, body=WAIVER):
    """Hand in a message that says no reply is needed; the model answers with these ops in turn (the last repeats).
    Returns the outcomes of the changeset's ops and what the model was asked."""
    ws, cfg, store = env
    text = mail(named(ASKER, address_of(ASKER)), [("The person", MY_ADDRESS)], SUBJECT, body)
    queue = [json.dumps({"summary": "A reply is owed.", "ops": ops}) for ops in answers]
    tasks: list = []

    def responder(task):
        tasks.append(task)
        return queue.pop(0) if len(queue) > 1 else queue[0]

    set_responder(responder)
    handed = hand_in(ws, store, pasted=text, now=NOW)
    cs_id = process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=NOW)
    return store.read().get("changeset", cs_id).data["ops"], tasks


def reply_op(cfg, quote=WAIVER) -> dict:
    return {
        "op": "action.add",
        "text": "Tell the shop when the interior proofs ship",
        "reply": DRAFT,
        "reply_owed": True,
        "owners": [me(cfg)],
        "evidence": {"quote": quote},
    }


def plain_op(cfg, quote=WAIVER) -> dict:
    return {
        "op": "action.add",
        "text": "Check the interior proofs",
        "owners": [me(cfg)],
        "evidence": {"quote": quote},
    }


def test_a_message_that_says_no_reply_is_needed_is_put_to_the_assistant_once_and_its_answer_stands(env):
    _, cfg, store = env
    outcomes, tasks = ask_in_turn(env, [[reply_op(cfg)]])
    # Asked twice and no more: the finding went back once with the quoted phrase, and keeping the reply owed stands.
    assert len(tasks) == 2
    assert "The ask says 'No need to reply': if no reply is needed, leave the reply owed out." in tasks[1].request
    assert [o["status"] for o in outcomes] == ["applied"]
    assert [p for p in outcomes[0]["problems"] if p["severity"] == "refuse"] == []
    assert len(owed(store)) == 1


def test_when_the_assistant_leaves_the_reply_owed_out_after_the_phrase_it_is_not_made(env):
    _, cfg, store = env
    outcomes, tasks = ask_in_turn(env, [[reply_op(cfg)], [plain_op(cfg)]])
    assert len(tasks) == 2
    assert [o["status"] for o in outcomes] == ["applied"] and owed(store) == []
    assert [a.data["text"] for a in store.read().list("action") if a.data["text"] == "Check the interior proofs"]


def test_with_the_lint_off_the_assistants_first_answer_applies_with_no_return(env):
    _, cfg, store = env
    cfg.checks.lints["reply-not-needed"] = "off"
    outcomes, tasks = ask_in_turn(env, [[reply_op(cfg)]])
    assert len(tasks) == 1 and [o["status"] for o in outcomes] == ["applied"]
    assert outcomes[0]["problems"] == [] and len(owed(store)) == 1


def test_a_message_whose_headers_cannot_be_read_is_not_refused(env):
    ws, cfg, store = env
    outcome, _ = asked(env, text=f"Someone wrote to ask: {ASK}")
    assert outcome["status"] == "applied"
    (action,) = owed(store)
    assert action.data["asker"] is None


def test_a_reply_owed_is_the_persons_own_so_an_owner_who_is_someone_else_is_refused(env):
    ws, cfg, store = env
    op = {
        "op": "action.add",
        "text": "Tell the shop when the interior proofs ship",
        "reply_owed": True,
        "owners": [ANOTHER["id"]],
        "evidence": {"quote": ASK},
    }
    set_responder(lambda task: json.dumps({"summary": "x", "ops": [op]}))
    text = mail(named(ASKER, address_of(ASKER)), [("The person", MY_ADDRESS)], SUBJECT, ASK)
    handed = hand_in(ws, store, pasted=text, now=NOW)
    cs_id = process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=NOW)
    (outcome,) = store.read().get("changeset", cs_id).data["ops"]
    assert outcome["status"] == "refused" and owed(store) == []


# ---- the line on Today -----------------------------------------------------------------------------------------------


def make_reply(env, *, received: datetime, subject: str, asker=ASKER, reply=DRAFT, **more) -> str:
    """A reply owed whose message was received at `received`: the action and the source it came from."""
    ws, cfg, store = env
    text = mail(named(asker, address_of(asker)), [("The person", MY_ADDRESS)], subject, ASK)
    with store.transaction() as tx:
        digest = watch._keep_text(ws, text)
        source = tx.create(
            "source",
            {
                "received_at": received.isoformat(),
                "kind": "watched:mailbox",
                "title": subject,
                "content_hash": digest,
                "trust": "untrusted",
                "watched": {
                    "source": "inbox",
                    "key": f"<{subject}@example.com>",
                    "change": "new",
                    "by_you": False,
                    "by_us": False,
                },
            },
            _TEST,
        ).id
        data = {
            "text": f"Reply to {asker['full_name']} about {subject}",
            "owners": [{"person": me(cfg)}],
            "reply_owed": True,
            "replies_to": source,
            "asker": asker["id"],
            "reply": reply,
            "source": source,
            **more,
        }
        return tx.create("action", data, _TEST).id


def test_each_open_reply_owed_is_one_line_oldest_message_first_with_its_draft(env):
    ws, cfg, store = env
    newer = make_reply(env, received=NOW - timedelta(hours=2), subject="Cover proof")
    older = make_reply(
        env,
        received=NOW - timedelta(days=2),
        subject=SUBJECT,
        asker=ANOTHER | {"how_to_reach": {"email": ANOTHER_ADDRESS}},
    )
    found = reply_lines_of(env)
    assert [x.actions for x in found] == [[older], [newer]]
    first = found[0]
    assert (first.group, first.person, first.subject, first.reply, first.reply_reviewed) == (
        "send",
        ANOTHER["id"],
        SUBJECT,
        DRAFT,
        False,
    )
    assert first.key == f"reply:{older}" and first.count == 1


def test_a_reply_with_no_draft_is_still_a_line_and_a_closed_or_held_one_is_not(env):
    ws, cfg, store = env
    bare = make_reply(env, received=NOW - timedelta(hours=1), subject="No answer on file", reply=None)
    done = make_reply(env, received=NOW - timedelta(hours=1), subject="Finished", status="done")
    hold = make_reply(
        env,
        received=NOW - timedelta(hours=1),
        subject="Waiting",
        on_hold={"waiting_for": "the printer", "since": "2026-10-18"},
    )
    (line,) = reply_lines_of(env)
    assert line.actions == [bare] and line.reply is None
    assert done not in {a for x in reply_lines_of(env) for a in x.actions}
    assert hold not in {a for x in reply_lines_of(env) for a in x.actions}


def test_the_line_reads_the_subject_from_the_message_and_never_the_internal_text(env):
    make_reply(env, received=NOW - timedelta(hours=1), subject="Re: " + SUBJECT)
    (line,) = reply_lines_of(env)
    assert line.subject == SUBJECT  # a reply prefix is not part of the subject the line shows


def test_the_line_carries_what_the_message_asks_where_to_open_it_and_marks_it_as_from_outside(env):
    bare = make_reply(env, received=NOW - timedelta(hours=1), subject=SUBJECT, reply=None)
    (line,) = reply_lines_of(env)
    # Nothing recorded about the ask: the message's own first lines stand in, marked as from outside.
    assert line.reply_asks is None and line.reply_message == ASK and line.untrusted
    assert line.origin and line.origin["kind"] in ("link", "source") and line.origin["source"]
    # What the assistant recorded about the ask is its own words, and is kept apart from the message's.
    make_reply(
        env, received=NOW - timedelta(hours=1), subject=SUBJECT, reply=None, notes="  Asks   when the proofs ship. "
    )
    line = next(x for x in reply_lines_of(env) if x.actions != [bare])
    assert line.reply_asks == "Asks when the proofs ship." and line.reply_message == ASK


def test_a_long_message_is_cut_for_the_line(env):
    ws, cfg, store = env
    from engine.reply_lines import MESSAGE_CHARS, MESSAGE_LINES, message_excerpt, read_message

    body = "\n".join(f"Line {i} " + "word " * 40 for i in range(MESSAGE_LINES + 4))
    read = read_message(mail(named(ASKER, address_of(ASKER)), [("The person", MY_ADDRESS)], SUBJECT, body))
    out = message_excerpt(read)
    assert out is not None and len(out) <= MESSAGE_CHARS and f"Line {MESSAGE_LINES} " not in out
    assert message_excerpt(None) is None


def test_the_words_of_the_reply_line_come_from_the_wording_sheet():
    words = json.loads((Path(__file__).parent.parent / "web/src/wording/en.json").read_text(encoding="utf-8"))
    assert words["queue.reply.title"] == "Reply to {name}: {subject}"
    for key in (
        "queue.pill.reply",
        "queue.reply.copy",
        "queue.reply.write",
        "queue.reply.draft",
        "queue.reply.no_reply_needed",
        "queue.reply.answered_another_way",
        "queue.reply.edit",
        "queue.reply.answered_label",
        "queue.reply.answered_go",
        "queue.reply.edit_label",
        "queue.reply.edit_save",
        "queue.reply.no_reply_reason",
        "queue.reply.answered_toast",
        "queue.reply.dropped_toast",
        "queue.reply.copied_toast",
    ):
        assert words[key].strip(), key
    assert words["queue.reply.answered_another_way"] == "I already replied"
    assert "answered another way" not in " ".join(words[k].lower() for k in words if k.startswith("queue.reply."))
    assert "nothing recorded" not in words["queue.reply.no_draft"]
    for key in ("queue.reply.message_from", "queue.reply.open_message", "queue.reply.answered_hint"):
        assert words[key].strip(), key
    assert re.search(r"\{name\}", words["queue.reply.title"]) and "{subject}" in words["queue.reply.title"]


# ---- the person's choices --------------------------------------------------------------------------------------------


@pytest.fixture
def api(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(
        env={"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC"},
        flags={"server.base_path": "/", "storage.backups.automatic": False},
    )
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui")
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        client.ws, client.cfg, client.store = ws, cfg, app.state.store
        app.state.worker.now = lambda: NOW
        yield client
    set_responder(None)


def api_lines(client):
    return [x for x in client.get("/api/today/queue").json() if x["kind"] == "reply"]


def test_no_reply_needed_drops_it_with_the_reason_a_signal_the_assistant_learns_from_and_undo(api):
    env = (api.ws, api.cfg, api.store)
    action = make_reply(env, received=NOW - timedelta(hours=3), subject=SUBJECT)
    (line,) = api_lines(api)
    assert line["person_name"] == ASKER["full_name"] and line["subject"] == SUBJECT and line["reply"] == DRAFT
    why = "No reply needed"
    done = api.post(f"/api/actions/{action}/drop", json={"reason": why})
    assert done.status_code == 200, done.text
    found = api.store.read().get("action", action).data
    assert (found["status"], found["dropped_reason"]) == ("dropped", why)
    assert api_lines(api) == []
    (signal,) = api.store.read().list("signal")
    assert (signal.data["kind"], signal.data["refs"], signal.data["note"]) == ("no_reply_needed", [action], why)
    from engine.learn import SILENT, TEACHES

    assert "no_reply_needed" in SILENT and "no_reply_needed" in TEACHES
    assert api.post(f"/api/changesets/{done.json()['changeset']}/undo", json={"ops": None}).status_code == 200
    assert api.store.read().get("action", action).data["status"] == "open" and len(api_lines(api)) == 1


def test_answered_another_way_closes_it_for_the_person_with_the_words_as_evidence_and_undo(api):
    env = (api.ws, api.cfg, api.store)
    action = make_reply(env, received=NOW - timedelta(hours=3), subject=SUBJECT)
    words = "We settled it on the phone"
    done = api.post(f"/api/replies/{action}/answered", json={"note": words})
    assert done.status_code == 200, done.text
    found = api.store.read().get("action", action).data
    assert (found["status"], found["done_by"], found["reported_by"]) == ("done", [me(api.cfg)], me(api.cfg))
    (op,) = api.store.read().get("changeset", done.json()["changeset"]).data["ops"]
    assert op["status"] == "applied" and op["op"]["evidence"] == {"quote": words}
    assert api_lines(api) == []
    assert api.post(f"/api/changesets/{done.json()['changeset']}/undo", json={"ops": None}).status_code == 200
    assert api.store.read().get("action", action).data["status"] == "open"


def test_answered_another_way_needs_no_words_and_refuses_two_letters_or_something_not_a_reply_owed(api):
    env = (api.ws, api.cfg, api.store)
    action = make_reply(env, received=NOW - timedelta(hours=3), subject=SUBJECT)
    assert api.post(f"/api/replies/{action}/answered", json={"note": "ok"}).status_code == 422
    assert api.post(f"/api/replies/{action}/answered", json={}).status_code == 200
    assert api.store.read().get("action", action).data["status"] == "done"
    plain = api.store.read().list("action")[0].id
    assert api.post(f"/api/replies/{plain}/answered", json={}).status_code == 409
    assert api.post("/api/replies/ACT-NOPE/answered", json={}).status_code == 404


def test_copying_the_draft_approves_it_and_editing_it_is_the_persons_own_words(api):
    env = (api.ws, api.cfg, api.store)
    action = make_reply(env, received=NOW - timedelta(hours=3), subject=SUBJECT)
    assert api.post(f"/api/actions/{action}/reply", json={}).status_code == 200
    (line,) = api_lines(api)
    assert line["reply"] == DRAFT and line["reply_reviewed"] is True
    own = "Hi, the proofs ship on the third."
    assert api.post(f"/api/actions/{action}/reply", json={"text": own}).status_code == 200
    (line,) = api_lines(api)
    assert line["reply"] == own and line["reply_reviewed"] is True


# ---- how a reply owed ends -------------------------------------------------------------------------------------------


def sent(env, *, to, subject: str, received: datetime, body="The interior proofs ship on November 3.", key=None) -> str:
    """A message the person sent, as taken in from the sent folder: a source whose change is their own work."""
    ws, cfg, store = env
    text = mail(("The person", MY_ADDRESS), to, subject, body)
    with store.transaction() as tx:
        source = tx.create(
            "source",
            {
                "received_at": received.isoformat(),
                "sent_at": received.isoformat(),
                "kind": "watched:mailbox",
                "title": subject,
                "content_hash": watch._keep_text(ws, text),
                "trust": "untrusted",
                "watched": {
                    "source": "sent",
                    "key": key or f"<sent-{subject}-{received.isoformat()}@example.com>",
                    "change": "new",
                    "by_you": True,
                    "by_us": False,
                    "credited_to": me(cfg),
                },
            },
            _TEST,
        ).id
        tx.create(
            "request",
            {
                "task": "notes",
                "origin": "input",
                "state": "queued",
                "source": source,
                "created_at": received.isoformat(),
            },
            _TEST,
        )
        return source


def request_of(store, source: str):
    """The request the assistant has not yet run for a sent message."""
    return next(r for r in store.read().list("request") if r.data.get("source") == source)


def end(env):
    """What the rules do after the sent folder is read: note the candidates. Returns the requests that were changed."""
    ws, cfg, store = env
    return reply_lines.mark_candidates(ws, store, cfg)


def run_notes(env, source: str, ops: list[dict], seen: list | None = None):
    """Let the assistant read the sent message's request, answering with `ops`; `seen` collects each packet's request
    text. Returns the changeset id."""
    ws, cfg, store = env

    def answer(task):
        if seen is not None:
            seen.append(task.request)
        return json.dumps({"summary": "Read the sent message.", "ops": ops})

    set_responder(answer)
    return process(ws, store, cfg, Router(cfg, store, env={}), request_of(store, source).id, now=NOW)


def status(store, action) -> str:
    return store.read().get("action", action).data["status"]


def test_a_sent_message_on_the_thread_to_the_asker_after_the_ask_is_a_candidate_and_the_rules_close_nothing(env):
    ws, cfg, store = env
    action = make_reply(env, received=NOW - timedelta(hours=5), subject=SUBJECT)
    source = sent(
        env, to=[named(ASKER, address_of(ASKER))], subject="Re: " + SUBJECT, received=NOW - timedelta(hours=1)
    )
    assert end(env) == 1 and end(env) == 0  # noted once, and a second look changes nothing
    assert request_of(store, source).data["may_answer"] == [action]
    assert status(store, action) == "open" and len(reply_lines_of(env)) == 1
    assert not [c for c in store.read().list("changeset") if c.data.get("by_rule")]  # no rule closed anything


def test_a_sent_message_that_only_acknowledges_leaves_the_reply_owed_open_and_the_packet_lists_it(env):
    ws, cfg, store = env
    action = make_reply(env, received=NOW - timedelta(hours=5), subject=SUBJECT)
    source = sent(
        env,
        to=[named(ASKER, address_of(ASKER))],
        subject="Re: " + SUBJECT,
        received=NOW - timedelta(hours=1),
        body="Got it, will look next week.",
    )
    end(env)
    seen: list[str] = []
    run_notes(env, source, [], seen)
    assert status(store, action) == "open" and len(reply_lines_of(env)) == 1
    (request,) = seen
    section = request[request.index("<may_answer>") : request.index("</may_answer>")]
    assert f'action="{action}"' in section and ASKER["full_name"] in section and ASK in section
    assert store.read().get("action", action).data["text"] in section
    assert section.index("<untrusted") < section.index(ASK)  # the ask is outside content, marked so
    assert "Got it, will look next week." in request[request.index("</may_answer>") :]


def test_when_the_assistant_closes_it_the_close_is_the_persons_with_the_quote_and_is_not_a_rule_close(env):
    ws, cfg, store = env
    action = make_reply(env, received=NOW - timedelta(hours=5), subject=SUBJECT)
    answer = "The interior proofs ship on November 3."
    source = sent(
        env,
        to=[named(ASKER, address_of(ASKER))],
        subject="Re: " + SUBJECT,
        received=NOW - timedelta(hours=1),
        body=answer,
    )
    end(env)
    cs_id = run_notes(env, source, [{"op": "action.close", "id": action, "evidence": {"quote": answer}}])
    found = store.read().get("action", action).data
    assert (found["status"], found["done_by"], found["reported_by"]) == ("done", [me(cfg)], me(cfg))
    changeset = store.read().get("changeset", cs_id).data
    (op,) = changeset["ops"]
    assert op["status"] == "applied" and op["op"]["op"] == "action.close" and op["op"]["evidence"]["quote"] == answer
    assert not changeset.get("by_rule")
    assert reply_lines_of(env) == []


def test_a_sent_message_that_answers_part_adds_news_and_leaves_the_reply_owed_open(env):
    ws, cfg, store = env
    action = make_reply(env, received=NOW - timedelta(hours=5), subject=SUBJECT)
    words = "The proofs are with the printer."
    source = sent(
        env,
        to=[named(ASKER, address_of(ASKER))],
        subject="Re: " + SUBJECT,
        received=NOW - timedelta(hours=1),
        body=words,
    )
    end(env)
    news = {"op": "action.news", "id": action, "text": "Still owed: the ship date.", "evidence": {"quote": words}}
    run_notes(env, source, [news])
    assert status(store, action) == "open" and len(reply_lines_of(env)) == 1


def test_a_sent_message_the_assistant_already_read_is_not_marked_again(env):
    ws, cfg, store = env
    make_reply(env, received=NOW - timedelta(hours=5), subject=SUBJECT)
    source = sent(
        env, to=[named(ASKER, address_of(ASKER))], subject="Re: " + SUBJECT, received=NOW - timedelta(hours=1)
    )
    with store.transaction() as tx:
        found = request_of(store, source)
        tx.update("request", found.id, {"state": "done"}, _TEST, read_version=found.version)
    assert end(env) == 0 and request_of(store, source).data["may_answer"] == []


def test_a_sent_message_to_someone_else_or_before_the_ask_or_on_another_thread_does_not_end_it(env):
    ws, cfg, store = env
    action = make_reply(env, received=NOW - timedelta(hours=5), subject=SUBJECT)
    to_other = sent(
        env, to=[named(ANOTHER, ANOTHER_ADDRESS)], subject="Re: " + SUBJECT, received=NOW - timedelta(hours=1)
    )
    before = sent(
        env, to=[named(ASKER, address_of(ASKER))], subject="Re: " + SUBJECT, received=NOW - timedelta(hours=6)
    )
    elsewhere = sent(
        env, to=[named(ASKER, address_of(ASKER))], subject="Lunch on Friday", received=NOW - timedelta(hours=1)
    )
    assert end(env) == 0
    assert all(request_of(store, s).data["may_answer"] == [] for s in (to_other, before, elsewhere))
    assert status(store, action) == "open" and len(reply_lines_of(env)) == 1


def test_a_message_from_someone_else_is_not_the_persons_sent_mail(env):
    ws, cfg, store = env
    action = make_reply(env, received=NOW - timedelta(hours=5), subject=SUBJECT)
    other_text = mail(named(ANOTHER, ANOTHER_ADDRESS), [named(ASKER, address_of(ASKER))], "Re: " + SUBJECT, "Nov 3.")
    with store.transaction() as tx:
        tx.create(
            "source",
            {
                "received_at": (NOW - timedelta(hours=1)).isoformat(),
                "kind": "watched:mailbox",
                "title": SUBJECT,
                "content_hash": watch._keep_text(ws, other_text),
                "trust": "untrusted",
                "watched": {"source": "inbox", "key": "<x@example.com>", "change": "new", "by_you": False},
            },
            _TEST,
        )
    assert end(env) == 0 and status(store, action) == "open"


def test_reading_the_sent_folder_notes_the_candidates_when_the_mail_is_taken_in_and_closes_nothing(tmp_path):
    folder = tmp_path / "sent-mail"
    folder.mkdir()
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    import yaml

    person_id = ws.config(env={}).workspace.user.person
    (ws.config_dir / "watch.yaml").write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "sources": [
                    {
                        "id": "sent",
                        "connector": "folder",
                        "label": "Sent",
                        "first_run": "intake",
                        "author": person_id,
                        "settings": {"path": str(folder)},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    cfg = ws.config(env={"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC"})
    store = Store(ws.db_path, cfg=cfg)
    try:
        with store.transaction() as tx:
            found = tx.get("person", me(cfg))
            tx.update("person", me(cfg), {"how_to_reach": {"email": MY_ADDRESS}}, _TEST, read_version=found.version)
        env = (ws, cfg, store)
        action = make_reply(env, received=NOW - timedelta(days=1), subject=SUBJECT)
        watch.refresh(ws, store, cfg, "sent", NOW - timedelta(hours=3))  # the first read
        (folder / "reply.txt").write_text(
            mail(
                ("The person", MY_ADDRESS), [named(ASKER, address_of(ASKER))], "Re: " + SUBJECT, "Ships on November 3."
            ),
            encoding="utf-8",
        )
        watch.refresh(ws, store, cfg, "sent", NOW)
        assert status(store, action) == "open"
        (request,) = [r for r in store.read().list("request") if r.data.get("may_answer")]
        assert request.data["may_answer"] == [action] and request.data["state"] == "queued"
    finally:
        store.close()


def test_an_answer_from_another_recipient_is_held_for_keep_and_the_line_names_who_gave_it(env):
    ws, cfg, store = env
    action = make_reply(env, received=NOW - timedelta(hours=5), subject=SUBJECT)
    said = "The proofs ship on November 3, I have the schedule."
    text = mail(
        named(ANOTHER, ANOTHER_ADDRESS),
        [named(ASKER, address_of(ASKER)), ("The person", MY_ADDRESS)],
        "Re: " + SUBJECT,
        said,
    )
    body = json.dumps(
        {"summary": "Answered.", "ops": [{"op": "action.close", "id": action, "evidence": {"quote": said}}]}
    )
    set_responder(lambda task: body)
    handed = hand_in(ws, store, pasted=text, now=NOW)
    cs_id = process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=NOW)
    (outcome,) = store.read().get("changeset", cs_id).data["ops"]
    assert outcome["status"] == "held" and status(store, action) == "open"
    (held,) = lines(env, kind="held")
    assert held.held["ask"] == "close" and held.held["record"] == action and held.held["quote"] == said
    assert held.held["reporter"] == ANOTHER["full_name"]
    shown = held_ask.describe(store.read(), People(store, cfg), outcome["op"], reporter=ANOTHER["id"])
    assert shown is not None and shown["reporter"] == ANOTHER["full_name"]
    assert [x.actions for x in reply_lines_of(env)] == [[action]]  # still a line for the person until they keep it


def test_the_notes_prompt_tells_the_model_to_close_a_reply_someone_else_answered():
    prompt = (Path(__file__).parent.parent / "engine/prompts/notes.md").read_text(encoding="utf-8")
    assert "reply_owed" in prompt and "answers what a reply owed asks" in prompt


def test_the_open_list_a_run_reads_marks_a_reply_owed_and_who_asked(env):
    from engine.packet import _open_actions

    ws, cfg, store = env
    action = make_reply(env, received=NOW - timedelta(hours=5), subject=SUBJECT)
    listed = next(
        line for line in _open_actions(store, People(store, cfg)).splitlines() if line.startswith(f"- {action}")
    )
    assert f"reply owed to {ASKER['full_name']}" in listed


@pytest.mark.parametrize(
    "case_id",
    ["list-message-with-a-direct-question-owes-a-reply", "list-newsletter-owes-no-reply"],
)
def test_the_list_evaluation_cases_pass_on_the_stand_in_assistant(case_id, monkeypatch):
    import engine.evaluate as ev
    from tests.conftest import DEMO_A

    load = ev.load_cases
    monkeypatch.setattr(ev, "load_cases", lambda t: [c for c in load(t) if c["id"] == case_id])
    result = ev.evaluate(DEMO_A, stub=True, runs=1, env={}).results[0]
    assert result.passed, (result.missing, result.forbidden)


@pytest.mark.parametrize("line", ["Sent as: mailing list", "Sent as: automatic reply"])
def test_a_newsletter_or_automatic_mail_marked_by_its_connector_still_says_who_wrote_it(line):
    from engine.reply_lines import leading_headers, read_message

    head = "From: Riley Quinn <riley.quinn@example.com>\nTo: me@example.com\nSubject: News\nLabels: INBOX"
    read = read_message(f"{head}\n{line}\n\nHi all,\nHere is the news.")
    assert read is not None and read.sender.email == "riley.quinn@example.com"
    assert (read.subject, read.new_text.strip()) == ("News", "Hi all,\nHere is the news.")
    # A sentence is no header: it opens the message when no empty line stands before it.
    found = leading_headers(f"{head}\nPlease note this: it is late\n\nHi all,")
    assert found is not None and "please note this" not in found[0]
    assert found[1] == "Please note this: it is late\n\nHi all,"
