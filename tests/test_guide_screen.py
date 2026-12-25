"""S-1851: the user guide is readable from Help, free and offline. One read-only route returns its sections, in words a
screen can draw as plain text; S-1852's text-size setting is checked here too, since both reach the same screens."""

from __future__ import annotations

import socket

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from api.app import create_app
from engine.config.schema import UiFile
from engine.help import Section, guide_sections, readable_text, section_id
from engine.workspace import init_workspace

TOKEN = "guide-token"
#: The section the couldn't-load and account-refused lines link to (`TROUBLE_SECTION` in web/src/ui/TroubleLink.tsx).
TROUBLE = "when-something-goes-wrong"


_connect = socket.socket.connect


def _only_this_computer(sock: socket.socket, address: object) -> None:
    """No network: only this computer itself is reached, as Windows does to make an event loop's own pair of ends."""
    if not (isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1")):
        raise OSError("no network in tests")
    _connect(sock, address)


@pytest.fixture
def api(tmp_path, monkeypatch):
    # No AI account and no network: the guide is read from the install, so it opens with neither.
    monkeypatch.setattr("socket.socket.connect", _only_this_computer)
    ws = init_workspace(tmp_path / "ws", git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/", "storage.backups.automatic": False})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui")
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client


def test_the_guide_route_returns_every_section_in_order_with_no_ai_account_or_network(api):
    r = api.get("/api/guide")
    assert r.status_code == 200
    got = r.json()["sections"]
    assert [s["title"] for s in got] == [s.title for s in guide_sections()]
    assert all(s["text"].strip() for s in got)
    # The ids last: the lines that link to a section name it by id.
    assert TROUBLE in [s["id"] for s in got]
    assert len({s["id"] for s in got}) == len(got)


def test_the_guide_needs_the_install_token_like_every_other_route(api):
    r = TestClient(api.app).get("/api/guide")
    assert r.status_code in (401, 403)


def test_the_guides_words_have_no_markup_and_its_wrapped_lines_are_joined(api):
    sections = {s["id"]: s["text"] for s in api.get("/api/guide").json()["sections"]}
    trouble = sections[TROUBLE]
    assert "**" not in trouble and "`" not in trouble
    # Source lines wrapped at the width of the file read as one paragraph: the paragraph is one line.
    waiting = next(
        line for line in trouble.split("\n") if line.startswith("Every waiting item says why and until when.")
    )
    assert "picks up where it was" in waiting
    # A list keeps one line per item, each with its "- ".
    screens = next(t for i, t in sections.items() if i.startswith("the-screens"))
    assert sum(1 for line in screens.split("\n") if line.startswith("- ")) >= 10


def test_readable_text_keeps_items_and_numbers_and_drops_marks_from_messy_source():
    source = (
        "A paragraph wrapped\nat the file's width, with **bold** and `a command`.\n\n\n"
        "- one item\n  that goes on\n- another\n"
        "1. a step\n   continued\n2. the next step\n"
        "### A heading inside\ntext after it\n\n   \n"
        "<b>not markup</b> stays words"
    )
    assert readable_text(source).split("\n") == [
        "A paragraph wrapped at the file's width, with bold and a command.",
        "- one item that goes on",
        "- another",
        "1. a step continued",
        "2. the next step",
        "A heading inside text after it",
        "<b>not markup</b> stays words",
    ]
    assert readable_text("") == ""


def test_a_section_id_is_its_title_in_lower_case_words_and_never_empty():
    assert section_id("When something goes wrong") == TROUBLE
    assert (
        section_id("How do I add a vacation calendar? (who is away)") == "how-do-i-add-a-vacation-calendar-who-is-away"
    )
    assert section_id("?!") == "section"


def test_a_guide_with_a_section_that_has_no_words_still_reads(tmp_path):
    guide = tmp_path / "guide.md"
    guide.write_text("# Guide\n\n## Empty\n\n## Full\nWords.\n", encoding="utf-8")
    assert [(s.title, readable_text(s.text)) for s in guide_sections(guide)] == [("Empty", ""), ("Full", "Words.")]
    assert Section("Empty", "") in guide_sections(guide)


def test_the_text_size_setting_defaults_to_normal_and_takes_only_its_three_steps(api):
    assert UiFile().text_size == "normal"
    for step in ("normal", "larger", "largest"):
        assert UiFile(text_size=step).text_size == step
    for wrong in ("huge", "150%", "", 2):
        with pytest.raises(ValidationError):
            UiFile(text_size=wrong)
    assert api.get("/api/runtime-config").json()["text_size"] == "normal"
