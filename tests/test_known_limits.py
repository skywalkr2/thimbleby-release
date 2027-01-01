"""What the app leaves out is said where a person meets it, and each version's notes, which the release's download page
shows, keep a short "Good to know" list. What the list says of the app is what the app has."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import yaml

from engine.help import guide_sections

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "deploy" / "desktop" / "build_support"))
from release_tools import release_notes  # noqa: E402

TITLE = "Good to know"
WORDS = json.loads((REPO / "web" / "src" / "wording" / "en.json").read_text(encoding="utf-8"))
CHANGES = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")


def lists() -> list[str]:
    """Each version's own list, newest first."""
    return [part.split("\n#")[0] for part in CHANGES.split(f"### {TITLE}\n")[1:]]


def test_each_versions_notes_keep_a_short_list_that_promises_nothing():
    """S-3250: every version's notes have the list: a few short lines, and no word that says a thing is on its way."""
    versions = re.findall(r"^## (\S+) \(", CHANGES, re.M)
    assert len(lists()) == len(versions) >= 1
    notes = release_notes(CHANGES.replace("(unreleased)", "(2030-01-01)"), versions[0])
    assert f"### {TITLE}\n" in notes
    for text in lists():
        lines = re.findall(r"^- .*(?:\n  .*)*", text, re.M)
        assert 0 < len(lines) <= 8
        assert all(line.startswith("- **") and len(" ".join(line.split())) <= 320 for line in lines)
        assert not re.search(r"\b(yet|soon|planned|coming|later version|next version|for now|so far)\b", text, re.I)


def test_no_screen_and_no_page_of_the_guide_lists_what_is_missing():
    """S-3250: no list of missing things in Help, at the end of setup or in the guide."""
    assert not [s.title for s in guide_sections() if re.search(r"doesn't do|not built|known (gaps|limits)", s.title)]
    assert not [key for key, text in WORDS.items() if isinstance(text, str) and "doesn't do yet" in text]
    for page in ("README.md", "docs/install.md", "docs/getting-started.md", "engine/guide/guide.md"):
        assert "doesn't do yet" not in (REPO / page).read_text(encoding="utf-8"), page


def test_each_limit_is_said_where_a_person_meets_it():
    """S-3250: on the screen, or in the part of the guide that screen's question leads to."""
    # Taking an account away, signing out of it, and choosing what to connect: what was read stays.
    assert "what it already read stays in your work" in WORDS["sources.remove_text"]
    assert "Delete everything in Settings, Advanced" in WORDS["sources.remove_text_delete"]
    assert "What was already read stays" in WORDS["sign_in.confirm.stays"]
    # The search box says what it looks through and what it doesn't.
    assert "schedule, finished to-dos, mail or notes" in WORDS["search.covers"]
    # Setup's last screen and the setting say when the app can tell a person something.
    assert "only while its window is open" in WORDS["walkthrough.done.window_only"]
    assert "when the app isn't open" in WORDS["reminders.where.title"]
    guide = " ".join((REPO / "engine" / "guide" / "guide.md").read_text(encoding="utf-8").split())
    assert "It tells you only while its window is open" in guide
    assert "not through mail, notes, the schedule, finished to-dos or email addresses" in guide
    # The installers, on the page that says how to open them.
    assert "unsigned" in (REPO / "docs" / "install.md").read_text(encoding="utf-8")


def test_the_list_says_what_the_app_has():
    text = " ".join(lists()[0].split())
    spec = (REPO / "deploy" / "desktop" / "build_support" / "thimbleby_macos.spec").read_text(encoding="utf-8")
    needs = re.search(r'"LSMinimumSystemVersion": "(\d+)', spec).group(1)
    assert f"macOS {needs} or later" in text
    # English, until another language's word lists are shipped.
    offered = yaml.safe_load((REPO / "engine" / "defaults" / "languages.yaml").read_text(encoding="utf-8"))
    assert {tag.split("-")[0] for tag in offered["languages"]} == {"en"} and "It is in English" in text
    # As many ways that cost nothing as setup shows, in the same version's notes.
    kinds = yaml.safe_load((REPO / "catalog" / "ai-endpoints.yaml").read_text(encoding="utf-8"))
    assert len([k for k in kinds["endpoints"] if k.get("free_way")]) == 2
    assert "two ways that cost nothing" in " ".join(CHANGES.split())
    # What search says of itself on screen is what the list says of it.
    assert "schedule, finished to-dos, mail or notes" in WORDS["search.covers"]
    assert "Mail, notes, the schedule, finished to-dos and email addresses are not searched" in text
    # The page of Settings the list sends a person to exists.
    assert f"**{WORDS['settings.section.today']}**" in text


def test_the_guide_names_how_a_problem_an_idea_and_the_numbers_reach_the_makers():
    """S-1993: the guide names each way by the words on its button, and the version's notes say they go from the app."""
    text = " ".join((REPO / "engine" / "guide" / "guide.md").read_text(encoding="utf-8").split())
    for key in ("feedback.open", "feedback.kind.problem", "feedback.kind.comment", "alpha.open", "alpha.share"):
        assert f"**{WORDS[key]}**" in text, key
    assert f"**{WORDS['feedback.open']}**" in (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
