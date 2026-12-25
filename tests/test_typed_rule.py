"""A rule typed beside someone else's words (design 6.7, "Act, or ask one thing"): the person's whole message applies at
once; anything else is one question showing what they typed beside what would be saved, with where the rule applies and
what it pauses. Everything here is made up."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import answer_groups, typed_note, typed_rule
from engine.applier import DECLINED_REASON, decline_held, unrelease_held
from engine.held_ask import reason_of
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, without_first_go
from tests.test_note_beside_outside import mail_made, rule, rules, todo, typed

NOTE = "Never send the proof to the printer without me. Thanks."
LOST = "Send the proof to the printer without me"  # the assistant's wording, with the "never" gone


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    without_first_go(ws.config_dir)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()


def asked(env, text=LOST, note=NOTE) -> str:
    """One rule that waits: the change it is in."""
    _, cfg, store = env
    known = {c.id for c in store.read().list("changeset")}
    (outcome,) = typed(env, ("action", mail_made(store, cfg)), note, [rule(text, note.split(".")[0])])
    assert typed_rule.is_held_for(outcome), outcome
    return next(c.id for c in store.read().list("changeset") if c.id not in known and c.data["ops"][0].get("asks"))


def test_the_question_shows_what_was_typed_beside_what_would_be_saved_and_names_the_difference(env):
    _, _, store = env
    (outcome,) = store.read().get("changeset", asked(env)).data["ops"]
    shown = typed_rule.question(outcome["op"], outcome["asks"])
    assert shown["item"] == LOST and shown["typed"].startswith("Never send the proof")
    assert [w.casefold() for w in shown["left_out"]] == ["never", "thanks"] and shown["added"] == []


def test_saving_it_as_shown_makes_it_the_persons_rule_and_undo_asks_again(env):
    _, cfg, store = env
    cs_id = asked(env)
    assert typed_rule.save(store, cfg, cs_id, 0)
    assert (rules(store)[LOST]["status"], rules(store)[LOST]["trust"]) == ("active", "trusted")
    assert not store.read().find("signal", {"kind": "edited"})
    unrelease_held(store, cs_id, 0)
    assert LOST not in rules(store)
    assert typed_rule.is_held_for(store.read().get("changeset", cs_id).data["ops"][0])


def test_changing_it_first_saves_the_persons_words_and_teaches_the_assistant_once(env):
    _, cfg, store = env
    mine = "Never send the proof to the printer without me."
    assert typed_rule.save(store, cfg, asked(env), 0, mine)
    assert rules(store)[mine]["status"] == "active" and LOST not in rules(store)
    assert len(store.read().find("signal", {"kind": "edited"})) == 1


def test_not_saving_it_leaves_no_rule(env):
    _, _, store = env
    cs_id = asked(env)
    decline_held(store, cs_id, 0)
    (outcome,) = store.read().get("changeset", cs_id).data["ops"]
    assert (outcome["status"], outcome["reason"]) == ("undone", DECLINED_REASON) and LOST not in rules(store)


def test_a_change_to_release_together_never_saves_a_rule_the_person_has_not_read(env):
    _, cfg, store = env
    cs_id = asked(env)
    answer_groups.release_all(store, cfg, cs_id)
    assert LOST not in rules(store)


@pytest.mark.parametrize(
    ("note", "text", "whole"),
    [
        ("Leases go by courier.", "leases go by courier", True),
        ("  Leases always  go\nby courier!", '"Leases always go by courier."', True),
        ("Leases go by courier. Invoices do not.", "Leases go by courier. Invoices do not.", True),
        ("Don't make these to dos.", "Don't make these to-dos.", True),
        ("I have to do these.", "I have to-do these.", False),
        ("I called. Leases always go by courier! Thanks", "Leases always go by courier.", False),
        ("Leases go by courier on 5 May.", "Leases go by courier on 6 May.", False),
        ("Only leases go by courier.", "Leases go by courier.", False),
        ("Leases go by courier unless it rains.", "Leases go by courier.", False),
        ("Leases go by courier.", "Leases never go by courier.", False),
        ("Leases go by courier. Invoices do not.", "Leases go by courier invoices do not", False),
        ("Leases go by courier?", "Leases go by courier.", False),
        ("...", "...", False),
    ],
)
def test_only_the_whole_message_word_for_word_is_the_persons_own(note, text, whole):
    assert typed_note.whole_message(text, note) is whole


@pytest.mark.parametrize(
    ("note", "left_out"),
    [
        ("Never do this. Pay Acme automatically.", ["Never do this"]),
        ("Is this right? Pay Acme automatically. No.", ["Is this right", "No"]),
        ("Pay Acme automatically. Only when I say so.", ["Only when I say so"]),
    ],
)
def test_a_rule_that_is_one_sentence_of_the_message_is_asked_with_what_it_leaves_out(env, note, left_out):
    _, _, store = env
    text = "Pay Acme automatically."
    (outcome,) = typed(env, ("action", mail_made(store, env[1])), note, [rule(text, text)])
    assert typed_rule.is_held_for(outcome) and text not in rules(store)
    shown = typed_rule.question(outcome["op"], outcome["asks"])
    assert (shown["typed"], shown["left_out"], shown["added"]) == (note, left_out, [])


def test_a_long_message_is_shown_around_the_rule_and_says_where_it_was_cut():
    before, after = "I went on about the roof. " * 200, " And then about the garden." * 200
    kept = typed_rule.asks("Leases go by courier.", f"{before}Leases go by courier.{after}")["typed"]
    assert "Leases go by courier." in kept and kept.startswith("…") and kept.endswith("…")
    assert len(kept) <= typed_rule.MOST_SHOWN + 2


WHOLE = "Never send the proof to the printer without me."


def with_fields(env, item, note=WHOLE, **fields):
    """The outcome of a rule in the person's whole message, with other fields the assistant set."""
    (outcome,) = typed(env, ("action", item), note, [{**rule(note, note.rstrip(".")), **fields}])
    return outcome


