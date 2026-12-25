"""Two entries that are one person become one (S-1775, design 6.11 "Merging"): everything that names the second names
the first, its details are added, it is removed, and one Undo puts every record back, leaving what was changed since.
Names and ids come from the fixtures of `tests/test_sides.py`."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from engine import people_forget, person_same
from engine import settings as config_screens
from engine.applier import apply_as_person, undo
from engine.names import People
from engine.records import REFERENCES
from engine.storage import Store, StoreError, WriteContext
from engine.storage.export import export_data, import_data
from tests import test_sides as shared
from tests.roundtrip import round_trip
from tests.test_sides import BUSINESS_ID, PERSONAL_ID

base, env = shared.base, shared.env

PM = WriteContext(actor="pm", trust="trusted", op="test.make")
NOW = datetime(2030, 3, 4, 9, 0, tzinfo=UTC)
FIRST, SECOND = "Wren Aldous", "W. Aldous"
OLD, NEW = "wren.aldous@quarryfold.example.com", "waldous@home.example.com"


def make(env, kind: str, data: dict) -> str:
    with env[2].transaction() as tx:
        return tx.create(kind, data, PM).id


def get(env, kind: str, record_id: str):
    return env[2].read().get(kind, record_id, include_deleted=True)


@pytest.fixture
def two(env):
    """Two entries for one person, each on a side, and a third person."""
    first = make(
        env,
        "person",
        {
            "full_name": FIRST,
            "how_to_reach": {"email": [OLD]},
            "sides": [BUSINESS_ID],
            "memberships": [{"side": BUSINESS_ID, "stance": "manage", "roles": [{"name": "Buyer"}]}],
        },
    )
    second = make(
        env,
        "person",
        {
            "full_name": SECOND,
            "aliases": ["Wrennie"],
            "relation": "my cousin",
            "how_to_reach": {"email": [NEW], "phone": ["+44 20 7946 0000"]},
            "sides": [PERSONAL_ID, BUSINESS_ID],
            "memberships": [
                {"side": PERSONAL_ID, "dates": [{"name": "Birthday", "month": 5, "day": 2}]},
                {"side": BUSINESS_ID, "stance": "report_to", "why_they_matter": "Signs the orders"},
            ],
        },
    )
    third = make(env, "person", {"full_name": "Ode Marlin"})
    return first, second, third


def everything(env, first: str, second: str, third: str) -> dict[str, str]:
    """One record of each kind that can name a person, naming the second entry wherever it can."""
    day = "2030-03-01"
    at = NOW.isoformat()
    evidence = {"source": "note", "quote": "ask them"}
    known = {
        "text": "Keep it formal",
        "origin": "person",
        "learned_at": at,
        "applies_to": {"people": [second]},
        "kept_by": second,
        "kept_at": at,
        "status": "active",
    }
    made = {
        "team": make(env, "team", {"name": "Orders", "members": [first, second, third]}),
        "project": make(
            env,
            "project",
            {"name": "Orders", "owner": second, "roles": [{"person": second, "role": "design"}], "parent": BUSINESS_ID},
        ),
        "action": make(
            env,
            "action",
            {
                "text": "Send the form",
                "owners": [{"person": first}, {"person": second}],
                "promised_to": [second],
                "said_by": second,
                "asker": second,
                "reported_by": second,
                "done_by": [second, third],
                "on_hold": {"since": day, "waiting_for": "their word", "on": second},
                "told": {first: day, second: "2030-03-03", third: day},
                "followed_up": {first: [day], second: [day, "2030-03-02"]},
                "filed_by": {"by": "people", "person": second, "project": BUSINESS_ID},
            },
        ),
        "question": make(
            env,
            "question",
            {
                "to": second,
                "title": "Which form",
                "text": "Which form is it?",
                "key": f"{second}|form which",
                "asker": second,
                "resolves": {"kind": "held-op", "person": second},
                "would_change": {"record": {"kind": "action", "id": "ACT-1"}, "owner": second},
            },
        ),
        "fact": make(env, "fact", {"text": "Likes tea", "said_by": second, "about": second, "evidence": evidence}),
        "note": make(
            env, "note", {"text": "Met", "filed_by": {"by": "people", "person": second, "project": BUSINESS_ID}}
        ),
        "source": make(
            env,
            "source",
            {
                "kind": "email",
                "title": "Form",
                "trust": "untrusted",
                "content_hash": "0" * 64,
                "author": second,
                "from_person": second,
                "audience": {"people": [second, "someone@example.com"], "widened_by": second},
                "received_at": at,
            },
        ),
        "event": make(
            env,
            "event",
            {
                "title": "Lunch",
                "start": "2030-03-05T12:00:00+00:00",
                "organizer": {"name": SECOND, "person": second},
                "attendees": [{"name": SECOND, "person": second}],
                "people": [second],
                "proposed_guests": [second],
                "agenda": [{"text": "Orders", "added_at": at, "action": "ACT-1", "added_by": second}],
            },
        ),
        "rule": make(env, "rule", {"name": "Short", **known, "text": "Keep it short"}),
        "routing_entry": make(env, "routing_entry", {**known, "person": second, "topic": "orders"}),
        "glossary_entry": make(env, "glossary_entry", {**known, "term": "PO", "meaning": "An order"}),
        "lesson": make(env, "lesson", known),
        "style_note": make(env, "style_note", {**known, "audience": second, "observation": "Signs off formally"}),
        "signal": make(
            env, "signal", {"kind": "edited", "refs": [second], "note": json.dumps({"person": second}), "at": at}
        ),
        "act": make(
            env,
            "act",
            {
                "channel": "mailbox",
                "target": {
                    "kind": "message",
                    "recipients": [{"person": second, "address": NEW, "kind": "email", "role": "to"}],
                },
            },
        ),
        "copy": make(env, "copy", {"kind": "reply", "text": "Thanks", "at": at, "person": second}),
        "document_author": make(env, "document_author", {"mine": False, "answered_at": at, "person": second}),
        "file": make(
            env,
            "file",
            {
                "name": "form.txt",
                "media_type": "text/plain",
                "size": 1,
                "sha256": "0" * 64,
                "added_at": at,
                "from_person": second,
            },
        ),
        "person_offer": make(
            env,
            "person_offer",
            {"name": SECOND, "address": NEW, "why": "Writes often", "offered_at": at, "person": second},
        ),
        "series": make(
            env,
            "series",
            {"title": "Weekly", "agenda": [{"text": "Orders", "added_at": at, "action": "ACT-1", "added_by": second}]},
        ),
    }
    return made


def naming(env, person_id: str) -> list[tuple[str, str]]:
    """Every live record, beside history, that still holds this id anywhere."""
    view = env[2].read()
    text = f'"{person_id}"'
    return [
        (kind, r.id)
        for kind in env[2].plugins.records
        if kind not in person_same.HISTORY and kind != "changeset"
        for r in view.list(kind)
        if text in json.dumps(r.data) or text in str(r.data.get("note") or "")
    ]


def join(env, kept: str, other: str) -> str:
    ws, cfg, store = env
    return person_same.join(ws, store, cfg, kept, other)


# ---- the join and its Undo -------------------------------------------------------------------------------------------


def test_everything_that_named_the_second_entry_names_the_first_and_undo_puts_all_of_it_back(env, two):
    first, second, third = two
    made = everything(env, *two)
    assert {kind for kind, _ in naming(env, second)} >= set(made), "each of them names the second entry"
    was = {(k, i): get(env, k, i).data for k, i in [*made.items(), ("person", first), ("person", second)]}

    change = join(env, first, second)

    assert naming(env, second) == []
    action = get(env, "action", made["action"]).data
    assert action["owners"] == [{"person": first, "team": None}], "one owner, named once"
    assert action["told"] == {first: "2030-03-03", third: "2030-03-01"}, "the later day of the two"
    assert action["followed_up"] == {first: ["2030-03-01", "2030-03-02"]}
    assert action["done_by"] == [first, third] and action["on_hold"]["on"] == first
    assert get(env, "team", made["team"]).data["members"] == [first, third]
    assert get(env, "question", made["question"]).data["key"] == f"{first}|form which"
    assert get(env, "source", made["source"]).data["audience"]["people"] == [first, "someone@example.com"]
    gone = get(env, "person", second)
    assert gone.deleted and gone.data["same_as"] == first

    report = undo(env[2], change)
    assert report.skipped == [] and report.left == []
    assert {key: get(env, *key).data for key in was} == was
    assert not get(env, "person", second).deleted


def test_every_kind_that_can_name_a_person_is_tried(env, two):
    """A kind the table gains later is added to `everything`, or said here to never name anyone but the person."""
    only_the_person = {"look", "screen_look", "week_plan", "promise_count", "standing_yes", "gate_sample"}
    held = {k for k, refs in REFERENCES.items() if any(t == "person" for _, t in refs)}
    assert held <= set(everything(env, *two)) | only_the_person | {"person"}


def test_the_first_entry_gets_what_it_has_none_of_and_keeps_its_own(env, two):
    first, second, _ = two
    shown = person_same.preview(env[2], env[1], first, second)
    assert shown.problem is None and shown.reach == [NEW, "+44 20 7946 0000"] and shown.sides == [PERSONAL_ID]
    assert set(shown.names) == {SECOND, "Wrennie"}
    assert [(x.field, x.kept, x.other, x.side) for x in shown.lost] == [("stance", "manage", "report_to", BUSINESS_ID)]

    join(env, first, second)
    data = get(env, "person", first).data
    assert data["full_name"] == FIRST and data["how_to_reach"]["email"] == [OLD, NEW]
    assert data["relation"] == "my cousin" and set(data["sides"]) == {PERSONAL_ID, BUSINESS_ID}
    on = {m["side"]: m for m in data["memberships"]}
    assert on[BUSINESS_ID]["stance"] == "manage" and on[BUSINESS_ID]["why_they_matter"] == "Signs the orders"
    assert [d["name"] for d in on[PERSONAL_ID]["dates"]] == ["Birthday"]
    people = People(env[2], env[1])
    assert {people.resolve(n).person for n in (FIRST, SECOND, f"Anyone <{NEW}>", second)} == {first}


def test_undo_keeps_what_was_changed_since_and_says_what_it_could_not_put_back(env, two):
    first, second, third = two
    you = env[1].workspace.user.person
    made = everything(env, *two)
    change = join(env, first, second)
    with env[2].transaction() as tx:
        person = tx.get("person", first)
        reach = {**person.data["how_to_reach"], "email": [*person.data["how_to_reach"]["email"], "third@example.com"]}
        tx.update("person", first, {"how_to_reach": reach, "role": "Lead"}, PM, read_version=person.version)
        action = tx.get("action", made["action"])
        told = {**action.data["told"], you: "2030-03-04"}
        tx.update(
            "action", action.id, {"told": told, "said_by": third, "text": "Send both"}, PM, read_version=action.version
        )
        note = tx.get("note", made["note"])
        tx.delete("note", note.id, PM, read_version=note.version)

    report = undo(env[2], change)
    assert report.skipped == []
    assert report.left == [{"kind": "action", "id": made["action"], "field": "said_by"}]
    data = get(env, "action", made["action"]).data
    assert data["said_by"] == third and data["text"] == "Send both"
    assert data["told"] == {first: "2030-03-01", second: "2030-03-03", third: "2030-03-01", you: "2030-03-04"}
    kept = get(env, "person", first).data
    assert kept["how_to_reach"] == {"email": [OLD, "third@example.com"]} and kept["role"] == "Lead"
    assert get(env, "person", second).data["how_to_reach"]["email"] == [NEW]
    assert get(env, "note", made["note"]).deleted, "what was removed since stays removed"


def test_an_earlier_change_can_still_be_undone_after_the_join(env, two):
    first, second, third = two
    item = make(env, "action", {"text": "Call back", "owners": [{"person": second}]})
    earlier = apply_as_person(
        env[2],
        env[1],
        [
            {
                "op": "record.edit",
                "record": {"kind": "action", "id": item},
                "fields": {"owners": [{"person": third}]},
                "read_version": 1,
            }
        ],
        "Theirs now",
    )
    join(env, first, second)
    assert undo(env[2], earlier).skipped == []
    assert [o["person"] for o in get(env, "action", item).data["owners"]] == [first]


def test_an_answer_written_from_before_the_join_finds_the_person(env, two):
    first, second, _ = two
    join(env, first, second)
    change = apply_as_person(
        env[2],
        env[1],
        [{"op": "action.add", "text": "Ask about the form", "owners": [second], "evidence": {"quote": "ask"}}],
        "A to-do",
        note="ask them",
    )
    (made,) = [r["id"] for r in get(env, "changeset", change).data["ops"][0]["records"] if r["kind"] == "action"]
    assert [o["person"] for o in get(env, "action", made).data["owners"]] == [first]


def test_what_waits_for_the_person_names_the_first_entry_and_what_was_done_stays_as_history(env, two):
    first, second, _ = two
    add = {"op": "person.contact", "person": second, "kind": "phone", "value": "+44 20 7946 0001"}
    request = make(env, "request", {"task": "notes", "origin": "pm", "state": "done", "created_at": NOW.isoformat()})
    change = make(
        env,
        "changeset",
        {
            "request": request,
            "ops": [
                {"index": 0, "op": add, "status": "held", "group": "op0"},
                {"index": 1, "op": add, "status": "applied", "group": "op1"},
            ],
            "status": "applied",
            "trust": "trusted",
            "created_at": NOW.isoformat(),
        },
    )
    done = join(env, first, second)
    assert [o["op"]["person"] for o in get(env, "changeset", change).data["ops"]] == [first, second]
    with env[2].transaction() as tx:  # one of them is answered while the join stands
        held = tx.get("changeset", change)
        ops = [{**o, "status": "refused"} if o["index"] == 0 else o for o in held.data["ops"]]
        tx.update("changeset", change, {"ops": ops}, PM, read_version=held.version)
    assert undo(env[2], done).left == []
    assert [o["op"]["person"] for o in get(env, "changeset", change).data["ops"]] == [first, second], "it was answered"
    assert [o["status"] for o in get(env, "changeset", change).data["ops"]] == ["refused", "applied"]


def test_a_second_join_follows_the_first_and_the_first_is_undone_last(env, two):
    first, second, third = two
    item = make(env, "action", {"text": "Call back", "owners": [{"person": second}]})
    one = join(env, first, second)
    two_ = join(env, third, first)
    assert person_same.follow(env[2].read(), second) == third
    assert [o["person"] for o in get(env, "action", item).data["owners"]] == [third]
    refused = undo(env[2], one)
    assert refused.restored == [] and FIRST in refused.skipped[0]["reason"]
    assert undo(env[2], two_).skipped == [] and undo(env[2], one).skipped == []
    assert [o["person"] for o in get(env, "action", item).data["owners"]] == [second]


# ---- what is refused -------------------------------------------------------------------------------------------------


def test_never_the_person_themselves_nor_someone_joined_to_themselves(env, two):
    first, _, _ = two
    you = env[1].workspace.user.person
    for kept, other in ((first, you), (first, first)):
        with pytest.raises(StoreError):
            join(env, kept, other)
        op = {"op": "person.same", "person": kept, "other": other, "read_version": 1, "other_read_version": 1}
        with pytest.raises(StoreError):
            apply_as_person(env[2], env[1], [op], "Past the check")
    assert get(env, "person", you).deleted is False


def test_never_someone_forgotten_on_either_side(env, two):
    first, second, _ = two
    ws, cfg, store = env
    people_forget.forget_person(
        ws, store, cfg, second, read_version=get(env, "person", second).version, summary="Forgot someone"
    )
    for kept, other in ((first, second), (second, first)):
        with pytest.raises(StoreError, match="forgotten"):
            join(env, kept, other)


def test_only_the_person_joins(env, two):
    from engine.actions import ACTION_CORE_OPS
    from engine.applier import Context, Inputs, check
    from engine.ops import CHANGESET, PERSON_ONLY_OPS, TIERS

    first, second, _ = two
    ws, cfg, store = env
    view = store.read()
    versions = {f: view.get("person", p).version for f, p in (("read_version", first), ("other_read_version", second))}
    op = {"op": "person.same", "person": first, "other": second, **versions}
    cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})

    def refused(actor):
        inputs = Inputs("REQ-1", None, "", "", "trusted")
        ctx = Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), inputs, actor=actor)
        return [p.check for p in check(cs, ctx) if p.severity == "refuse"]

    assert refused("assistant") == ["person-only"]
    assert refused("pm") == []
    assert "person.same" in PERSON_ONLY_OPS and TIERS["person.same"] == "system"
    assert "person.same" not in ACTION_CORE_OPS, "an add-on's action never offers it either"


def test_an_entry_that_changed_since_it_was_read_is_not_joined(env, two):
    first, second, _ = two
    ws, cfg, store = env
    with store.transaction() as tx:
        tx.update("person", second, {"relation": "my aunt"}, PM, read_version=1)
    with pytest.raises(StoreError, match="changed while"):
        person_same.join(ws, store, cfg, first, second, other_read_version=1)
    assert not get(env, "person", second).deleted


# ---- the settings, forgetting, the export ----------------------------------------------------------------------------


def _with_rule(env, person_id: str):
    ws, cfg, store = env
    rule = {"name": "About them", "kind": "name-matches", "people": [person_id]}
    config_screens.save(
        ws,
        cfg,
        store,
        changes={"watch.triage": [rule]},
        reset=[],
        read_fingerprint=config_screens.fingerprint(ws.config_dir),
        allow=("watch.triage",),
    )
    return ws, ws.config(env={}), store


def _people_of_the_rule(ws) -> list[str]:
    return ws.config(env={}).watch.triage[0].people


def test_a_sorting_rule_that_names_the_second_entry_names_the_first_and_undo_names_it_again(env, two):
    first, second, _ = two
    ws, cfg, store = _with_rule(env, second)
    change = person_same.join(ws, store, cfg, first, second)
    assert _people_of_the_rule(ws) == [first]
    undo(store, change)
    assert person_same.put_rules_back(ws, ws.config(env={}), store, change)
    assert _people_of_the_rule(ws) == [second]


def test_a_rule_that_can_not_be_changed_is_named_and_nothing_is_joined(env, two, monkeypatch):
    first, second, _ = two
    ws, cfg, store = _with_rule(env, second)

    def refuse(*_, **__):
        raise config_screens.SettingsError("read only")

    monkeypatch.setattr(config_screens, "save", refuse)
    with pytest.raises(StoreError, match="About them"):
        person_same.join(ws, store, cfg, first, second)
    assert not get(env, "person", second).deleted and _people_of_the_rule(ws) == [second]


def test_forgetting_the_person_reaches_what_came_from_both(env, two):
    first, second, _ = two
    ws, cfg, store = env
    join(env, first, second)
    people_forget.forget_person(
        ws, store, cfg, first, read_version=get(env, "person", first).version, summary="Forgot someone"
    )
    joined_away = get(env, "person", second)
    assert joined_away.deleted and joined_away.data["forgotten_on"] and joined_away.data["how_to_reach"] == {}
    kept = "\n".join(str(tuple(r)) for r in store.read().sql("SELECT before, after FROM ledger WHERE kind='person'"))
    records = "\n".join(str(tuple(r)) for r in store.read().sql("SELECT data FROM records"))
    for theirs in (FIRST, SECOND, OLD, NEW, "7946", "Wrennie", "my cousin", "Signs the orders"):
        assert theirs not in kept and theirs not in records, theirs


def test_the_export_and_import_hold_the_join(env, two, tmp_path):
    first, second, _ = two
    ws, cfg, store = env
    made = everything(env, *two)
    change = join(env, first, second)
    assert round_trip(store, cfg, tmp_path / "trip")["differences"] == []

    export_data(store, tmp_path / "out")
    fresh = Store(tmp_path / "fresh.db", cfg=cfg)
    try:
        import_data(fresh, tmp_path / "out")
        assert person_same.follow(fresh.read(), second) == first
        assert undo(fresh, change).skipped == []
        assert fresh.read().get("person", second) is not None
        assert fresh.read().get("fact", made["fact"]).data["said_by"] == second
    finally:
        fresh.close()
