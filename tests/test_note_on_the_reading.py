"""Notes hold what is worth keeping (design 6.6): a note that talks about the reading itself (what was missing from the
message, that nothing in the lists changed) goes back once and is refused when it comes again, while a note about what
the message says, and one whose words are the message's own, stand. Six golden cases hold the kinds of note the
assistant must not make, each with a mail it was made up for."""

from __future__ import annotations

import json
from importlib import resources

import pytest
import yaml

from engine import evaluate as ev
from engine.ai.adapters import stub
from engine.applier import Context, Inputs, check
from engine.names import People
from engine.ops import CHANGESET
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_A, DEMO_B
from tests.test_knowledge_records import apply, reasons, request, source

LINT = "note-on-the-reading"
REPLY = "From: Harbor Supply <orders@example.com>\nSubject: Re: Your open payment and the reorder\n"
REMARKS = [
    "The body of the reply was not in the input, so the open payment and reorder actions are unchanged.",
    "The message body was not available, so what the clinic found is unknown.",
    "Nothing in this input changes the plan.",
]
#: Each golden case with the note it must fail on.
GOLDEN = {
    "note-message-with-no-body-is-said-in-the-summary": REMARKS[0],
    "note-cut-off-message-makes-no-note-on-what-is-missing": REMARKS[1],
    "note-reply-that-changes-nothing-makes-no-note-about-the-lists": "The open to-dos stay unchanged.",
    "note-password-changed-notice-keeps-nothing": "The password of the mail account was changed today.",
    "note-outbid-notice-keeps-nothing": "Someone placed a higher bid on the brass desk lamp.",
    "note-reply-that-leaves-something-out-keeps-no-note-about-the-gap": "The hall did not say whether parking is free.",
}


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield cfg, store
    store.close()


def found(env, text: str, *, raw: str = REPLY, note: str = "") -> list[str]:
    cfg, store = env
    cs = CHANGESET.validate_python({"ops": [{"op": "note", "text": text}]}, context={"op_models": store.plugins.ops})
    made = source(store)
    inputs = Inputs(request(store, "input", source=made), made, raw, note, "untrusted")
    ctx = Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), inputs)
    return [p.severity for p in check(cs, ctx) if p.check == LINT]


@pytest.mark.parametrize("text", REMARKS)
def test_a_note_about_the_reading_is_refused_and_no_note_is_kept(env, text):
    cfg, store = env
    before = len(store.read().list("note"))
    assert found(env, text) == ["refuse"]
    given = {"origin": "input", "trust": "untrusted", "source_id": source(store), "raw": REPLY}
    cs, statuses = apply(store, cfg, [{"op": "note", "text": text}], **given)
    assert statuses == ["refused"] and "about the reading" in reasons(store, cs)[0]
    assert len(store.read().list("note")) == before


def test_a_note_about_what_the_message_says_stands(env):
    assert found(env, "The shop is closed from December 24 to January 2.") == []
    # The words are the message's own: a note about a printer's input tray is not about the reading.
    said = "Subject: Printer\n\nThe input tray jams, so load the paper from the top until the part comes."
    assert found(env, "The input tray jams; load paper from the top.", raw=said) == []
    # And the person's own words are never held against a note made from them.
    assert found(env, "The message body font is too small.", raw="", note="the message body font is too small") == []


def test_the_lint_is_a_setting_like_any_other(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={f"checks.lints.{LINT}": "off"})
    store = Store(ws.db_path, cfg=cfg)
    try:
        assert found((cfg, store), REMARKS[0]) == []
    finally:
        store.close()


@pytest.mark.parametrize("case", GOLDEN)
def test_each_kind_of_note_not_worth_keeping_fails_its_golden_case_and_the_good_answer_passes(case, monkeypatch):
    stored = yaml.safe_load((DEMO_A / "evals" / f"{case}.yaml").read_text(encoding="utf-8"))
    good = stored["stub_answer"]
    note = {"op": "note", "text": GOLDEN[case]}

    def passes(answer: dict) -> bool:
        monkeypatch.setattr(
            ev, "set_responder", lambda r: stub.set_responder(None if r is None else lambda task: json.dumps(answer))
        )
        (result,) = ev.evaluate(DEMO_A, stub=True, runs=1, only=[case]).results
        return result.passed

    assert passes(good)
    assert not passes({**good, "ops": [*good["ops"], note]})


def test_the_reading_prompt_says_a_note_is_never_about_the_reading():
    said = " ".join(resources.files("engine.prompts").joinpath("notes.md").read_text(encoding="utf-8").split())
    assert 'Never a "note" for: - the reading itself' in said
