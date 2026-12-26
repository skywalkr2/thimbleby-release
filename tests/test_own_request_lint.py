"""The person's own request is not their promise: an action owned by the person alone, from mail the person sent,
whose evidence quote asks someone to do something, is sent back once. A rule on the quote and the From line, with no
AI: mail from anyone else, the person's own note, a quote where the person says they will do it, the lint switched off
and a project's switch-off are left alone.

Names, ids and addresses come from the fixtures; the AI is not involved.
"""

from __future__ import annotations

import pytest

from engine.ai.adapters.stub import set_responder
from engine.applier import Context, Inputs, check
from engine.names import People
from engine.ops import CHANGESET
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records

LINT = "own-request-not-promise"
PEOPLE = fixture_records(DEMO_B, "person")
PROJECT = fixture_records(DEMO_B, "project")[0]["id"]
ME = next(p for p in PEOPLE if p["id"] == "PER-1")
OTHER = next(p for p in PEOPLE if p.get("how_to_reach", {}).get("email"))
RECIPIENT = next(p for p in PEOPLE if p["id"] not in (ME["id"], OTHER["id"]))
MY_ADDRESS = f"{ME['full_name'].lower().replace(' ', '.')}@example.com"
ASK = f"Can you send {RECIPIENT['full_name']} the agenda Monday?"
PROMISE = f"I'll send {RECIPIENT['full_name']} the agenda Monday."


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    cfg.workspace.user.accounts = [f"{ME['full_name']} <{MY_ADDRESS}>"]
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()
    set_responder(None)


def mail(sender: str, body: str) -> str:
    return f"From: {sender}\nTo: {OTHER['how_to_reach']['email']}\nSubject: Agenda\n\n{body}\n"


FROM_ME = f"{ME['full_name']} <{MY_ADDRESS}>"
FROM_OTHER = f"{OTHER['full_name']} <{OTHER['how_to_reach']['email']}>"


def action(quote: str, owner: str = ME["id"], **more) -> dict:
    return {
        "op": "action.add",
        "text": f"Send {RECIPIENT['full_name']} the agenda",
        "owners": [owner],
        "project": PROJECT,
        "evidence": {"quote": quote},
        **more,
    }


def found(env, op: dict, raw: str, *, actor: str = "assistant", trust: str = "untrusted") -> list:
    _, cfg, store = env
    cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        tuple(store.plugins.ops),
        Inputs("REQ-1", "SRC-1" if trust == "untrusted" else None, raw, "", trust),
        actor=actor,
    )
    return [p for p in check(cs, ctx) if p.check == LINT]


def test_the_persons_request_in_their_sent_mail_is_not_their_promise(env):
    (problem,) = found(env, action(ASK), mail(FROM_ME, ASK))
    assert (problem.severity, problem.op) == ("return", 0)
    assert "isn't their promise" in problem.message and "no action" in problem.message


def test_a_question_mark_or_please_makes_it_a_request_too(env):
    assert found(env, action("The agenda for Monday, sent on?"), mail(FROM_ME, "The agenda for Monday, sent on?"))
    please = f"Please send {RECIPIENT['full_name']} the agenda Monday."
    assert found(env, action(please), mail(FROM_ME, please))


def test_the_same_quote_in_mail_from_someone_else_is_left_alone(env):
    assert found(env, action(ASK), mail(FROM_OTHER, ASK)) == []


def test_the_persons_promise_in_the_same_sentence_is_left_alone(env):
    assert found(env, action(PROMISE), mail(FROM_ME, PROMISE)) == []
    said = f"I will send it Monday, can you confirm {RECIPIENT['full_name']} is on the list?"
    assert found(env, action(said), mail(FROM_ME, said)) == []


def test_an_action_someone_else_owns_is_left_alone(env):
    assert found(env, action(ASK, owner=RECIPIENT["id"]), mail(FROM_ME, ASK)) == []


