"""A drafted message to a person with more than one kind of contact detail and no kind named (S-1417): it goes by the
email kind when the channel can carry it, and when the channel carries none of the person's kinds the refusal says
there is more than one way. With nothing on file the draft is one to copy."""

from __future__ import annotations

from dataclasses import replace

import pytest
from pydantic import ValidationError

from engine.applier import apply_as_person
from engine.channels import FakeChannel
from engine.ops import ActRecipientIn
from tests.test_publisher import _TEST, Env


@pytest.fixture
def env(tmp_path, demo):
    e = Env(tmp_path, demo)
    yield e
    e.close()


def reach(env: Env, details: dict) -> None:
    with env.store.transaction() as tx:
        found = tx.get("person", env.ana)
        tx.update("person", env.ana, {"how_to_reach": details}, _TEST, read_version=found.version)


def draft(env: Env, kind: str | None = None) -> str:
    recipient = {"person": env.ana, **({"kind": kind} if kind else {})}
    op = {
        "op": "act.draft",
        "channel": "fake",
        "target": {"kind": "message", "recipients": [recipient]},
        "parts": {"subject": "The proofs", "body": "The proofs ship on Monday."},
    }
    cs = apply_as_person(env.store, env.cfg, [op], "Drafted an act")
    return env.store.read().get("changeset", cs).data["ops"][0]["records"][0]["id"]


def test_a_person_with_an_email_and_a_phone_and_no_kind_is_reached_by_email(env):
    reach(env, {"phone": "555 0100", "email": "dana.one@example.com"})
    recipient = env.act(draft(env))["target"]["recipients"][0]
    assert (recipient["kind"], recipient["address"]) == ("email", "dana.one@example.com")


def test_a_channel_that_carries_one_kind_gets_that_kind(env):
    reach(env, {"email": "dana.one@example.com", "phone": "555 0100"})
    env.store.plugins.core_channels["fake"] = replace(FakeChannel().registration(), reach_kinds=("phone",))
    recipient = env.act(draft(env))["target"]["recipients"][0]
    assert (recipient["kind"], recipient["address"]) == ("phone", "555 0100")


def test_two_kinds_and_a_channel_that_carries_neither_asks_which(env):
    reach(env, {"phone": "555 0100", "address": "1 Example Street"})
    with pytest.raises(Exception, match="more than one way") as refused:
        draft(env)
    assert "no way to reach" not in str(refused.value)


def test_a_person_with_no_details_gets_a_draft_to_copy_and_no_account_carries_it_without_an_address(env):
    reach(env, {})
    act = env.act(draft(env))
    (recipient,) = act["target"]["recipients"]
    assert (act["channel"], act["status"]) == ("copy", "draft")
    assert (recipient["person"], recipient["kind"], recipient["address"]) == (env.ana, None, "")
    with pytest.raises(Exception, match="has no email on file"):
        draft(env, "email")


@pytest.mark.parametrize(
    ("given", "read"),
    [
        ("Rosa Whitlock", ("Rosa Whitlock", None, False)),
        ({"from_text": "Rosa Whitlock"}, ("Rosa Whitlock", None, False)),
        ("rosa@example.com", (None, "rosa@example.com", False)),
        ({"from_text": "rosa@example.com"}, (None, "rosa@example.com", True)),
        ({"address": "rosa@example.com", "from_text": "her note gives it"}, (None, "rosa@example.com", True)),
        ({"person": "Rosa Whitlock", "from_text": "write to Rosa"}, ("Rosa Whitlock", None, False)),
        ({"address": "rosa@example.com", "from_text": "true"}, (None, "rosa@example.com", True)),
    ],
)
def test_a_recipient_is_read_from_the_words_that_say_who_it_is(given, read):
    found = ActRecipientIn.model_validate(given)
    assert (found.person, found.address, found.from_text) == read


@pytest.mark.parametrize("given", [{"from_text": "write to her about the sizes"}, {"role": "to"}, "", "to them."])
def test_a_recipient_nobody_is_named_in_is_not_made_up(given):
    with pytest.raises(ValidationError):
        ActRecipientIn.model_validate(given)