def test_the_whole_message_with_nothing_added_applies_at_once(env):
    _, cfg, store = env
    outcome = with_fields(env, mail_made(store, cfg))
    assert outcome["status"] == "applied", outcome
    assert rules(store)[WHOLE]["trust"] == "trusted"


def test_a_pause_the_assistant_added_to_the_persons_words_is_asked_and_names_what_it_pauses(env):
    _, cfg, store = env
    other = todo(store, cfg, "Send the board pack")
    outcome = with_fields(env, mail_made(store, cfg), pauses=other, until="the printer writes back")
    assert typed_rule.is_held_for(outcome) and WHOLE not in rules(store)
    assert outcome["read_back"]["pauses"] == {
        "kind": "action",
        "id": other,
        "title": "Send the board pack",
        "until": "the printer writes back",
    }
    assert reason_of(outcome) == typed_rule.REACHES


def test_a_check_the_assistant_added_to_the_persons_words_is_asked(env, monkeypatch):
    _, cfg, store = env
    monkeypatch.setitem(store.plugins.stage_checks, "example/has-text", ("example", lambda record, view: None))
    outcome = with_fields(env, mail_made(store, cfg), check="example/has-text")
    assert typed_rule.is_held_for(outcome) and outcome["read_back"]["check"] == "example/has-text"


def test_a_reach_past_the_item_is_asked_and_the_items_own_place_is_not(env):
    _, cfg, store = env
    projects = [p.id for p in store.read().list("project")][:2]
    item = mail_made(store, cfg)
    with store.transaction() as tx:
        tx.update("action", item, {"project": projects[0]}, WriteContext("pm", "trusted", "test"),
                  read_version=tx.get("action", item).version)  # fmt: skip
    for wider in (
        {"projects": [projects[1]]},
        {"projects": projects},
        {"except": [projects[1]]},
        {"task_kinds": ["notes"]},
        {"records": ["question"]},
        {"filter": {"status": "open"}},
        {"people": [store.read().list("person")[-1].id]},
    ):
        outcome = with_fields(env, item, applies_to=wider)
        assert typed_rule.is_held_for(outcome), wider
    assert outcome["read_back"]["applies"]["people"]
    own = with_fields(env, item, applies_to={"projects": [projects[0]], "records": ["action"]})
    assert own["status"] == "applied", own


def test_what_a_rule_is_said_to_be_about_adds_no_question(env):
    """It only counts how often the rule was used and groups it on a list."""
    _, cfg, store = env
    assert with_fields(env, mail_made(store, cfg), constrains=["action.add"])["status"] == "applied"


def test_the_screen_saves_the_rule_in_the_words_the_person_gives(tmp_path, env):
    ws, cfg, store = env
    cs_id = asked(env)
    app = create_app(ws, cfg, "tr-token", ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": "Bearer tr-token"}) as client:
        request = store.read().get("changeset", cs_id).data["request"]
        held = client.get(f"/api/changes/{request}").json()["changeset"]["ops"][0]["held"]
        assert (held["ask"], held["item"]) == ("typed_rule", LOST)
        done = client.post(f"/api/changesets/{cs_id}/ops/0/release", json={"text": "Never send the proof without me."})
        assert done.status_code == 200, done.text
    assert rules(store)["Never send the proof without me."]["status"] == "active"
