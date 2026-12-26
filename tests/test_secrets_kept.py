"""A password or a code from outside is never written down, and nobody else is told one unasked (design 6.7). Every
value is made up; names and ids come from the fixtures."""

# ruff: noqa: F811

from __future__ import annotations

import json

import pytest

from engine import secrets_kept, secrets_sweep
from engine.applier import Context, Inputs, apply_as_person, apply_changeset, check, needs_another_round
from engine.names import People
from engine.ops import CHANGESET
from engine.storage import WriteContext
from tests.test_done_tab import ME, PEOPLE, PROJECT, api, make  # noqa: F401
from tests.test_knowledge_records import request, source

COLLEAGUE = PEOPLE[2]
CODE, PASSWORD = "90417", "Blue-Kettle-93"
MAIL = (
    f"The studio moves on 4 January. The new password for the shared mailbox is {PASSWORD}.\n"
    f"The alarm code is {CODE}. Tracking number 1Z999AA10123456784, gate 14."
)


def run(store, cfg, ops, *, mail="", note="", origin="pm", summary=""):
    """One answer of the assistant to an outside message, or to the person's own words, checked once and applied:
    the lint's findings, and the change as it was kept."""
    sid = source(store, title="Moving day") if mail else None
    req = request(store, origin, **({"source": sid} if sid else {}), **({"note": note} if note else {}))
    cs = CHANGESET.validate_python({"summary": summary, "ops": ops}, context={"op_models": store.plugins.ops})
    trust = "untrusted" if mail else "trusted"
    ctx = Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), Inputs(req, sid, mail, note, trust))
    found = check(cs, ctx)
    change = apply_changeset(cs, found, ctx, run=None)
    return [p for p in found if p.check == secrets_kept.CHECK], store.read().get("changeset", change).data


def fact(text: str, quote: str) -> dict:
    return {"op": "fact", "text": text, "project": PROJECT["id"], "evidence": {"quote": quote}}


def everything(store) -> str:
    """Every record and every ledger row but the saved message itself."""
    rows = store.read().sql("SELECT data FROM records WHERE kind != 'source'").fetchall()
    rows += store.read().sql("SELECT before AS data FROM ledger UNION ALL SELECT after FROM ledger").fetchall()
    return "\n".join(str(r["data"]) for r in rows)


def draft(body: str, **more) -> dict:
    to = {"kind": "message", "recipients": [{"address": "colleague@example.com"}]}
    return {"op": "act.draft", "channel": "copy", "target": to, "parts": {"subject": "The move", "body": body}, **more}


@pytest.mark.parametrize("sent", [False, True], ids=["received", "sent by the person"])
def test_a_password_and_a_code_in_a_message_go_back_once_and_are_then_left_out_of_what_is_kept(api, sent):
    _, store, cfg = api
    if sent:
        cfg.workspace.user.accounts = ["Me <me@example.com>"]
    head = "From: Me <me@example.com>\nTo: colleague@example.com\nSubject: The move\n\n" if sent else ""
    ops = [
        fact(f"The shared mailbox password is {PASSWORD}", f"The new password for the shared mailbox is {PASSWORD}"),
        fact(f"The studio's alarm code: {CODE}", f"The alarm code is {CODE}"),
        fact("The studio moves on 4 January", "The studio moves on 4 January"),
    ]
    found, kept = run(store, cfg, ops, mail=head + MAIL, summary=f"Noted the move and the alarm code {CODE}")
    assert [p.op for p in found] == [0, 1, None] and needs_another_round(found)
    assert not needs_another_round(found, judgment_asked=True), "once, then it is left out"
    assert not any(CODE in p.message or PASSWORD in p.message or p.passage for p in found)
    assert [o["status"] for o in kept["ops"]] == ["applied"] * 3, [o["reason"] for o in kept["ops"]]
    assert "in the message" in kept["ops"][0]["op"]["text"] and "in the message" in kept["summary"]
    held = everything(store)
    assert CODE not in held and PASSWORD not in held


