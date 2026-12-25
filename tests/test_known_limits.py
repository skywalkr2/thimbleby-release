"""What this alpha doesn't do yet is one list: the user guide's section, which Help opens, copied word for word into the
version's notes, which the release's download page shows. What the list says of the app is what the app has."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import yaml

from engine.help import guide_sections, section_id

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "deploy" / "desktop" / "build_support"))
from release_tools import release_notes  # noqa: E402

TITLE = "What this alpha doesn't do yet"
WORDS = json.loads((REPO / "web" / "src" / "wording" / "en.json").read_text(encoding="utf-8"))


def limits() -> str:
    return next(s.text for s in guide_sections() if s.title == TITLE)


def test_the_download_page_and_help_show_the_same_list():
    changes = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    dated = changes.replace("(unreleased)", "(2030-01-01)")  # a release's notes are made once its section is dated
    notes = release_notes(dated, "0.1.0")
    assert f"### {TITLE}\n\n{limits()}\n" in notes
    # Help and the end of setup open that section by its id, under its own name.
    views = (REPO / "web" / "src" / "lib" / "views.ts").read_text(encoding="utf-8")
    assert re.search(r'LIMITS_SECTION = "([^"]+)"', views).group(1) == section_id(TITLE)
    assert WORDS["help.limits"] == WORDS["walkthrough.done.limits"] == TITLE


def test_the_list_says_what_the_app_has():
    text = " ".join(limits().split())
    spec = (REPO / "deploy" / "desktop" / "build_support" / "thimbleby_macos.spec").read_text(encoding="utf-8")
    needs = re.search(r'"LSMinimumSystemVersion": "(\d+)', spec).group(1)
    assert f"macOS {needs} or later" in text
    # English only, until another language's word lists are shipped.
    offered = yaml.safe_load((REPO / "engine" / "defaults" / "languages.yaml").read_text(encoding="utf-8"))
    assert {tag.split("-")[0] for tag in offered["languages"]} == {"en"} and "English only" in text
    # As many ways that cost nothing as setup shows.
    kinds = yaml.safe_load((REPO / "catalog" / "ai-endpoints.yaml").read_text(encoding="utf-8"))
    free = [k for k in kinds["endpoints"] if k.get("free_way")]
    assert len(free) == 2 and "Two ways cost nothing" in text
    # What search says of itself on screen is what the list says of it.
    assert "schedule, finished to-dos, mail or notes" in WORDS["search.covers"]
    assert "It doesn't look through mail, notes, the schedule, finished to-dos" in text
    # The page of Settings the list sends a person to exists.
    assert f"**{WORDS['settings.section.today']}**" in text


def test_the_guide_names_how_a_problem_an_idea_and_the_numbers_reach_the_makers():
    """S-1993: the guide names each way by the words on its button, and the version's notes say they go from the app."""
    text = " ".join((REPO / "engine" / "guide" / "guide.md").read_text(encoding="utf-8").split())
    for key in ("feedback.open", "feedback.kind.problem", "feedback.kind.comment", "alpha.open", "alpha.share"):
        assert f"**{WORDS[key]}**" in text, key
    assert f"**{WORDS['feedback.open']}**" in (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
