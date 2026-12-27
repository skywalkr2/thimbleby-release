"""Mail the person deleted sets no reminder (S-2796): neither the assistant's answer nor the rules that give a dated
fact one, except for a booking or a delivery; and the ones an earlier version set are taken off once, with Undo."""

from __future__ import annotations

import pytest

from engine import deleted_reminders
from engine.applier import Context, Inputs, apply_changeset, check, undo
from engine.names import People
from engine.ops import CHANGESET
from engine.storage import WriteContext
from tests import test_dated_facts as dated
from tests.test_dated_facts import NOW, WORDS, fact_op, make

env = dated.env


def reads(env, ops, *, deleted=True, refusals=False, **request):
    """What came of one answer about one message: its steps, or the checks that refuse it."""
    _, cfg, store = env
    role = {"source_role": "deleted"} if deleted else {}
    asked = make(
        store, "request", task="notes", origin="input", state="done", created_at=NOW.isoformat(), **role, **request
    )
    answer = CHANGESET.validate_python({"ops": ops}, context={"op_models": store.plugins.ops})
    inputs = Inputs(asked, None, WORDS, "", "untrusted", cites="mail:1")
    ctx = Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), inputs, actor="assistant")
    if refusals:
        return [p.check for p in check(answer, ctx) if p.severity == "refuse"]
    made = apply_changeset(answer, [], ctx, run=None, now=NOW)
    return store.read().get("changeset", made).data["ops"]


def reminder(env):
    (fact,) = [f for f in env[2].read().list("fact") if f.data.get("on")]
    return fact, fact.data.get("remind_at")


def test_a_dated_fact_from_deleted_mail_is_kept_with_no_reminder(env):
    reads(env, [fact_op()])
    fact, at = reminder(env)
    assert fact.data["on"] and at is None


@pytest.mark.parametrize("request_", [{"mail_kind": "delivery"}, {"deleted": False}], ids=["a delivery", "kept mail"])
def test_a_delivery_and_mail_that_was_not_deleted_keep_theirs(env, request_):
    reads(env, [fact_op()], **request_)
    assert reminder(env)[1]


@pytest.mark.parametrize("booking", [False, True])
def test_a_reminder_the_assistant_asks_for_is_refused_unless_it_is_for_a_booking(env, booking):
    store = env[2]
    entry = {"event": make(store, "event", title="Dinner", start="2026-12-15T18:00:00+00:00")} if booking else {}
    fact = make(store, "fact", text="The table is booked", trust="untrusted", **entry)
    value = {"field": "remind_at", "value": "2026-12-14T09:00:00+00:00", "evidence": {"quote": WORDS}}
    found = reads(env, [{"op": "record.set", "kind": "fact", "id": fact, **value}], refusals=True)
    assert ("from-deleted-mail" in found) is not booking


def test_reminders_set_before_are_taken_off_once_with_undo_and_mine_stay(env, monkeypatch):
    _, cfg, store = env
    with monkeypatch.context() as before:
        before.setattr(deleted_reminders, "refused", lambda *_: False)
        reads(env, [fact_op()])
        reads(env, [fact_op(text="The other plan renews on December 15, 2026")])
    first, second = [f for f in store.read().list("fact") if f.data.get("on")]
    assert first.data["remind_at"] and second.data["remind_at"]
    mine = "2026-12-01T09:00:00+00:00"
    with store.transaction() as tx:
        ctx = WriteContext(actor="pm", trust="trusted", op="record.edit")
        tx.update("fact", second.id, {"remind_at": mine}, ctx, read_version=second.version)
    change = deleted_reminders.settle(store, cfg)
    now = {f.id: f.data.get("remind_at") for f in store.read().list("fact") if f.data.get("on")}
    assert now[first.id] is None and now[second.id].startswith("2026-12-01")
    assert deleted_reminders.settle(store, cfg) is None
    undo(store, change)
    assert store.read().get("fact", first.id).data["remind_at"]
    assert deleted_reminders.settle(store, cfg) is None, "one the person brought back is theirs"
