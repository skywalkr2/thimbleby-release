"""The guide names buttons, menu entries and headings as the app does: every name it sets in bold is in the app's own
words. A bold lead-in, which ends in a colon, a comma or a full stop, is no name."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _plain(text: str) -> str:
    return re.sub(r"\{[^}]*\}|<[^>]*>", "*", " ".join(text.split())).casefold()


def test_every_name_the_guide_sets_in_bold_is_one_the_app_shows():
    guide = " ".join((ROOT / "engine" / "guide" / "guide.md").read_text(encoding="utf-8").split())
    sheet = json.loads((ROOT / "web" / "src" / "wording" / "en.json").read_text(encoding="utf-8"))
    sources = [*(ROOT / "engine" / "defaults").rglob("*.yaml"), *(ROOT / "plugins").rglob("*.py")]
    said = "\n".join([*(_plain(str(v)) for v in sheet.values()), *(_plain(p.read_text("utf-8")) for p in sources)])
    named = [n for n in re.findall(r"\*\*(.+?)\*\*", guide) if n[-1] not in ":,."]
    assert len(named) > 40
    assert [n for n in dict.fromkeys(named) if _plain(n) not in said] == []