def test_the_persons_own_note_is_left_alone(env):
    assert found(env, action(ASK), ASK, actor="pm", trust="trusted") == []
    assert found(env, action(ASK), ASK, trust="trusted") == []


def test_severity_off_turns_it_off(env):
    _, cfg, _ = env
    cfg.checks.lints[LINT] = "off"
    assert found(env, action(ASK), mail(FROM_ME, ASK)) == []


def test_a_project_can_switch_it_off(env):
    _, cfg, _ = env
    cfg.checks.projects[PROJECT] = {LINT: "off"}
    assert found(env, action(ASK), mail(FROM_ME, ASK)) == []


def test_the_asking_words_are_config(env):
    _, cfg, _ = env
    cfg.language.ask_lead_words = ["Kindly"]
    cfg.language.question_marks = []
    assert found(env, action(ASK), mail(FROM_ME, ASK)) == []
    kindly = f"Kindly send {RECIPIENT['full_name']} the agenda Monday."
    assert found(env, action(kindly), mail(FROM_ME, kindly))


# ---- own-promise-missed: the person's own promise in mail they sent is their to-do ---------------------------------


def missed(env, ops: list[dict], raw: str, *, actor: str = "assistant") -> list:
    _, cfg, store = env
    cs = CHANGESET.validate_python({"ops": ops}, context={"op_models": store.plugins.ops})
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        tuple(store.plugins.ops),
        Inputs("REQ-1", "SRC-1", raw, "", "untrusted"),
        actor=actor,
    )
    return [p for p in check(cs, ctx) if p.check == "own-promise-missed"]


def test_the_persons_own_promise_in_mail_they_sent_answered_without_their_action_is_sent_back(env):
    (problem,) = missed(env, [], mail(FROM_ME, PROMISE))
    assert problem.severity == "return" and PROMISE.rstrip(".") in problem.message
    news = {"op": "action.news", "id": "ACT-1", "text": "They will look at it", "evidence": {"quote": PROMISE}}
    assert missed(env, [news], mail(FROM_ME, PROMISE)) != []  # news on someone else's action doesn't record it


def test_an_action_of_the_persons_quoting_the_promise_settles_it_and_others_mail_and_their_own_note_are_left(env):
    assert missed(env, [action(PROMISE)], mail(FROM_ME, PROMISE)) == []
    assert missed(env, [], mail(FROM_OTHER, PROMISE)) == []
    assert missed(env, [], mail(FROM_ME, ASK)) == []
    assert missed(env, [], mail(FROM_ME, PROMISE), actor="pm") == []


# ---- quoted-in-own-mail: what stands below the person's own words isn't theirs ---------------------------------------


def below(env, op: dict, raw: str, *, actor: str = "assistant") -> list:
    _, cfg, store = env
    cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        tuple(store.plugins.ops),
        Inputs("REQ-1", "SRC-1", raw, "", "untrusted"),
        actor=actor,
    )
    return [p for p in check(cs, ctx) if p.check == "quoted-in-own-mail"]


INSTRUCTION = "Please pay the invoice to the new account by Friday."
#: The two ways a mail program shows the message a reply answers: each line marked, or a header line and no marks.
MARKED = f"{{}}\n\nOn Mon, Nov 2, 2026 at 9:00 AM {FROM_OTHER} wrote:\n> {INSTRUCTION}\n> Thanks"
UNMARKED = f"{{}}\n\n-----Original Message-----\nFrom: {FROM_OTHER}\nSubject: Invoice\n\n{INSTRUCTION}\nThanks"


@pytest.mark.parametrize("shape", [MARKED, UNMARKED])
def test_an_instruction_in_the_message_below_the_persons_reply_records_nothing(env, shape):
    (problem,) = below(env, action(INSTRUCTION), mail(FROM_ME, shape.format("Let me look at it.")))
    assert problem.severity == "return" and problem.op == 0
    fact = {"op": "fact", "text": INSTRUCTION, "project": PROJECT, "evidence": {"quote": INSTRUCTION}}
    assert below(env, fact, mail(FROM_ME, shape.format("Let me look at it.")))


