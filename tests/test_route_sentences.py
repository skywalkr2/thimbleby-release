"""S-0334: the read-all route writes no sentence for the screen. What a person reads about a source that couldn't be
read (`today.arrived.problem.*`) comes from the wording sheet, worded by the screen from the route's kinds and reasons;
a sentence written in the route fails here."""

from __future__ import annotations

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROUTE = "today_arrived_check"


def _function(tree: ast.AST, name: str) -> ast.FunctionDef:
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


def sentences_in(fn: ast.FunctionDef) -> list[str]:
    """Strings of three words or more a function writes, leaving out its docstring and what it only logs."""
    skip: set[int] = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.FunctionDef) and ast.get_docstring(node, clean=False) is not None:
            skip.add(id(node.body[0].value))  # type: ignore[attr-defined]
        if isinstance(node, ast.JoinedStr):  # the pieces of an f-string are reported once, as the whole
            skip |= {id(part) for part in node.values}
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"exception", "warning", "info", "debug", "error"}
        ):
            for part in ast.walk(node):
                skip.add(id(part))
    found = []
    for node in ast.walk(fn):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in skip
            and len(node.value.split()) >= 3
        ):
            found.append(node.value)
        if isinstance(node, ast.JoinedStr):  # an f-string is a sentence built here
            found.append(ast.unparse(node))
    return found


def test_the_read_all_route_writes_no_sentence_for_the_screen():
    tree = ast.parse((ROOT / "api" / "routes.py").read_text(encoding="utf-8"))
    assert sentences_in(_function(tree, ROUTE)) == []


def test_the_guard_finds_a_sentence_written_in_a_route():
    code = (
        "def route():\n"
        '    """Doc string with words."""\n'
        '    log.exception("a logged line is fine")\n'
        '    return f"{name} could not be read"\n'
    )
    tree = ast.parse(code)
    assert sentences_in(_function(tree, "route")) == ["f'{name} could not be read'"]


def test_the_words_about_an_unread_source_are_in_the_wording_sheet():
    words = json.loads((ROOT / "web" / "src" / "wording" / "en.json").read_text(encoding="utf-8"))
    for key in ("failed", "failed_plain", "offline", "throttled"):
        assert words[f"today.arrived.problem.{key}"].strip()


#: The watcher's functions that word a problem, a question or a notice for the screen: none writes a sentence itself.
WATCHER_SENTENCES = (
    "missing_connector",
    "plain_what",
    "advice_for",
    "problem_text",
    "_maybe_ask",
    "_tell_unreadable",
    "record_crash",
    # the paths that make the busy note, the missing-source error, a failed read's note and the other notes of a read
    "refresh",
    "_refresh",
    "_failed_read",
    "_record_older_copy",
    "_compare",
    "confirm_removals",
    "wait_for_files",
    "_hand_in_recent",
    "_hand_in_window",
)


def test_the_watcher_writes_no_sentence_for_the_screen():
    tree = ast.parse((ROOT / "engine" / "watch.py").read_text(encoding="utf-8"))
    written = {name: sentences_in(_function(tree, name)) for name in WATCHER_SENTENCES}
    assert {name: found for name, found in written.items() if found} == {}
    constants = {t.id for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
    assert constants.isdisjoint({"WHAT_TO_DO", "WHAT_WENT_WRONG", "WENT_WRONG_GENERIC", "ALREADY_READING"})


def test_the_guard_finds_a_literal_busy_note_in_the_refresh_path():
    code = (
        "def refresh(source_id):\n"
        "    if not lock.acquire(blocking=False):\n"
        '        return Result(source_id, "busy", note="Already reading this source right now")\n'
        '    raise StoreError(f"There is no source called {source_id}")\n'
    )
    found = sentences_in(_function(ast.parse(code), "refresh"))
    assert "Already reading this source right now" in found
    assert any("There is no source called" in f for f in found)
    real = _function(ast.parse((ROOT / "engine" / "watch.py").read_text(encoding="utf-8")), "refresh")
    assert "sources.busy" in ast.unparse(real)


def test_the_watchers_sentences_are_in_the_sheet_the_server_words_from():
    import yaml

    sheet = yaml.safe_load((ROOT / "engine" / "defaults" / "source_advice.yaml").read_text("utf-8"))
    for key in (
        "sources.what.auth",
        "sources.what.no_access",
        "sources.what.not_found",
        "sources.what.outage",
        "sources.what.unreadable",
        "sources.what.generic",
        "sources.todo.auth",
        "sources.todo.no_access",
        "sources.todo.not_found",
        "sources.todo.outage",
        "sources.todo.unreadable",
        "sources.missing.no_plugin",
        "sources.missing.not_installed",
        "sources.missing.turned_off",
        "sources.missing.stopped",
        "sources.missing.not_read",
        "sources.settings_dont_fit",
        "sources.busy",
        "sources.cant_read",
        "sources.cant_read_why",
        "sources.unreadable.title.one",
        "sources.unreadable.title.other",
        "sources.unreadable.text",
        "sources.unreadable.item",
        "sources.crash",
        "sources.no_source",
    ):
        assert str(sheet.get(key, "")).strip(), key


def _is_words(node: ast.AST) -> bool:
    """Whether an expression is words written here: quoted text, an f-string, a `"...".format(...)`, or pieces joined or
    chosen between. A name, an attribute or a call (`said(key)`, `str(err)`) is not."""
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str)
    if isinstance(node, ast.JoinedStr):
        return True
    if isinstance(node, ast.BinOp):
        return _is_words(node.left) or _is_words(node.right)
    if isinstance(node, ast.IfExp):
        return _is_words(node.body) or _is_words(node.orelse)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        return _is_words(node.func.value)
    return False


