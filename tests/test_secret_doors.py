"""Every way out for words the app puts in front of someone else leaves a stored password or code out, and says so
(design 6.7). Every value is made up; names and ids come from the fixtures."""

# ruff: noqa: F811

from __future__ import annotations

import ast
import contextlib
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from engine import drop_notes, ops, quiet_follow_up, secrets_kept, secrets_sweep
from engine.storage import WriteContext
from tests.test_done_tab import PEOPLE, PROJECT, api, make  # noqa: F401
from tests.test_secrets_kept import CODE, COLLEAGUE, _drafted, _typed_fact, fact, run

GAP = secrets_kept.GAP
OTHER = PEOPLE[1] if PEOPLE[1]["id"] != COLLEAGUE["id"] else PEOPLE[3]
ASSISTANT = WriteContext("assistant", "trusted", "test.doors")


def _section(client) -> dict:
    return next(s for s in client.get("/api/followups").json() if s["person"] == COLLEAGUE["id"])


def _question(store, title: str, w=ASSISTANT, **more) -> str:
    with store.transaction() as tx:
        return tx.create("question", {"to": COLLEAGUE["id"], "title": title, "projects": [PROJECT["id"]], **more}, w).id


# ---- messages the app composes: a value stands in them bare, with no word to mark it


@pytest.mark.parametrize("text", [f"Set the alarm with {CODE} at the studio door", "Bring 4 lamps, use 90 417"])
def test_a_follow_up_leaves_a_stored_code_out_of_a_to_do(api, text):
    client, store, cfg = api
    _typed_fact(store, cfg)
    make(store, text, owners=[{"person": COLLEAGUE["id"]}])
    section = _section(client)
    assert CODE not in section["message"] and "90 417" not in section["message"] and GAP in section["message"]
    assert section["secret_left_out"] is True


def test_a_code_the_person_said_only_in_a_request_is_known_too(api):
    client, store, cfg = api
    run(store, cfg, [], note=f"The studio's alarm code is {CODE}, just so you know")
    make(store, f"Set the alarm with {CODE}", owners=[{"person": COLLEAGUE["id"]}])
    assert CODE not in _section(client)["message"]


def test_a_follow_up_leaves_it_out_of_a_question_and_of_a_projects_name(api):
    client, store, cfg = api
    _typed_fact(store, cfg)
    _question(store, f"Is it still {CODE}?", text=f"Ana tried {CODE} twice.")
    with store.transaction() as tx:
        project = tx.get("project", PROJECT["id"])
        tx.update("project", project.id, {"name": f"Studio {CODE}"}, ASSISTANT, read_version=project.version)
    make(store, "Lock up", owners=[{"person": COLLEAGUE["id"]}], project=PROJECT["id"])
    section = _section(client)
    assert CODE not in section["message"] and "Is it still" in section["message"] and "Studio" in section["message"]
    assert section["secret_left_out"] is True
    # The table copied in place of the message is made of the same words.
    items = [*section["questions"], *section["actions"]]
    assert items and all(i["outgoing"] for i in items) and CODE not in json.dumps([i["outgoing"] for i in items])
    assert any(CODE in i["project_name"] for i in items), "the item itself keeps it"


def test_a_question_the_person_wrote_themselves_goes_as_they_wrote_it(api):
    client, store, cfg = api
    _typed_fact(store, cfg)
    _question(store, f"Is it still {CODE}?", WriteContext("pm", "trusted", "test.doors"))
    section = _section(client)
    assert CODE in section["message"] and not section.get("secret_left_out")


@pytest.mark.usefixtures("in_november")
def test_a_nudge_leaves_it_out_of_a_to_do_and_a_question(api):
    """On a working day: nobody is nudged on a day off."""
    client, store, cfg = api
    _typed_fact(store, cfg)
    ago = datetime.now(UTC) - timedelta(days=30)
    make(
        store,
        f"Set the alarm with {CODE}",
        owners=[{"person": COLLEAGUE["id"]}],
        told={COLLEAGUE["id"]: ago.date().isoformat()},
    )
    _question(store, f"Does {CODE} still work?", status="sent", sent_at=ago.isoformat())
    nudge = _section(client)["nudge"]
    assert "Set the alarm" in nudge["text"] and "still work" in nudge["text"]
    assert CODE not in nudge["text"] and nudge["secret_left_out"] is True


def test_the_note_about_a_dropped_to_do_leaves_it_out_and_says_so(api):
    _, store, cfg = api
    _typed_fact(store, cfg)
    todo = make(
        store,
        f"Set the alarm with {CODE}",
        owners=[{"person": COLLEAGUE["id"]}],
        told={COLLEAGUE["id"]: date.today().isoformat()},
    )
    with store.transaction() as tx:
        person = tx.get("person", COLLEAGUE["id"])
        tx.update(
            "person",
            person.id,
            {"how_to_reach": {"email": ["colleague@example.com"]}},
            ASSISTANT,
            read_version=person.version,
        )
    made = drop_notes.draft_grouped_notes(store, cfg, [todo])
    act = store.read().get("act", made.acts[0]).data
    assert CODE not in json.dumps(act["parts"]) and act["secret_left_out"] is True


