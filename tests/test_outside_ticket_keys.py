"""An outside tracker's key such as "Q-3" or "CS-142" is left as the words it is (S-1770, records#2). The id-in-title
invariant refuses only the ids of records the run's packet showed it, never a word the input or the op's own evidence
quote holds; the ids of changes, requests, runs and saved inputs count only where shown; and the start-up sweep never
re-words a label of the person's own change, nor a word an op's evidence quotes. The rule against the assistant
writing one of the app's ids as a word stays."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine import id_words, outward
from engine.applier import Context, Inputs, apply_changeset
from engine.names import People
from engine.ops import CHANGESET, OP_MODELS
from engine.records import REGISTRY
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records
from tests.test_knowledge_records import request, source

BY_PREFIX = id_words.prefixes(REGISTRY)
#: The records the auditor's sentences collide with, as the app would hold them after a few weeks.
HELD = {
    ("question", "Q-3"): {"title": "Who signs the lease?"},
    ("changeset", "CS-142"): {"topic": "Venue booking"},
    ("request", "REQ-12"): {},
    ("run", "RUN-7"): {},
}
VIEW = SimpleNamespace(
    get=lambda kind, record_id, *a, **k: (
        SimpleNamespace(id=record_id, kind=kind, data=HELD[(kind, record_id)]) if (kind, record_id) in HELD else None
    )
)
SENTENCES = (
    "Review CS-142 before Friday",
    "Send the Q-3 forecast to finance",
    "Close out REQ-12 and RUN-7 this week",
    "Compare with COVID-19 numbers",
)


def todo(text: str, quote: str = "see the mail") -> object:
    op = {"op": "action.add", "text": text, "owners": ["PER-1"], "evidence": {"quote": quote}}
    return OP_MODELS["action.add"].model_validate(op)


def test_the_ids_of_changes_requests_and_runs_count_only_where_shown():
    assert id_words.ids_in(SENTENCES[0], VIEW, BY_PREFIX) == []
    assert id_words.ids_in(SENTENCES[2], VIEW, BY_PREFIX) == []
    assert id_words.ids_in(SENTENCES[3], VIEW, BY_PREFIX) == []
    assert id_words.ids_in(SENTENCES[0], VIEW, BY_PREFIX, shown={("changeset", "CS-142")}) == [("changeset", "CS-142")]
    for sentence in (SENTENCES[0], SENTENCES[2], SENTENCES[3]):
        assert id_words.reword(sentence, VIEW, BY_PREFIX) == sentence


def test_a_word_the_input_holds_is_never_taken_for_the_apps_record():
    given = id_words.given_ids("Can you send the Q-3 forecast to finance by Friday?")
    assert id_words.ids_in(SENTENCES[1], VIEW, BY_PREFIX, skip=given) == []
    assert id_words.reword(SENTENCES[1], VIEW, BY_PREFIX, skip=given) == SENTENCES[1]


@pytest.mark.parametrize("sentence", SENTENCES)
def test_none_of_the_auditors_sentences_is_refused_when_the_mail_holds_it(sentence):
    shown = set(HELD)  # the packet listed every one of them: still the mail's own words
    assert id_words.id_problem(todo(sentence), VIEW, BY_PREFIX, shown, id_words.given_ids(f"Hi, {sentence}.")) is None


def test_an_id_the_packet_never_showed_is_not_refused():
    assert id_words.id_problem(todo(SENTENCES[1]), VIEW, BY_PREFIX, {("action", "ACT-1")}) is None


def test_an_id_quoted_as_evidence_is_the_inputs_own_words():
    assert id_words.id_problem(todo(SENTENCES[1], "the Q-3 forecast"), VIEW, BY_PREFIX, set(HELD)) is None


def test_the_rule_against_writing_a_shown_id_as_a_word_stays():
    why = id_words.id_problem(todo(SENTENCES[1]), VIEW, BY_PREFIX, {("question", "Q-3")}, id_words.given_ids("No ids."))
    assert why is not None and "'Who signs the lease?'" in why and "Q-3" not in why
    why = id_words.id_problem(todo(SENTENCES[0]), VIEW, BY_PREFIX, {("changeset", "CS-142")})
    assert why is not None and "'Venue booking'" in why
    # With no packet to say, any record but a change, request, run or saved input still counts.
    assert id_words.id_problem(todo(SENTENCES[1]), VIEW, BY_PREFIX) is not None
    assert id_words.id_problem(todo(SENTENCES[0]), VIEW, BY_PREFIX) is None


# ---- through the applier and the sweep, on the fictional workspace -------------------------------------------------

_TEST = WriteContext(actor="pm", trust="trusted", op="test.ticket-keys")
QUESTION = fixture_records(DEMO_B, "question")[0]
OWNER = fixture_records(DEMO_B, "person")[0]["id"]


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield cfg, store
    store.close()


def assistant_applies(store, cfg, text: str, raw: str, quote: str, reads: dict) -> tuple[str, str]:
    src = source(store)
    op = {"op": "action.add", "text": text, "owners": [OWNER], "evidence": {"quote": quote}}
    cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        tuple(store.plugins.ops),
        Inputs(request(store, "input", source=src), src, raw, "", "untrusted"),
    )
    ctx.reads = reads
    cs_id = apply_changeset(cs, [], ctx, run=None)
    return cs_id, store.read().get("changeset", cs_id).data["ops"][0]["status"]


def test_a_mail_naming_a_ticket_key_that_is_also_a_question_id_files_its_todo(env):
    cfg, store = env
    key = QUESTION["id"]
    raw = f"Please send the {key} forecast to finance by Friday."
    shown = {("question", key): store.read().get("question", key).version}  # the input holds it, so the packet shows it
    _, status = assistant_applies(store, cfg, f"Send the {key} forecast to finance", raw, "send the", shown)
    assert status != "refused"
    added = [a for a in store.read().list("action") if a.data["text"] == f"Send the {key} forecast to finance"]
    assert len(added) == 1


def labelled(store, cs_id: str, label: str) -> None:
    """Give a change's first op a stored label, as a label made before labels named records by title might read."""
    rec = store.read().get("changeset", cs_id)
    ops = [dict(o) for o in rec.data["ops"]]
    ops[0]["label"] = label
    with store.transaction() as tx:
        tx.update("changeset", cs_id, {"ops": ops}, _TEST, read_version=rec.version)


