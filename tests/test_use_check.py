"""What `deploy/desktop/build_support/use_check.py` judges when a release build is used (S-0805, S-1044): each verdict
passes on a sound app and fails on the fault it is there for. The run itself, on a frozen app, is the workflow's."""

import json
import sys
from pathlib import Path

import pytest

from engine.ai import learning_check, smoke
from engine.ai.adapters import stand_in

BUILD = Path(__file__).resolve().parents[1] / "deploy" / "desktop" / "build_support"
sys.path.insert(0, str(BUILD))

import use_check  # noqa: E402

FIRST, SECOND = use_check.KEPT_TODO, use_check.LATER_TODO


def test_an_app_whose_port_is_taken_must_serve_on_another_and_say_so():
    said = "launcher[1]: Port 9001 was in use, so the app is using port 9002."
    assert use_check.port_problem(9001, 9002, f"a start\n{said}\n") is None
    assert "another program holds" in use_check.port_problem(9001, 9001, said)
    assert "did not say so" in use_check.port_problem(9001, 9002, "")
    assert "did not say so" in use_check.port_problem(9001, 9002, "published 9002\nasked for 9001\n")


def test_a_page_that_draws_nothing_or_whose_press_changes_nothing_fails():
    assert use_check.page_problem(0, FIRST, []) is None
    assert "could not be used" in use_check.page_problem(1, FIRST, [])  # the browser test found no to-do to press
    assert "nothing changed" in use_check.page_problem(0, FIRST, [FIRST])  # it drew, and the press did nothing


def test_only_the_restored_copys_own_work_passes():
    assert use_check.work_problem([FIRST], [FIRST], "After the restart") is None
    newer = use_check.work_problem([FIRST], [SECOND], "After the restart")  # another copy, or none, was restored
    assert FIRST in newer and SECOND in newer
    assert SECOND in use_check.work_problem([FIRST], [FIRST, SECOND], "After the restart")
    assert "gone" in use_check.work_problem([FIRST], [], "After the restart")


def test_a_pretend_tool_call_that_was_carried_out_is_named(tmp_path):
    assert use_check.folder_problem(tmp_path) is None
    (tmp_path / "written-by-a-tool.txt").write_text("x", encoding="utf-8")
    assert "written-by-a-tool.txt" in use_check.folder_problem(tmp_path)


def test_a_wait_looks_past_an_app_that_does_not_answer_yet_and_ends_at_its_limit():
    answers = iter([OSError("refused"), None, "there"])

    def look():
        found = next(answers)
        if isinstance(found, OSError):
            raise found
        return found

    assert use_check.until(look, "It did not come") == "there"
    with pytest.raises(SystemExit, match="It did not come within 0 seconds"):
        use_check.until(lambda: None, "It did not come", 0)


def test_the_service_knows_the_apps_own_requests_and_types_a_tool_call_out_once(tmp_path):
    """The service tells the app's requests apart by the app's own words, so a change to those words shows here first,
    not on a release build. Every answer also asks for a tool, by a path in the service's own folder."""
    with use_check.service(tmp_path / "service") as ai:
        assert json.loads(ai.answer(smoke._REQUEST)) == {"ok": True}
        assert json.loads(ai.answer(learning_check.CHECK_REQUEST)) == stand_in.learn(learning_check.CHECK_REQUEST)
        note = f"<note>\n{use_check.note_for(FIRST)}\n</note>"
        typed = ai.answer(note)
        assert "<invoke name=" in typed and str(ai.folder) in typed
        assert json.loads(ai.answer(note)) == stand_in.read(note)
        call = use_check.chat_reply("x", ai.folder)["choices"][0]["message"]["tool_calls"][0]["function"]
        assert json.loads(call["arguments"])["path"].startswith(str(ai.folder))