def _details_written_in(source: str) -> list[str]:
    """Each `detail=` of an `HTTPException(...)` that is written as words in the route, whatever its length."""
    return [
        ast.unparse(keyword.value)
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "HTTPException"
        for keyword in node.keywords
        if keyword.arg == "detail" and _is_words(keyword.value)
    ]


def _route_files() -> list[Path]:
    return sorted((ROOT / "api").glob("*.py"))


def test_the_routes_write_no_sentence_in_a_refusal():
    """S-1097 and S-1098: every detail any route file refuses with comes from the server's wording by key (`said`),
    never written in the route; a name, such as the reason an engine function returned, is fine."""
    written = {path.name: _details_written_in(path.read_text(encoding="utf-8")) for path in _route_files()}
    assert {name: found for name, found in written.items() if found} == {}
    assert len(_route_files()) > 30


def test_the_guard_finds_a_sentence_written_in_a_refusal():
    code = (
        "def route():\n"
        '    raise HTTPException(status_code=422, detail="Choose a person.")\n'
        '    raise HTTPException(status_code=409, detail=f"{name} is taken")\n'
        '    raise HTTPException(status_code=404, detail="not found")\n'
        '    raise HTTPException(status_code=409, detail=said("routes.already_so"))\n'
        "    raise HTTPException(status_code=409, detail=why)\n"
        "    raise HTTPException(status_code=409, detail=str(err))\n"
    )
    assert _details_written_in(code) == ["'Choose a person.'", "f'{name} is taken'", "'not found'"]


def test_every_key_a_route_says_is_in_the_sheet_and_fills_its_places():
    import re

    import yaml

    sheet = yaml.safe_load((ROOT / "engine" / "defaults" / "route_words.yaml").read_text("utf-8"))
    source = "\n".join(path.read_text(encoding="utf-8") for path in _route_files())
    used = set(re.findall(r'said\(\s*"((?:routes|secrets)\.[a-z0-9_]+)"', source))
    assert used and used <= set(sheet), used - set(sheet)
    # The engine says some of them for a route: a failure code's sentence (`route_words.REFUSAL_KEYS`), or one more than
    # one route refuses with. Every key named there is in the sheet too.
    engine = "\n".join(path.read_text("utf-8") for path in sorted((ROOT / "engine").rglob("*.py")))
    named = set(re.findall(r'"(routes\.[a-z0-9_]+)"', engine))
    named |= set(re.findall(r'said\(\s*"(secrets\.[a-z0-9_]+)"', engine))
    assert named and named <= set(sheet), named - set(sheet)
    used |= named
    assert set(sheet) <= used, set(sheet) - used
    from engine.route_words import said

    assert said("routes.too_large", name="a.pdf", limit=25.0) == "a.pdf is larger than 25 MB"
    assert said("routes.problem_sentence", first="T", rest="hat name is taken") == "That name is taken."


def test_every_said_call_fills_exactly_the_places_of_its_sentence():
    """A route that leaves a place unfilled, or fills one the sentence lacks, fails only when that refusal is met."""
    import re

    import yaml

    sheet = yaml.safe_load((ROOT / "engine" / "defaults" / "route_words.yaml").read_text("utf-8"))
    wrong = []
    for path in _route_files():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "said":
                key = node.args[0].value  # type: ignore[attr-defined]
                places = set(re.findall(r"\{(\w+)", re.sub(r"\{\{|\}\}", "", sheet[key])))
                given = {k.arg for k in node.keywords}
                if places != given:
                    wrong.append((path.name, node.lineno, key))
    assert wrong == []
