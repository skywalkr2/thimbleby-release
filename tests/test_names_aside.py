"""A configured name is not read as a guarded word (design 4.6, S-0937).

The lints that read a language word list read a copy of the text with every configured name set aside, each matched
whole and with its exact capitals; the text kept and every other check read the text as written. Names come from
records made here, common words as a person's system might be called; the people and the assistant's name come from
the fixtures and the settings.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from engine import names_aside
from engine.applier import Context, Inputs, check
from engine.names import People
from engine.ops import CHANGESET
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records
from tests.test_knowledge_records import request, source

NOW = datetime(2026, 10, 20, 9, 0, tzinfo=UTC)
_TEST = WriteContext(actor="pm", trust="trusted", op="test.names-aside")
PEOPLE = fixture_records(DEMO_B, "person")
TYPESETTER = next(p for p in PEOPLE if p.get("role") == "Typesetter")
PROJECT = fixture_records(DEMO_B, "project")[0]
LINK = PROJECT["links"][0]["url"]


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()


def named(env, kind: str, *names: str) -> None:
    _, _, store = env
    with store.transaction() as tx:
        for name in names:
            if kind == "glossary_entry":
                data = {"term": name, "meaning": "a system", "text": name, "origin": "person", "learned_at": NOW}
            else:
                data = {"name": name}
            tx.create(kind, data, _TEST)


def found(env, ops, *, actor="assistant", summary="", inputs=None) -> list[str]:
    _, cfg, store = env
    cs = CHANGESET.validate_python({"summary": summary, "ops": ops}, context={"op_models": store.plugins.ops})
    ctx = Context(
        store,
        cfg,
        People(store, cfg),
        tuple(store.plugins.ops),
        inputs or Inputs("REQ-1", None, "", "", "untrusted"),
        actor=actor,
    )
    return [p.check for p in check(cs, ctx)]


def ask(title: str, text: str = "") -> dict:
    """A question to someone else, so the checks on text written for a reader apply."""
    return {
        "op": "question.add",
        "to": TYPESETTER["id"],
        "title": title,
        "text": text,
        "matters_for": "the cover schedule",
        "links": [{"label": "Page", "url": LINK}],
    }


def do(text: str) -> dict:
    return {"op": "action.add", "text": text, "owners": ["me"], "evidence": {"quote": "the notes said so"}}


# ---- the names are set aside, whole and with their capitals ------------------------------------------------------


@pytest.mark.parametrize("name", ["Ledger", "Tally", "Packet"])
def test_a_question_naming_a_configured_system_called_an_internal_word_passes(env, name):
    _, cfg, _ = env
    cfg.language.internal_terms = ["ledger", "tally", "packet"]
    title, text = f"Is {name} down?", f"{name} has been down since this morning."
    assert "bookkeeping" in found(env, [ask(title, text)]), "unconfigured, the word is the app's own"
    named(env, "project", name)
    assert "bookkeeping" not in found(env, [ask(title, text)])
    assert "bookkeeping" in found(env, [ask(title, text.lower())]), "an ordinary, lowercase use is still caught"


def test_a_configured_name_is_set_aside_from_each_of_the_word_list_lints(env):
    named(env, "glossary_entry", "Confirm", "Ledger")
    assert "blocked-wording" not in found(env, [ask("Is Confirm's export ready?")])
    assert "blocked-wording" not in found(env, [do("Check Confirm's export")])
    assert "blocked-wording" in found(env, [ask("Can you confirm the export?")])
    assert "blocked-wording" in found(env, [do("Check whether the export is ready")])
    # reasoning-in-title reads the copy: a name holding a reasoning phrase is not one.
    named(env, "team", "Nothing Recorded")
    assert "reasoning-in-title" not in found(env, [ask("Who owns Nothing Recorded?")])
    assert "reasoning-in-title" in found(env, [ask("Who owns it? Nothing recorded says")])
    # vague-question reads the copy of the title and the text.
    named(env, "project", "What Next")
    assert "vague-question" not in found(env, [ask("What Next is late: who has it?")])
    assert "vague-question" in found(env, [ask("what next")])


def test_a_summary_and_a_message_to_someone_else_are_read_with_names_set_aside(env):
    named(env, "organization", "Findings Group", "Remove Co")
    project = {"op": "project.add", "name": "Another book", "summary": "Findings Group has the proofs."}
    assert "summary-is-status" not in found(env, [project])
    again = {"op": "project.add", "name": "Another book", "summary": "We found a mismatch."}
    assert "summary-is-status" in found(env, [again])
    # asks-to-take-away: a name that holds the phrase is not a request to take something away.
    named(env, "project", "Remove Old Files")
    kept = ask("Could you send the proof?", "Please send the proof for Remove Old Files.")
    assert "asks-to-take-away" not in found(env, [kept])
    asked = ask("Could you send the proof?", "Please remove old files from the folder.")
    assert "asks-to-take-away" in found(env, [asked])


def test_the_longest_name_wins_a_name_inside_a_longer_word_is_not_set_aside_and_capitals_must_match(env):
    named(env, "project", "Ledger", "Ledger Export", "Tally")
    _, _, store = env
    names = names_aside.NamesAside(store.read())
    assert names.aside("Ledger Export and Ledger are down") == f"{names_aside.ASIDE} and {names_aside.ASIDE} are down"
    assert names.aside("Tallyho, tally and Tally's total") == f"Tallyho, tally and {names_aside.ASIDE}'s total"
    assert names.aside("the ledger") == "the ledger"
    assert names.aside("  ") == "  " and names.aside("") == ""


def test_every_kind_of_configured_name_is_set_aside(env):
    named(env, "team", "Blue Team")
    named(env, "organization", "Orange Org")
    named(env, "glossary_entry", "Green Term")
    _, _, store = env
    names = names_aside.NamesAside(store.read())
    full = TYPESETTER["full_name"]
    first = full.split()[0]
    text = f"{full}, {first}, Blue Team, Orange Org and Green Term"
    aside = names_aside.ASIDE
    assert names.aside(text) == f"{aside}, {aside}, {aside}, {aside} and {aside}"
    for alias in TYPESETTER.get("aliases") or []:
        assert names.aside(alias) == names_aside.ASIDE


# ---- what stays caught -------------------------------------------------------------------------------------------


def test_ordinary_uses_of_a_guarded_word_are_still_caught_beside_a_configured_name(env):
    _, cfg, _ = env
    cfg.language.internal_terms = ["ledger", "tally"]
    named(env, "project", "Confirm", "Ledger")
    assert "blocked-wording" in found(env, [do("confirm the print run")])
    assert "bookkeeping" in found(env, [ask("Is the ledger right?")])
    assert "bookkeeping" in found(env, [ask("Is Ledger down?", "Also the tally is off.")])


def test_the_reviewed_case_a_recognized_entity_in_a_question_passes_and_a_disallowed_one_is_still_held(env):
    _, cfg, store = env
    named(env, "project", "Timeline")
    assert "blocked-wording" not in found(env, [ask("Is Timeline ready for Friday?")])
    assert "blocked-wording" in found(env, [ask("Can you confirm Timeline?")])
    # A question chasing a date the input gave a day ago is held for its age, name or no name.
    came = datetime.fromisoformat(store.clock()) - timedelta(days=1)
    src = source(store, received_at=came)
    chase = ask("Is Timeline ready for Friday?") | {"asks_about": "date"}
    inputs = Inputs(request(store, "input", source=src), src, "", "", "untrusted")
    assert "chase-too-soon" in found(env, [chase], inputs=inputs)
    assert cfg.checks.lints["chase-too-soon"] == "return"


def test_known_limit_with_a_system_named_confirm_a_sentence_opening_confirm_the_date_is_not_caught(env):
    named(env, "project", "Confirm")
    assert "blocked-wording" not in found(env, [do("Confirm the date with the printer")])
    assert "blocked-wording" in found(env, [do("Please confirm the date with the printer")])


def test_the_other_checks_read_the_text_as_written(env):
    _, cfg, store = env
    assistant = cfg.workspace.assistant_name
    named(env, "project", assistant)
    log = {"op": "record.log", "project": PROJECT["id"], "text": f"Reported by {assistant}, Oct 20"}
    assert "names-assistant" in found(env, [log]), "the check on the assistant's name still sees a configured name"
    # The text kept is the text written: nothing in it was replaced.
    op = ask("Is Ledger down?", "Ledger is down.")
    named(env, "project", "Ledger")
    cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})
    ctx = Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), Inputs("REQ-1", None, "", "", "untrusted"))
    check(cs, ctx)
    assert cs.ops[0].title == "Is Ledger down?" and names_aside.ASIDE not in cs.ops[0].text


# ---- the names are looked up only when needed, once per check ----------------------------------------------------


@pytest.fixture
def lookups(monkeypatch):
    calls: list[int] = []
    real = names_aside.configured_names

    def counted(view):
        calls.append(1)
        return real(view)

    monkeypatch.setattr(names_aside, "configured_names", counted)
    return calls


def test_a_changeset_with_no_text_for_the_word_list_lints_looks_up_no_names(env, lookups):
    named(env, "project", "Ledger")
    bare = {"op": "project.add", "name": "Another book"}
    found(env, [bare])
    assert lookups == []


def test_a_changeset_several_of_those_lints_read_looks_up_the_names_once(env, lookups):
    named(env, "project", "Ledger")
    ops = [
        ask("Is Ledger down?", "Please remove old files too."),
        do("Confirm the print run"),
        {"op": "project.add", "name": "Another book", "summary": "We found a mismatch."},
    ]
    found(env, ops)
    assert len(lookups) == 1
