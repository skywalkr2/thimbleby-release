"""S-0407: a wording refusal on a field of several lines quotes the line that tripped it, so the retry fixes that line
and leaves the rest as it was (design 6.7). The words and the line number come from what the answer wrote."""

from __future__ import annotations

import pytest

from engine.applier import Context, Inputs, check, feedback
from engine.language_words import language_words
from engine.names import People
from engine.ops import CHANGESET
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records

TYPESETTER = next(p for p in fixture_records(DEMO_B, "person") if p.get("role") == "Typesetter")
LINK = fixture_records(DEMO_B, "project")[0]["links"][0]["url"]


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield cfg, store
    store.close()


def problems(env, text: str, title: str = "The cover files"):
    cfg, store = env
    op = {
        "op": "question.add",
        "to": TYPESETTER["id"],
        "title": title,
        "text": text,
        "matters_for": "the cover schedule",
        "links": [{"label": "Page", "url": LINK}],
    }
    cs = CHANGESET.validate_python({"summary": "", "ops": [op]}, context={"op_models": store.plugins.ops})
    ctx = Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), Inputs("REQ-1", None, "", "", "untrusted"))
    return [p for p in check(cs, ctx) if p.check == "blocked-wording"]


def test_a_field_failing_on_its_ninth_line_is_refused_with_that_line_quoted(env):
    cfg, _ = env
    phrase = language_words(cfg.language, "blocked_phrases")[0]
    lines = [f"Line {n} says nothing the reader needs checked." for n in range(1, 10)]
    lines[8] = f"Please {phrase} the final proof before the print run."
    found = problems(env, "\n".join(lines))
    assert len(found) == 1
    (problem,) = found
    assert f"avoid {phrase!r} on line 9" in problem.message
    assert problem.passage == lines[8]
    assert "say what to do" in problem.message
    # What goes back to the assistant carries the quoted line, and no other line of the field.
    sent = feedback([problem.__class__(**{**problem.__dict__, "severity": "return"})])
    assert lines[8] in sent and lines[0] not in sent


def test_a_one_line_field_is_refused_as_before_without_a_line_number(env):
    cfg, _ = env
    phrase = language_words(cfg.language, "blocked_phrases")[0]
    (problem,) = problems(env, f"Please {phrase} the final proof.")
    assert " on line " not in problem.message
    assert problem.passage is None
