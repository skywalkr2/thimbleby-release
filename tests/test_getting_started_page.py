"""The Getting started page walks through setup as the app does: the same steps by the same names in the same order, and
only buttons and headings the app shows."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "docs" / "getting-started.md").read_text(encoding="utf-8")
SHEET = json.loads((ROOT / "web" / "src" / "wording" / "en.json").read_text(encoding="utf-8"))
ASSISTANT = "Reginald"


def _app_steps() -> list[str]:
    """The walkthrough's screens by the names on them, in the order the app shows them."""
    code = (ROOT / "web" / "src" / "lib" / "walkthrough.ts").read_text(encoding="utf-8")
    listed = re.search(r"SCREENS: readonly Screen\[\] = \[(.+?)\]", code, re.S)
    assert listed, "the walkthrough's list of screens isn't where this test looks for it"
    return [SHEET[f"walkthrough.screen.{screen}"] for screen in re.findall(r'"(\w+)"', listed.group(1))]


def _setup_section() -> str:
    return PAGE.split("\n## 3. The setup walkthrough\n", 1)[1].split("\n## ", 1)[0]


def _plain(text: str) -> str:
    return re.sub(r"\{[^}]*\}|<[^>]*>", "*", " ".join(text.split()).replace(ASSISTANT, "*")).casefold()


def test_the_page_has_the_apps_setup_steps_by_name_and_in_order():
    steps = _app_steps()
    assert len(steps) > 5
    assert re.findall(r"^### (.+)$", _setup_section(), re.M) == steps
    assert f"The steps are {', '.join(steps[:-1])} and {steps[-1]}," in " ".join(_setup_section().split())


def test_every_name_the_setup_section_sets_in_bold_is_one_the_app_shows():
    said = "\n".join(_plain(str(v)) for v in SHEET.values())
    # A bold lead-in ends in a colon, a comma or a full stop, and is no name.
    named = [n for n in re.findall(r"\*\*(.+?)\*\*", " ".join(_setup_section().split())) if n[-1] not in ":,."]
    assert len(named) > 15
    assert [n for n in dict.fromkeys(named) if _plain(n) not in said] == []
