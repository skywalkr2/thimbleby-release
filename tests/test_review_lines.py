"""What a review on Today lists (design 7.7): a word whose meaning could not be recorded is no row and is counted
nowhere, and a word that waits is asked with its whole meaning. The mails, words and meanings are made up."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import review_batches
from tests.test_review_batches import batch, finish, with_changeset
from tests.test_source_intake import item, mail, make

MEANING = "the long shed by the east gate, where the printer's pallets are kept until the van comes on a Thursday"


OPENED = {}


@pytest.fixture
def env(tmp_path):
    ws, cfg, store = make(tmp_path, [mail("new", 2), mail("mid", 3), mail("old", 4), item("page")])
    OPENED["app"] = create_app(ws, cfg, "t", start_worker=False)  # a start settles the words left waiting before it
    yield ws, cfg, store
    store.close()


def change(store, request, ops):
    """A change of the assistant's with these steps, each as (op, status, the op's own fields)."""
    cs_id = with_changeset(store, request.id, [(name, status) for name, status, _ in ops])
    found = store.read().get("changeset", cs_id)
    now = []
    for o, (_, _, fields) in zip(found.data["ops"], ops, strict=True):
        label = f"Glossary: {fields['term']}" if "term" in fields else None
        now.append({**o, "op": {**o["op"], **fields}, **({"label": label} if label else {})})
    with store.transaction() as tx:
        tx.update("changeset", cs_id, {"ops": now}, review_batches._PM, read_version=found.version)
    return cs_id


def word(term, status="held", text=None):
    return ("glossary.add", status, {"term": term, "meaning": MEANING, "text": text or f"{term}: {MEANING}"})


def reviews(env):
    cfg = env[1]
    c = TestClient(OPENED["app"])
    c.headers["Authorization"] = "Bearer t"
    lines = c.get(f"{cfg.server.base_path.rstrip('/')}/api/today/queue").json()
    return [x for x in lines if x["kind"] in ("review", "intake_review", "batches")]


def test_a_word_that_was_not_recorded_is_not_listed_and_not_counted(env):
    store = env[2]
    first, second, *rest = batch(env)
    change(store, first, [word("Tidemark"), word("Longshed"), word("Pallet day", "refused")])
    change(store, second, [word("Van slot", "refused")])
    finish(store, rest)
    [line] = reviews(env)
    assert [i["held"]["item"] for i in line["items"]] == [f"Tidemark: {MEANING}", f"Longshed: {MEANING}"]
    assert line["outcome"] == {"held": 2} and line["count"] == 1
    assert "Pallet day" not in str(line) and "Van slot" not in str(line)


def test_a_review_with_nothing_in_it_but_a_word_that_was_not_recorded_is_no_line(env):
    store = env[2]
    first, *rest = batch(env)
    change(store, first, [word("Pallet day", "refused"), ("action.add", "applied", {"text": "Book the van"})])
    finish(store, rest)
    assert reviews(env) == []


def test_anything_else_that_was_not_recorded_is_still_listed_and_counted_and_what_was_made_opens(env):
    store = env[2]
    first, *rest = batch(env)
    made = {"text": "Book the van"}
    change(
        store, first, [("action.add", "applied", made), ("action.add", "refused", made), word("Tidemark", "refused")]
    )
    finish(store, rest)
    [line] = reviews(env)
    assert [i["what"] for i in line["items"]] == ["action", "refused"]
    assert line["outcome"] == {"actions_added": 1, "refused": 1}


def test_a_word_whose_entry_leaves_its_meaning_out_is_asked_with_the_meaning(env):
    store = env[2]
    first, *rest = batch(env)
    change(store, first, [word("Tidemark", text="Tidemark is used by the printer"), word("Longshed")])
    finish(store, rest)
    [line] = reviews(env)
    assert [i["held"]["item"] for i in line["items"]] == [f"Tidemark: {MEANING}", f"Longshed: {MEANING}"]


def test_a_reason_that_fits_anything_is_never_sent_and_one_about_the_thing_itself_is(env):
    from api.review_lines import own_reason
    from engine import knowledge

    general = knowledge.WAITS[knowledge.GIVES_POWER]
    named = "This names an amount, which could decide what is paid. It isn't used unless you say yes."
    assert own_reason(general) is None and own_reason(named) == named and own_reason(None) is None
    # A hold keeps the reason it was made with, so the list is known by its words when what follows it reads otherwise.
    assert own_reason("This could decide who gets something, who is trusted, what is paid, or what is closed.") is None

    ws, cfg, store = env
    first, *rest = batch(env)
    cs_id = change(store, first, [word("Tidemark"), word("Longshed")])
    found = store.read().get("changeset", cs_id)
    ops = [{**o, "reason": why} for o, why in zip(found.data["ops"], (general, named), strict=True)]
    with store.transaction() as tx:
        tx.update("changeset", cs_id, {"ops": ops}, review_batches._PM, read_version=found.version)
    finish(store, rest)
    [line] = reviews(env)
    assert [i["waiting"] for i in line["items"]] == [None, named]


def test_a_row_that_was_not_recorded_carries_the_message_to_open_and_the_to_do_it_was_about(env):
    store = env[2]
    first, *rest = batch(env)
    known = store.read().list("action")[0].id
    quote = {"quote": f"Plain words about {first.data['source']}"}
    change(
        store,
        first,
        [
            ("action.add", "refused", {"text": "Pay the hall deposit", "evidence": quote}),
            ("action.move", "refused", {"id": known, "due": "2027-03-04"}),
            ("action.move", "refused", {"id": "ACT-none", "due": "2027-03-04"}),
        ],
    )
    finish(store, rest)
    [line] = reviews(env)
    assert [i["evidence_source"] for i in line["items"]] == [first.data["source"]] * 3
    assert [i["quote"] for i in line["items"]] == [quote["quote"], None, None]
    assert [i["record"] for i in line["items"]] == [None, {"kind": "action", "id": known}, None]