def test_the_sweep_leaves_a_label_whose_word_the_op_quotes(env):
    cfg, store = env
    key = QUESTION["id"]
    raw = f"Please send the {key} forecast to finance by Friday."
    text = f"Send the {key} forecast to finance"
    cs_id, status = assistant_applies(store, cfg, text, raw, f"the {key} forecast", {})
    assert status != "refused"
    labelled(store, cs_id, f"Added {text}")
    assert outward.sweep_ids(store, cfg) == 0
    assert store.read().get("changeset", cs_id).data["ops"][0]["label"] == f"Added {text}"


def test_the_sweep_never_rewords_a_label_of_the_persons_own_change(env):
    cfg, store = env
    from engine.applier import apply_as_person

    key = QUESTION["id"]
    op = {"op": "action.add", "text": f"Chase {key}", "owners": [OWNER], "evidence": {"quote": "Chase it"}}
    cs_id = apply_as_person(store, cfg, [op], "Added", note="Chase it")
    labelled(store, cs_id, f"Added Chase {key}")
    assert outward.sweep_ids(store, cfg) == 0
    assert store.read().get("changeset", cs_id).data["ops"][0]["label"] == f"Added Chase {key}"


def test_the_sweep_still_rewords_the_assistants_old_label_holding_an_id(env):
    cfg, store = env
    key = QUESTION["id"]
    cs_id, _ = assistant_applies(
        store, cfg, "Send the forecast", "Send the forecast by Friday.", "Send the forecast", {}
    )
    labelled(store, cs_id, f"Asked {key}")
    assert outward.sweep_ids(store, cfg) == 1
    assert key not in str(store.read().get("changeset", cs_id).data["ops"][0]["label"])
