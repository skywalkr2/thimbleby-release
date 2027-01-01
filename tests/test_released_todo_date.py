"""A to-do that waited is let in as the input said it (design 6.7; S-1499): a day nothing in the message states stays
marked to check and never turns into the person's own because they said who somebody is, and who asked is kept."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from engine.applier import Problem, apply_changeset, release
from engine.intake import hand_in
from engine.names import People
from engine.ops import CHANGESET
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_open_part import NAME, read, someone

_TEST = WriteContext(actor="engine", trust="trusted", op="test.held")
SAID = "Could you send me the lantern order"
#: A day still to come whenever the tests run: one worked out that is already past is never given.
_SOON = date.today() + timedelta(days=30)
DAY = _SOON.isoformat()
BY = f"by {_SOON:%B} {_SOON.day}, {_SOON.year}"


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()


def mail(store, cfg, body):
    sender = someone(store, cfg)
    address = next(v for v in _addresses(sender.data) if "@" in v)
    return sender.id, f"From: {sender.data['full_name']} <{address}>\nTo: me@example.com\nSubject: Lanterns\n\n{body}\n"


def _addresses(data):
    from engine.contacts import all_values

    return [str(v) for v in all_values(data.get("how_to_reach"))]


def waiting(env, body, **more):
    """A to-do read from a mail that waits for the person: (changeset, who sent it)."""
    from engine.applier import Context, Inputs
    from engine.intake import source_text

    ws, cfg, store = env
    sender, text = mail(store, cfg, body)
    request = hand_in(ws, store, pasted=text).request
    source = store.read().get("request", request).data["source"]
    op = {"op": "action.add", "text": SAID, "reply_owed": True, "evidence": {"quote": SAID}, "due": DAY}
    op |= {"owners": [People(store, cfg).name(cfg.workspace.user.person)], **more}
    cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})
    inputs = Inputs(request, source, source_text(ws, store, source), "", "untrusted")
    ctx = Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), inputs)
    cs_id = apply_changeset(cs, [Problem("test", "hold", 0, "Waiting")], ctx, run=None)
    outcome = store.read().get("changeset", cs_id).data["ops"][0]
    assert outcome["status"] == "held", outcome["reason"]
    return cs_id, sender


def asks_who(store, cs_id):
    """The waiting to-do as one that asks who a name is."""
    with store.transaction() as tx:
        cs = tx.get("changeset", cs_id)
        question = {
            "kind": "routing",
            "title": f"Who is “{NAME}”?",
            "status": "open",
            "to": store.plugins.cfg.workspace.user.person,
            "resolves": {"kind": "held-op", "changeset": cs_id, "op": 0, "name": NAME},
        }
        made = tx.create("question", question, _TEST)
        ops = [cs.data["ops"][0] | {"question": made.id}]
        tx.update("changeset", cs_id, {"ops": ops}, _TEST, read_version=cs.version)


def todo(store, cs_id):
    made = store.read().get("changeset", cs_id).data["ops"][0]["records"]
    return store.read().get("action", next(r["id"] for r in made if r["kind"] == "action")).data


def test_a_held_to_do_with_a_reckoned_date_and_an_asker_released_by_a_who_is_answer_keeps_its_marks(env):
    ws, cfg, store = env
    cs_id, sender = waiting(env, SAID, promised_to=[NAME])
    asks_who(store, cs_id)
    who = someone(store, cfg, 1).id
    release(store, cfg, cs_id, 0, person=who, ws=ws)
    made = todo(store, cs_id)
    assert made["promised_to"] == [who]
    assert (made["due"], made["due_check"], made["due_by_person"]) == (DAY, True, False)
    assert made["asker"] == sender


def test_a_day_the_message_states_is_not_the_persons_because_they_said_who_someone_is(env):
    ws, cfg, store = env
    said = f"{SAID} {BY}"
    cs_id, _ = waiting(env, said, promised_to=[NAME], text=said, evidence={"quote": said}, due=DAY)
    asks_who(store, cs_id)
    release(store, cfg, cs_id, 0, person=someone(store, cfg, 1).id, ws=ws)
    made = todo(store, cs_id)
    assert (made["due"], made["due_check"], made["due_by_person"]) == (DAY, False, False)


@pytest.mark.parametrize("stated", [True, False])
def test_a_plain_yes_makes_a_stated_day_the_persons_and_leaves_a_reckoned_one_to_check(env, stated):
    _, cfg, store = env
    said = f"{SAID} {BY}" if stated else SAID
    cs_id, sender = waiting(env, said, text=said, evidence={"quote": said})
    release(store, cfg, cs_id, 0)
    made = todo(store, cs_id)
    assert date.fromisoformat(made["due"]) == date.fromisoformat(DAY)
    assert (made["due_check"], made["due_by_person"]) == (not stated, stated)
    assert made["asker"] == sender, "read from the saved mail, with no text handed over"


def test_a_to_do_already_made_with_a_name_open_keeps_its_marks_when_the_name_is_answered(env):
    ws, cfg, store = env
    op = {"op": "action.add", "text": "Order the lanterns", "owners": [NAME], "due": DAY}
    cs_id, statuses = read(store, cfg, op | {"evidence": {"quote": "Order the lanterns"}})
    assert statuses == ["applied"]
    release(store, cfg, cs_id, 0, person=someone(store, cfg).id, ws=ws)
    made = todo(store, cs_id)
    assert (made["due"], made["due_check"], made["due_by_person"]) == (DAY, True, False)