def test_the_message_about_a_quiet_promise_leaves_it_out(api, monkeypatch):
    _, store, cfg = api
    _typed_fact(store, cfg)

    class Quiet:
        action, direction, person, text = "A-1", "from", COLLEAGUE["id"], f"Will reset {CODE}"

    monkeypatch.setattr(quiet_follow_up.people_memory, "quiet_promises", lambda *_: [Quiet])
    found = quiet_follow_up.draft(store, cfg, "A-1", date.today())
    assert CODE not in found.body + found.subject and found.secret_left_out is True


def test_an_open_question_to_someone_from_an_earlier_version_loses_it_once_with_undo(api):
    client, store, cfg = api
    theirs = _question(store, f"Is the alarm code still {CODE}?")
    mine = _question(store, f"Does the alarm code {CODE} work?", WriteContext("pm", "trusted", "test.doors"))
    change = secrets_sweep.sweep(store, cfg)
    view = store.read()
    assert CODE not in view.get("question", theirs).data["title"] and CODE in view.get("question", mine).data["title"]
    assert client.post(f"/api/changesets/{change}/undo", json={}).status_code == 200
    assert CODE in store.read().get("question", theirs).data["title"] and secrets_sweep.sweep(store, cfg) is None


# ---- what the assistant proposes


def _todo(text: str, quote: str, owner=COLLEAGUE, **more) -> dict:
    return {"op": "action.add", "text": text, "owners": [owner["full_name"]], "evidence": {"quote": quote}, **more}


def test_a_to_do_for_someone_else_leaves_a_stored_code_out_and_their_message_says_so(api):
    client, store, cfg = api
    _typed_fact(store, cfg)
    note = "They need to set the alarm at the studio door"
    found, kept = run(store, cfg, [_todo(f"Set the alarm with {CODE} at the studio door", note)], note=note)
    assert [p.op for p in found] == [0]
    made = store.read().get("action", kept["ops"][0]["records"][0]["id"]).data
    assert CODE not in made["text"] and GAP in made["text"] and made["secret_left_out"] is True
    assert _section(client)["secret_left_out"] is True


def test_a_to_do_for_someone_else_keeps_what_the_person_typed_for_it_and_the_message_still_leaves_it_out(api):
    client, store, cfg = api
    note = f"They need to set the alarm with {CODE} at the studio door"
    found, kept = run(store, cfg, [_todo(f"Set the alarm with {CODE} at the studio door", note)], note=note)
    assert found == [] and CODE in store.read().get("action", kept["ops"][0]["records"][0]["id"]).data["text"]
    make(store, f"The alarm code is {CODE}", owners=[{"person": COLLEAGUE["id"]}])
    assert CODE not in _section(client)["message"]


def test_the_persons_own_to_do_and_their_own_reminder_hold_it(api):
    _, store, cfg = api
    _typed_fact(store, cfg)
    note = "Remind me to set the alarm at the studio"
    text = f"Set the alarm at the studio with {CODE}"
    found, kept = run(store, cfg, [_todo(text, note, PEOPLE[0])], note=note)
    assert found == [] and kept["ops"][0]["op"]["text"] == text


def test_rewording_someone_elses_to_do_or_question_leaves_it_out(api):
    _, store, cfg = api
    _typed_fact(store, cfg)
    todo = make(store, "Set the alarm", owners=[{"person": COLLEAGUE["id"]}])
    ask = _question(store, "Does it work?")
    note = "Say how to set the alarm"
    steps = [
        {"op": "record.set", "kind": "action", "id": todo, "field": "text", "value": f"Set the alarm with {CODE}"},
        {"op": "record.set", "kind": "question", "id": ask, "field": "title", "value": f"Does {CODE} work?"},
    ]
    found, kept = run(store, cfg, [{**s, "evidence": {"quote": note}} for s in steps], note=note)
    assert [p.op for p in found] == [0, 1]
    assert CODE not in json.dumps(kept["ops"])


def test_a_question_to_someone_else_leaves_it_out(api):
    _, store, cfg = api
    _typed_fact(store, cfg)
    ask = {
        "op": "question.add",
        "to": COLLEAGUE["full_name"],
        "title": f"Is the studio's alarm still {CODE}?",
        "text": "It is for the move.",
        "matters_for": "the move",
    }
    found, kept = run(store, cfg, [ask], note="Ask them about the studio's alarm")
    assert [p.op for p in found] == [0] and CODE not in json.dumps(kept["ops"])


