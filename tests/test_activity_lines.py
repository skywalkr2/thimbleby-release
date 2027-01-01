"""A record's Activity in words the person knows (design 7.14): each line says who really did it, names what
changed in everyday words, leaves the app's own upkeep out, and says the same change once. Names and texts come from the
fixtures."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from engine import activity
from engine.record_page import page
from engine.records import REGISTRY, Membership
from engine.storage import Store, WriteContext
from tests.test_since_yesterday import (
    ADDED_AT,
    CLOSED_AT,
    FLOOR_PLAN,
    ME,
    MINE,
    SENDER,
    THEIRS,
    add_op,
    apply_at,
    close_op,
)
from tests.test_since_yesterday import env as env  # the fixture, by its own name

_PM = WriteContext(actor="pm", trust="trusted", op="record.edit")
WORDING = Path(__file__).parents[1] / "web" / "src" / "wording" / "en.json"


def lines(env: Any, kind: str, record_id: str) -> list[dict[str, Any]]:
    ws, cfg, store = env
    found = page(store, kind, record_id, pm=ME["id"], cfg=cfg)
    assert found is not None
    return [e for e in found["activity"] if e["id"] == record_id]


def the_todo(env: Any, text: str) -> str:
    return next(a.id for a in env[2].read().list("action") if a.data["text"] == text)


def edit(env: Any, person: str, **fields: Any) -> None:
    with env[2].transaction() as tx:
        tx.update("person", person, fields, _PM, read_version=tx.get("person", person).version)


# Who did it.


@pytest.fixture
def a_message(env):
    """What the inbox kept of the message the tests' input was read from: it was mail."""
    seen = {"source": "inbox", "key": "<k@example.com>", "title": "A message", "content_hash": "0" * 64}
    with env[2].transaction() as tx:
        tx.create("snapshot", {**seen, "seen_at": ADDED_AT, "message": {"sender": "someone@example.com"}}, _PM)


def test_what_the_assistant_made_from_mail_the_person_sent_is_the_assistants_and_says_so(env, a_message):
    apply_at(env, [add_op()], ADDED_AT, quote_in="I will send the floor plan to the venue this week.", by_you=True)
    (line,) = lines(env, "action", the_todo(env, FLOOR_PLAN))
    assert (line["made"], line["by_assistant"], line["from_yours"]) == ("added", True, "email")


def test_what_someone_elses_mail_made_is_the_assistants_with_no_word_of_the_persons_mail(env, a_message):
    apply_at(env, [add_op()], ADDED_AT, quote_in="I will send the floor plan to the venue this week.")
    (line,) = lines(env, "action", the_todo(env, FLOOR_PLAN))
    assert (line["by_assistant"], line["from_yours"]) == (True, None)


def test_what_the_person_typed_or_asked_for_is_theirs(env):
    """The assistant wrote it, from words the person handed over themselves."""
    cs = apply_at(env, [add_op()], ADDED_AT, quote_in="I will send the floor plan to the venue this week.", by_you=True)
    with env[2].transaction() as tx:
        request = tx.get("request", tx.get("changeset", cs).data["request"])
        tx.update("request", request.id, {"origin": "pm"}, _PM, read_version=request.version)
    (line,) = lines(env, "action", the_todo(env, FLOOR_PLAN))
    assert (line["by_assistant"], line["from_yours"]) == (False, None)


def test_a_close_read_from_the_persons_own_mail_is_the_assistants_too(env, a_message):
    quote = f"{THEIRS['text'].lower()} this morning, it is done"
    apply_at(env, [close_op()], CLOSED_AT, quote_in=f"I {quote}.", by_you=True)
    closed = lines(env, "action", THEIRS["id"])[0]
    assert closed["op"].startswith("action.close") and (closed["by_assistant"], closed["from_yours"]) == (True, "email")


# What changed, in words.


def test_every_field_a_line_can_name_has_everyday_words():
    words = json.loads(WORDING.read_text(encoding="utf-8"))
    named = {f for kind in activity.PAGE_KINDS for f in REGISTRY[kind].model_fields} | set(Membership.model_fields)
    named -= {"id"}  # an id never changes
    missing = sorted(f for f in named if f"record.changed.{f}" not in words)
    assert not missing, f"no words for {missing}: add record.changed.<field>"
    bookish = ("_", "membership", "how to reach", "what was heard", " record", "field")
    said = {k: v for k, v in words.items() if k.startswith(("record.changed.", "record.op.", "record.detail."))}
    assert not {k: v for k, v in said.items() if any(b in v.lower() for b in bookish)}