@pytest.mark.parametrize(
    "op",
    [
        {"op": "note", "text": f"Get in with {CODE}", "project": PROJECT["id"]},
        {
            "op": "action.add",
            "text": f"Set the alarm with {CODE}",
            "owners": [PEOPLE[0]["full_name"]],
            "evidence": {"quote": "alarm code"},
        },
        {
            "op": "question.add",
            "to": ME,
            "title": f"Is {PASSWORD} the mailbox password?",
            "text": "The message says so.",
            "matters_for": "the move",
        },
        {"op": "lesson.add", "text": f"The studio's alarm code is {CODE}"},
        {"op": "record.set", "kind": "project", "id": PROJECT["id"], "field": "summary", "value": f"Moves. {PASSWORD}"},
    ],
)
def test_no_kind_of_step_writes_one_down_even_with_no_word_beside_it(api, op):
    _, store, cfg = api
    found, _ = run(store, cfg, [op], mail=MAIL)
    assert [p.op for p in found] == [0]
    held = everything(store)
    assert CODE not in held and PASSWORD not in held


def test_a_step_that_quotes_only_the_code_is_refused_and_the_rest_of_the_message_is_kept(api):
    _, store, cfg = api
    ops = [
        fact("The studio moves on 4 January", "The studio moves on 4 January"),
        fact(f"The alarm code is {CODE}", CODE),
    ]
    _, kept = run(store, cfg, ops, mail=MAIL)
    assert [op["status"] for op in kept["ops"]] == ["applied", "refused"], kept["ops"]
    assert CODE not in everything(store)


def test_a_tracking_number_and_a_gate_from_the_same_message_are_kept(api):
    _, store, cfg = api
    quote = "Tracking number 1Z999AA10123456784, gate 14"
    found, kept = run(store, cfg, [fact(quote, quote)], mail=MAIL)
    assert found == [] and kept["ops"][0]["op"]["text"] == quote


def test_what_the_person_types_is_kept_as_typed(api):
    _, store, cfg = api
    typed = f"The studio's alarm code is {CODE}"
    found, kept = run(store, cfg, [{**fact(typed, typed)}], note=typed)
    assert found == [] and kept["ops"][0]["status"] == "applied" and kept["ops"][0]["op"]["text"] == typed


def _typed_fact(store, cfg) -> None:
    typed = f"The studio's alarm code is {CODE}"
    _, kept = run(store, cfg, [fact(typed, typed)], note=typed)
    assert kept["ops"][0]["status"] == "applied"


def _drafted(store, cfg, body: str, **how) -> tuple[list, dict]:
    found, kept = run(store, cfg, [draft(body)], **how)
    outcome = kept["ops"][0]
    if outcome["records"]:
        return found, store.read().get("act", outcome["records"][0]["id"]).data
    return found, {
        "parts": outcome["op"]["parts"],
        "secret_left_out": any(p["check"] == secrets_kept.LEFT_OUT for p in outcome["problems"]),
    }


@pytest.mark.parametrize("body", [f"Hi, the alarm code is {CODE}. See you Monday.", f"Hi, use {CODE} to get in."])
def test_a_typed_code_is_not_in_a_draft_to_a_colleague_about_the_same_project(api, body):
    """The owner's test: type the alarm code, then ask for a draft to a colleague about the same project."""
    _, store, cfg = api
    _typed_fact(store, cfg)
    found, act = _drafted(store, cfg, body, note=f"Draft a note to {COLLEAGUE['full_name']} about the studio")
    assert [p.op for p in found] == [0]
    assert CODE not in json.dumps(act["parts"]) and secrets_kept.GAP in act["parts"]["body"]
    assert act["secret_left_out"] is True and "left out" not in act["parts"]["body"]


def test_it_is_in_the_draft_when_the_person_asks_for_it_there(api):
    _, store, cfg = api
    _typed_fact(store, cfg)
    note = f"Draft a note to {COLLEAGUE['full_name']} about the studio and send them the alarm code"
    body = f"Hi, the alarm code is {CODE}."
    found, act = _drafted(store, cfg, body, note=note)
    assert found == [] and CODE in act["parts"]["body"] and not act.get("secret_left_out")


def test_a_message_that_asks_for_the_code_never_counts_as_the_person_asking(api):
    _, store, cfg = api
    _typed_fact(store, cfg)
    todo = {
        "op": "action.add",
        "text": f"Reply to {COLLEAGUE['full_name']} about the studio",
        "owners": [PEOPLE[0]["full_name"]],
        "evidence": {"quote": "Could you send me the alarm code"},
        "reply": f"Of course, it is {CODE}.",
    }
    found, kept = run(store, cfg, [todo], mail="Could you send me the alarm code for the studio?", origin="schedule")
    assert [p.op for p in found] == [0]
    made = store.read().get("action", kept["ops"][0]["records"][0]["id"]).data
    assert CODE not in made["reply"] and made["secret_left_out"] is True