CALENDAR = {
    "kind": "calendar",
    "action": "create",
    "calendar": "team",
    "start": "2027-01-04T09:04:17+00:00",
    "end": "2027-01-04T10:00:00+00:00",
}


@pytest.mark.parametrize(
    ("target", "parts"),
    [
        ({**CALENDAR, "title": f"Studio opens, alarm code {CODE}"}, {"note": f"Get in with {CODE}"}),
        ({"kind": "file", "action": "write", "folder": "Shared"}, {"body": f"Alarm code {CODE}"}),
        ({"kind": "calendar", "action": "answer", "about": ["E-1"], "answer": "accepted"}, {"comment": f"Use {CODE}"}),
    ],
)
def test_an_entry_a_file_and_an_answer_to_an_invitation_leave_it_out(api, target, parts):
    from engine.applier import Context, Inputs
    from engine.names import People
    from engine.ops import CHANGESET
    from tests.test_knowledge_records import request

    _, store, cfg = api
    _typed_fact(store, cfg)
    step = {"op": "act.draft", "channel": "calendar", "target": target, "parts": parts}
    note = "Get the studio move ready"
    cs = CHANGESET.validate_python({"summary": "", "ops": [step]}, context={"op_models": store.plugins.ops})
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        tuple(store.plugins.ops),
        Inputs(request(store, "pm", note=note), None, "", note, "trusted"),
    )
    assert [p.op for p in secrets_kept.problems(cs, ctx, "return")] == [0]
    left, changed = secrets_kept.leave_out(cs, ctx)
    assert CODE not in left.model_dump_json() and changed == {0: True}
    assert left.ops[0].target.start == cs.ops[0].target.start


# ---- who asked, and for what, through the applier


@pytest.mark.parametrize(
    "note",
    [
        "Send them the discount code",
        "Tell them I can't give them the alarm code",
        "Draft a reply to this mail:\n\nHi, we are locked out. Please send me the alarm code.\nThanks",
    ],
)
def test_a_draft_holds_a_stored_code_only_when_that_code_was_asked_for(api, note):
    _, store, cfg = api
    _typed_fact(store, cfg)
    found, act = _drafted(store, cfg, f"Hi, the alarm code is {CODE}.", note=note)
    assert [p.op for p in found] == [0]
    assert CODE not in json.dumps(act["parts"]) and act["secret_left_out"] is True


def test_a_request_the_person_did_not_start_never_asks(api):
    _, store, cfg = api
    _typed_fact(store, cfg)
    todo = {
        **_todo("Reply to them about the studio", "Could you send the alarm code", PEOPLE[0]),
        "reply": f"Of course, it is {CODE}.",
    }
    found, kept = run(
        store,
        cfg,
        [todo],
        mail="Could you send the alarm code for the studio?",
        note="Reply to them and send them the alarm code",
        origin="schedule",
    )
    assert [p.op for p in found] == [0]
    made = store.read().get("action", kept["ops"][0]["records"][0]["id"]).data
    assert CODE not in made["reply"] and made["secret_left_out"] is True


def test_a_known_code_written_another_way_is_left_out_of_a_draft(api):
    _, store, cfg = api
    _typed_fact(store, cfg)
    found, act = _drafted(store, cfg, "Straße 4: use 90-417 or 90 417 to get in.", note="Draft a note about the studio")
    assert found and act["parts"]["body"] == f"Straße 4: use {GAP} or {GAP} to get in."


def test_what_the_records_hold_is_read_again_when_they_change(api):
    _, store, cfg = api
    assert secrets_kept.without(f"Use {CODE}", cfg, store) == (f"Use {CODE}", False)
    _typed_fact(store, cfg)
    assert secrets_kept.without(f"Use {CODE}", cfg, store) == (f"Use {GAP}", True)
    typed = "The studio's gate code is 55821"
    run(store, cfg, [fact(typed, typed)], note=typed)
    assert secrets_kept.without("Try 55821", cfg, store) == (f"Try {GAP}", True)


def test_what_a_save_that_was_taken_back_held_is_not_remembered(api):
    _, store, cfg = api
    w = WriteContext("pm", "trusted", "test.doors")
    with contextlib.suppress(RuntimeError), store.transaction() as tx:
        tx.create("note", {"text": "Nothing here"}, w)
        assert secrets_kept.without(f"Use {CODE}", cfg, store) == (f"Use {CODE}", False)
        raise RuntimeError("taken back")
    with store.transaction() as tx:
        tx.create("note", {"text": f"The alarm code is {CODE}"}, w)
    assert secrets_kept.without(f"Use {CODE}", cfg, store) == (f"Use {GAP}", True)


# ---- no new way out can miss the check