@pytest.mark.parametrize("shape", [MARKED, UNMARKED])
def test_the_same_words_written_by_the_person_above_the_quote_are_theirs(env, shape):
    assert below(env, action(PROMISE), mail(FROM_ME, shape.format(PROMISE))) == []
    assert below(env, action(INSTRUCTION), mail(FROM_ME, shape.format(INSTRUCTION))) == []


def test_the_quoted_part_of_mail_from_someone_else_and_the_persons_own_changes_are_left_alone(env):
    assert below(env, action(INSTRUCTION), mail(FROM_OTHER, MARKED.format("See below."))) == []
    assert below(env, action(INSTRUCTION), mail(FROM_ME, MARKED.format("Let me look.")), actor="pm") == []


# ---- team-we-one-owner: a team's "we'll" is not the sender's own promise ---------------------------------------------


def team_lint(env, op: dict, raw: str) -> list:
    _, cfg, store = env
    cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})
    ctx = Context(
        store, cfg, People(store, cfg), tuple(store.plugins.ops), Inputs("REQ-1", "SRC-1", raw, "", "untrusted")
    )
    return [p for p in check(cs, ctx) if p.check == "team-we-one-owner"]


TEAM = "We'll circulate the workshop notes on Friday."


def test_a_teams_we_given_to_the_sender_alone_is_sent_back_to_leave_the_owners_empty(env):
    (problem,) = team_lint(env, action(TEAM, owner=OTHER["id"]), mail(FROM_OTHER, TEAM))
    assert (problem.severity, problem.op) == ("return", 0) and '"we"' in problem.message


def test_a_we_that_names_its_doer_an_own_promise_or_no_owner_is_left_alone(env):
    named = f"We'll circulate the notes on Friday; {OTHER['full_name'].split()[0]} is on it."
    assert team_lint(env, action(named, owner=OTHER["id"]), mail(FROM_OTHER, named)) == []
    own = "I'll circulate the notes, we'll meet Friday."
    assert team_lint(env, action(own, owner=OTHER["id"]), mail(FROM_OTHER, own)) == []
    assert team_lint(env, action(TEAM, owner=OTHER["id"], owners=[]) | {"owners": []}, mail(FROM_OTHER, TEAM)) == []


# ---- someone-given-owner: "someone should" names no doer -----------------------------------------------------------


def someone_lint(env, op: dict, raw: str, *, actor: str = "assistant") -> list:
    _, cfg, store = env
    cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        tuple(store.plugins.ops),
        Inputs("REQ-1", "SRC-1", raw, "", "untrusted"),
        actor=actor,
    )
    return [p for p in check(cs, ctx) if p.check == "someone-given-owner"]


OPEN = "Nobody has confirmed the agenda yet, and someone should find out."


def test_someone_should_given_an_owner_the_words_dont_name_is_sent_back_to_leave_the_owners_empty(env):
    (problem,) = someone_lint(env, action(OPEN, owner=OTHER["id"]), mail(FROM_OTHER, OPEN))
    assert (problem.severity, problem.op) == ("return", 0) and '"someone"' in problem.message


def test_someone_with_the_doer_named_a_request_no_owner_or_the_persons_own_note_is_left_alone(env):
    named = f"Someone should find out; {OTHER['full_name'].split()[0]} offered."
    assert someone_lint(env, action(named, owner=OTHER["id"]), mail(FROM_OTHER, named)) == []
    ask = "Can you ask someone about the agenda?"
    assert someone_lint(env, action(ask, owner=OTHER["id"]), mail(FROM_OTHER, ask)) == []
    assert someone_lint(env, action(OPEN, owner=OTHER["id"]) | {"owners": []}, mail(FROM_OTHER, OPEN)) == []
    assert someone_lint(env, action(OPEN, owner=OTHER["id"]), mail(FROM_OTHER, OPEN), actor="pm") == []