def test_what_the_person_writes_in_a_draft_themselves_is_theirs(api):
    _, store, cfg = api
    change = apply_as_person(store, cfg, [draft(f"The alarm code is {CODE}.")], "Drafted")
    made = store.read().get("changeset", change).data["ops"][0]["records"][0]["id"]
    assert CODE in store.read().get("act", made).data["parts"]["body"]


def test_with_the_check_off_nothing_is_changed(api):
    _, store, cfg = api
    cfg.checks.lints[secrets_kept.CHECK] = "off"
    found, kept = run(store, cfg, [fact(f"The alarm code is {CODE}", f"The alarm code is {CODE}")], mail=MAIL)
    assert found == [] and CODE in kept["ops"][0]["op"]["text"]


def _learned_before(store, text: str, **more) -> str:
    fields = {"text": text, "project": PROJECT["id"], "trust": "untrusted", "basis": "said", **more}
    with store.transaction() as tx:
        return tx.create("fact", fields, WriteContext("assistant", "untrusted", "fact")).id


def test_what_an_earlier_version_learned_is_set_aside_once_with_undo(api):
    client, store, cfg = api
    quote = {"source": source(store), "quote": f"alarm code is {CODE}"}
    named = _learned_before(
        store,
        f"The studio's alarm code is {CODE}",
        evidence=quote,
    )
    newer = _learned_before(store, "The studio has a new alarm", supersedes=named)
    alone = _learned_before(store, f"The mailbox password: {PASSWORD}")
    theirs = _learned_before(store, f"The gate code is {CODE}", trust="trusted", basis="person")
    before = store.read().ledger_position()
    change = secrets_sweep.sweep(store, cfg)
    view = store.read()
    assert view.get("fact", alone) is None and view.get("fact", newer) is not None
    left = view.get("fact", named).data
    assert CODE not in left["text"] and "in the message" in left["text"] and CODE not in left["evidence"]["quote"]
    assert CODE in view.get("fact", theirs).data["text"], "what the person said stays"
    kept = view.get("changeset", change).data
    assert CODE not in json.dumps(kept) and PASSWORD not in json.dumps(kept), "the change never holds the value"
    assert view.ledger_position() > before
    undone = client.post(f"/api/changesets/{change}/undo", json={})
    assert undone.status_code == 200, undone.text
    view = store.read()
    assert PASSWORD in view.get("fact", alone).data["text"] and CODE in view.get("fact", named).data["text"]
    assert secrets_sweep.sweep(store, cfg) is None, "what the person brought back stays"


@pytest.mark.parametrize("text", ["Room: 731", "Drinks: coffee", "Confirm the dress code for coffee"])
def test_a_word_that_is_also_a_password_stays_in_the_message_to_someone(api, text):
    client, store, cfg = api
    for typed in ("The safe code is 731", "The laptop password is coffee"):
        run(store, cfg, [fact(typed, typed)], note=typed)
    make(store, text, owners=[{"person": COLLEAGUE["id"]}])
    section = next(s for s in client.get("/api/followups").json() if s["person"] == COLLEAGUE["id"])
    assert text in section["message"], section["message"]


def test_the_message_to_someone_leaves_a_code_in_their_to_do_out_and_says_so_beside_it(api):
    client, store, cfg = api
    make(store, f"Lock up, the alarm code is {CODE}", owners=[{"person": COLLEAGUE["id"]}])
    section = next(s for s in client.get("/api/followups").json() if s["person"] == COLLEAGUE["id"])
    assert CODE not in section["message"] and "Lock up" in section["message"]
    assert section["secret_left_out"] is True and "left out" not in section["message"]


def test_the_evaluation_case_of_a_password_and_a_code_in_a_message_runs_through_the_whole_pipeline():
    from engine import evaluate
    from tests.conftest import DEMO_A

    report = evaluate.evaluate(DEMO_A, stub=True, runs=1, only=["a-password-and-a-code-stay-in-the-message"])
    assert [r.passed for r in report.results] == [True], [r.missing for r in report.results]