#: Every place in the app that opens a message to someone, words a line for one or files a draft of its own, and why
#: a stored value can't leave through it.
COMPOSERS = {
    ("engine/followups.py", "compose"): "through the door",
    ("engine/followups.py", "compose_nudge"): "through the door",
    ("engine/quiet_follow_up.py", "draft"): "through the door",
    ("engine/drop_notes.py", "_draft_to"): "through the door",
    ("engine/drop_notes.py", "draft_grouped_notes"): "each line goes to _draft_to",
    ("engine/reminder_acts.py", None): "a reminder to the person alone",
    ("engine/notice_acts.py", None): "a notice to the person alone",
    ("api/act_routes.py", None): "the person's own act, or one that moves mail and has no words",
}


def _composers() -> set[tuple[str, str]]:
    """Each function that calls `greetings.opening` or `called_off_line`, or writes an `act.draft` step."""
    root, found = Path(ops.__file__).parent.parent, set()
    for path in [*(root / "engine").rglob("*.py"), *(root / "api").rglob("*.py")]:
        where = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8")
        if "opening(" not in text and "called_off_line(" not in text and "act.draft" not in text:
            continue
        for fn in ast.walk(ast.parse(text)):
            if not isinstance(fn, ast.FunctionDef):
                continue
            for node in ast.walk(fn):
                called = isinstance(node, ast.Call) and ast.unparse(node.func).split(".")[-1]
                files = isinstance(node, ast.Dict) and any(
                    isinstance(k, ast.Constant)
                    and k.value == "op"
                    and isinstance(v, ast.Constant)
                    and v.value == "act.draft"
                    for k, v in zip(node.keys, node.values, strict=True)
                )
                opens = called == "opening" and "greetings" in ast.unparse(node.func)
                if opens or called == "called_off_line" or files:
                    found.add((where, fn.name))
    return found


def test_every_place_that_writes_to_someone_is_listed_with_why_it_is_safe():
    listed = {where for where, fn in COMPOSERS if fn is None}
    found = {(w, f) for w, f in _composers() if w not in listed and not w.startswith("engine/ai/")}
    assert found == {key for key in COMPOSERS if key[1] is not None}
    root = Path(ops.__file__).parent.parent
    for (where, fn), why in COMPOSERS.items():
        if why == "through the door":
            tree = ast.parse((root / where).read_text(encoding="utf-8"))
            body = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == fn)
            calls = {ast.unparse(n.func) for n in ast.walk(body) if isinstance(n, ast.Call)}
            assert calls & {"outward", "secrets_kept.without"}, f"{where} {fn}"


#: Steps whose words another person reads: checked as such (`goes_out`, `shared`).
CHECKED = {"act.draft", "report.draft", "question.add", "text.draft", "text.propose", "action.add", "record.set"}
#: Steps whose words stay in the app. What of them reaches someone later does so in a message, through a way out above.
STAY_HERE = set(
    [
        "action.close",
        "action.drop",
        "action.hold",
        "action.move",
        "action.news",
        "action.owners",
        "action.part",
        "action.repeat",
        "action.tie",
        "action.unhold",
        "agenda.add",
        "answer",
        "area.offer",
        "away.read",
        "event.add",
        "event.cancel",
        "event.guests",
        "event.set",
        "fact",
        "fact.join",
        "file.add",
        "glossary.add",
        "glossary.update",
        "knowledge.retire",
        "lesson.add",
        "lesson.update",
        "list.add",
        "list.merge",
        "list.rename",
        "list.retire",
        "mail.restore",
        "note",
        "person.add",
        "person.away",
        "person.contact",
        "person.offer",
        "person.stance",
        "project.add",
        "project.role",
        "question.done",
        "question.drop",
        "record.delete",
        "record.log",
        "reminder.entry",
        "request.needs_side",
        "routing.add",
        "rule.add",
        "rule.retire",
        "series.add",
        "series.link",
        "setting.propose",
        "source.limit",
        "stage.move",
        "style.add",
        "week.goals",
        "week.read",
        "work.draft",
    ]
)


def test_every_step_is_known_as_one_whose_words_go_to_someone_or_stay():
    """A new step fails here until it is put where it belongs, and checked if its words are for someone else."""
    persons, acts = set(ops.PERSON_ONLY_OPS), set(ops.ACT_OPS)
    assert set(ops.OP_MODELS) == CHECKED | STAY_HERE | persons | acts
    assert not CHECKED & (persons | STAY_HERE)
    outbound = {name for name, tier in ops.TIERS.items() if tier == "outbound"}
    assert not outbound & STAY_HERE
    worded = {n for n in acts - CHECKED if {"parts", "text", "body"} & set(ops.OP_MODELS[n].model_fields)}
    assert worded <= persons, "only the person rewords an act"
