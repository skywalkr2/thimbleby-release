"""In mail from someone else, "I" is the sender (S-1296): a project added on the sender's words about their own work
goes back once (`senders-own-project`), a judgment lint whose second answer stands. The person's own note and mail they
sent are their words, and are left alone."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from engine.applier import JUDGMENT_LINTS, Context, Inputs, check
from engine.names import People
from engine.ops import CHANGESET
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

LINT = "senders-own-project"
_SETUP = WriteContext(actor="pm", trust="trusted", op="test.senders_own")
SENDERS_WORDS = "I finished the first draft of Harbor Notes last night"


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path)
    yield ws, cfg, store
    store.close()


def request(store, origin: str) -> str:
    with store.transaction() as tx:
        made = tx.create(
            "request",
            {"task": "notes", "origin": origin, "state": "running", "created_at": datetime.now(UTC).isoformat()},
            _SETUP,
        )
    return made.id


def problems(env, origin: str, quote: str = SENDERS_WORDS, *, trust: str = "untrusted", actor: str = "assistant"):
    _, cfg, store = env
    op = {"op": "project.add", "name": "Harbor Notes", "evidence": {"quote": quote}}
    cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})
    inputs = Inputs(request(store, origin), None, quote, quote, trust)
    ctx = Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), inputs, actor=actor)
    return [p for p in check(cs, ctx) if p.check == LINT]


def test_a_project_on_the_senders_own_words_in_someone_elses_mail_goes_back_once(env):
    found = problems(env, "input")
    assert [(p.op, p.severity) for p in found] == [(0, "return")]
    assert '"I" is the sender' in found[0].message
    assert LINT in JUDGMENT_LINTS, "a judgment lint: the assistant's second answer stands"


def test_the_persons_own_note_saying_i_is_their_own_project(env):
    assert problems(env, "pm", trust="trusted") == []


def test_a_project_named_without_the_senders_i_is_left_alone(env):
    assert problems(env, "input", "The Harbor Notes plan opens in March") == []


def test_a_project_the_person_adds_themselves_is_never_sent_back(env):
    assert problems(env, "input", actor="pm") == []


# ---- S-1295: a business on file is never held as a person to add ---------------------------------------------------


def test_a_held_add_naming_a_business_on_file_is_set_aside_and_its_to_do_comes_in_without_it(env):
    """A shop the person already has on file, proposed from its own mail as a new person, never reaches the list of
    people to add: it is set aside as a no would set it aside, with no answer recorded for the person, and the to-do it
    was on comes in owned by the rest."""
    from engine.applier import BUSINESS_ON_FILE
    from tests.conftest import fixture_records
    from tests.test_knowledge_records import apply, source

    _, cfg, store = env
    shop = fixture_records(DEMO_B, "organization")[-1]["name"]
    other = next(p for p in fixture_records(DEMO_B, "person") if p.get("team") and p["id"] != "PER-1")
    signals = len(store.read().list("signal"))
    ops = [
        {"op": "person.add", "full_name": shop, "role": "sends the order notices"},
        {
            "op": "action.add",
            "text": "Pay the order",
            "owners": [other["id"], shop],
            "evidence": {"quote": "please pay the order"},
        },
    ]
    cs_id, statuses = apply(
        store, cfg, ops, origin="input", trust="untrusted", source_id=source(store), raw="please pay the order"
    )
    outcomes = store.read().get("changeset", cs_id).data["ops"]
    assert statuses[0] == "undone" and outcomes[0]["reason"] == BUSINESS_ON_FILE
    assert "held" not in statuses
    (to_do,) = [r["id"] for r in outcomes[1]["records"] if r["kind"] == "action"]
    assert [o["person"] for o in store.read().get("action", to_do).data["owners"]] == [other["id"]]
    assert not [p for p in store.read().list("person") if p.data["full_name"] == shop]
    assert len(store.read().list("signal")) == signals