def test_a_side_someone_was_put_on_or_taken_off_is_named(env):
    store = env[2]
    sides = [p.id for p in store.read().list("project") if not p.data.get("parent")][:2]
    first, second = ({"side": s} for s in sides)
    names = [store.read().get("project", s).data["name"] for s in sides]
    person = SENDER["id"]
    edit(env, person, sides=[sides[0]], memberships=[first])
    assert lines(env, "person", person)[0]["details"] == [{"did": "put_on", "side": names[0]}]
    assert lines(env, "person", person)[0]["fields"] == []
    edit(env, person, sides=sides, memberships=[first, {**second, "roles": [{"name": "Reader"}]}])
    assert lines(env, "person", person)[0]["details"] == [{"did": "put_on", "side": names[1]}]
    # What they are on a side is named by what changed there, never by the list that holds it.
    edit(env, person, memberships=[first, {**second, "roles": [{"name": "Editor"}], "stance": "manage"}])
    changed = lines(env, "person", person)[0]
    assert (sorted(changed["fields"]), changed["details"]) == (["roles", "stance"], [])
    edit(env, person, sides=[sides[0]], memberships=[first])
    assert lines(env, "person", person)[0]["details"] == [{"did": "taken_off", "side": names[1]}]


def test_a_contact_detail_is_named_by_its_kind_and_whether_it_was_added(env):
    person = SENDER["id"]

    def said() -> list[tuple[str, str, bool]]:
        line = lines(env, "person", person)[0]
        assert line["fields"] == []
        return [(d["did"], d["what"], d["many"]) for d in line["details"]]

    edit(env, person, how_to_reach={"email": ["a@example.com"]})
    edit(env, person, how_to_reach={"email": ["a@example.com", "b@example.com"]})
    assert said() == [("added", "email", False)]
    edit(env, person, how_to_reach={"email": ["a@example.com", "c@example.com"], "phone": ["555 0100", "555 0101"]})
    assert said() == [("changed", "email", False), ("added", "phone", True)]
    edit(env, person, how_to_reach={"email": ["a@example.com", "c@example.com"]})
    assert said() == [("removed", "phone", True)]


# What is no line.


def test_what_the_app_does_to_its_own_data_at_a_start_makes_no_line(tmp_path):
    """People kept in the older forms are restated when the app starts on a newer version: their pages say nothing."""
    from api.app import create_app
    from engine.workspace import init_workspace
    from tests.conftest import DEMO_B

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    try:
        side = next(p.id for p in store.read().list("project") if not p.data.get("parent"))
        older = WriteContext(actor="pm", trust="trusted", op="record.edit")
        with store.transaction() as tx:
            for person in tx.list("person"):
                changes = {"sides": [side], "memberships": [], "role": "Reader", "org": "Older Press"}
                tx.update("person", person.id, changes, older, read_version=person.version)

        def told() -> dict[tuple[str, str], list[Any]]:
            view = store.read()
            return {
                (kind, r.id): page(store, kind, r.id, pm=ME["id"], cfg=cfg)["activity"]
                for kind in ("person", "project", "organization", "action")
                for r in view.list(kind)
                if kind != "organization" or r.data["name"] != "Older Press"
            }

        before, versions = told(), {p.id: p.version for p in store.read().list("person")}
        create_app(ws, cfg, "a-token-for-tests", store=store, ui_dist=tmp_path / "no-ui")
        assert all(p.version > versions[p.id] for p in store.read().list("person")), "nobody was restated"
        assert told() == before
        made = next(o.id for o in store.read().list("organization") if o.data["name"] == "Older Press")
        # Its page holds what its people's pages held before, and no line about the move itself.
        line = lambda e: (e["kind"], e["id"], e["op"], e["at"])  # noqa: E731
        had = {line(e) for key, lines_of in before.items() if key[0] == "person" for e in lines_of}
        shown = page(store, "organization", made, pm=ME["id"], cfg=cfg)["activity"]
        assert {line(e) for e in shown} <= had and not [e for e in shown if e["kind"] in ("organization", "person")]
    finally:
        store.close()


@pytest.mark.parametrize(("apart", "said"), [(20, 1), (90, 2)])
def test_the_same_change_twice_within_a_minute_is_one_line(env, apart, said):
    def hear(at: Any, text: str, key: str) -> None:
        env[2].clock = lambda: at.isoformat()
        op = {"op": "action.news", "id": MINE["id"], "text": text, "evidence": {"quote": text}}
        apply_at(env, [op], at, quote_in=f"{text}.", key=key)

    hear(ADDED_AT, "The room is booked", "one")
    hear(ADDED_AT + timedelta(seconds=apart), "The deposit is paid", "two")
    heard = [e for e in lines(env, "action", MINE["id"]) if e["op"].startswith("action.news")]
    assert len(heard) == said
    assert heard[0]["at"] == (ADDED_AT + timedelta(seconds=apart)).isoformat(), "the latest is the one shown"
