"""The screens' wording sheet names everything the core can show."""

import json
import re
from pathlib import Path

from engine.ops import OP_MODELS

WORDING = Path(__file__).resolve().parents[1] / "web" / "src" / "wording" / "en.json"


def test_every_core_op_has_a_label_on_screen():
    """What the assistant did is shown in words, never as an internal name such as "op.answer"."""
    words = json.loads(WORDING.read_text(encoding="utf-8"))
    assert [name for name in OP_MODELS if f"op.{name}" not in words] == []


def test_an_answer_is_shown_whole(tmp_path):
    """The person's path: an answer longer than a one-line label reads to its end in What changed."""
    from api.routes import _op_view

    long = "Today is the home screen. " * 12
    entry = {
        "op": {"op": "answer", "text": long, "cites": []},
        "label": "Answer: " + long[:150],
        "records": [],
        "index": 0,
        "status": "applied",
        "group": "g1",
    }

    class _Store:
        def read(self):
            return self

        def get(self, *args, **kwargs):
            return None

    view = _op_view(entry, _Store(), None, {})
    assert view.title == long


# The product's own name; it is the one place the words may appear.
_PRODUCT_NAME = "Thimbleby"
# "PM" as a word of capitals; a time written "6 pm" is not it.
_PROJECT_MANAGER = re.compile(r"\bPMs?\b|[Pp]roject [Mm]anager")


def _said(text: str) -> str:
    return text.replace(_PRODUCT_NAME, "")


def test_no_screen_wording_talks_to_a_project_manager():
    """The core is for anyone juggling work: the person is "you" and the assistant is {assistant}, so no entry of the
    wording sheet says "PM" or "project manager" apart from the product's name."""
    words = json.loads(WORDING.read_text(encoding="utf-8"))
    found = {k: v for k, v in words.items() if isinstance(v, str) and _PROJECT_MANAGER.search(_said(v))}
    assert found == {}


def _descriptions(model, seen=None):
    """Every field description of a settings model, with the models nested in it."""
    from pydantic import BaseModel

    seen = seen if seen is not None else set()
    if model in seen:
        return
    seen.add(model)
    for field in model.model_fields.values():
        if field.description:
            yield field.description
        stack = [field.annotation]
        while stack:
            current = stack.pop()
            stack.extend(getattr(current, "__args__", ()))
            if isinstance(current, type) and issubclass(current, BaseModel):
                yield from _descriptions(current, seen)


def test_the_settings_prompts_and_guide_a_person_or_the_assistant_reads_say_the_user_not_a_project_manager():
    """What is shown in Settings, sent to the assistant as its instructions or practice, and written in the user guide
    reads for anyone juggling work."""
    from importlib import resources

    from engine.config.schema import FILES

    texts = {f"setting: {n}": d for n, m in FILES.items() for d in _descriptions(m)}
    for package in ("engine.prompts", "engine.playbook.guidance", "engine.guide"):
        for path in resources.files(package).iterdir():
            if path.name.endswith((".md", ".txt")):
                texts[f"{package}/{path.name}"] = path.read_text(encoding="utf-8")
    found = sorted(name for name, text in texts.items() if _PROJECT_MANAGER.search(_said(text)))
    assert found == []


# A key made only for developers (its name starts with `dev.` or `internal.`) may name a browser; none does today.
_DEVELOPER_ONLY = re.compile(r"^(dev|internal)\.")
_BROWSER = re.compile(r"\bbrowsers?\b", re.I)


def test_no_screen_wording_or_setting_help_names_the_browser():
    """The app opens in its own window: what the screens say about copying, pop-ups and notifications is worded for
    "this computer", and so is every setting's help a person reads."""
    from engine import settings
    from engine.config import load_config

    words = json.loads(WORDING.read_text(encoding="utf-8"))
    said = {k: v for k, v in words.items() if isinstance(v, str) and not _DEVELOPER_ONLY.search(k)}
    shown = {s.key: s.description for s in settings.describe(load_config(None, env={})) if s.page is not None}
    found = {k: v for k, v in {**said, **shown}.items() if _BROWSER.search(v)}
    assert found == {}
    assert words["notices.browser.title"] == "This computer"


def _sheet():
    return json.loads(WORDING.read_text(encoding="utf-8"))


def test_the_lines_under_the_look_use_the_words_of_its_choices():
    """The theme and the row height have one set of words, in the menu and in Settings, and the line under each says its
    choices by those words (S-2738)."""
    from engine.config.schema import UiFile

    sheet = _sheet()
    for key in ("theme", "density"):
        line = UiFile.model_fields[key].description
        options = [text for name, text in sheet.items() if name.startswith(f"settings.option.ui.{key}.")]
        assert options and all(option in line for option in options), (key, options, line)
    assert not [name for name in sheet if name.startswith(("user.theme", "user.density"))]


def test_the_name_setting_says_the_places_the_name_shows():
    """The name shows in the heading of the menu behind the initials, on the logo and in the title of its tab (S-2736;
    `web/src/shell/Header.test.tsx` holds the places themselves)."""
    from engine.config.schema import WorkspaceFile

    sheet = _sheet()
    assert "{workspace}" in sheet["user.heading"] and "{workspace}" in sheet["app.tab_title"]
    assert "menu behind your initials" in sheet["settings.key.workspace.name"]
    line = WorkspaceFile.model_fields["name"].description
    assert all(place in line for place in ("menu behind your initials", "logo", "tab"))
