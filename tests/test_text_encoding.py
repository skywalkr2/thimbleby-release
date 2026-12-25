"""Every text file the core reads or writes names its encoding.

Windows opens a file with no encoding in the computer's code page, not UTF-8: a setting holding an accented name or a
curly quote then reads back garbled, or fails to read at all. This scan refuses a text read, write or open in the core
that leaves the encoding out.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEXT_CALLS = {"read_text": 0, "write_text": 1}


def _missing_encoding(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        keywords = {k.arg for k in node.keywords}
        if "encoding" in keywords:
            continue
        func = node.func
        # A path's read_text takes no positional argument and its write_text one; the core's own functions of the
        # same names take more, and are not file reads.
        if isinstance(func, ast.Attribute) and func.attr in TEXT_CALLS and len(node.args) == TEXT_CALLS[func.attr]:
            found.append(f"{path.relative_to(ROOT).as_posix()}:{node.lineno} .{func.attr}()")
        elif isinstance(func, ast.Name) and func.id == "open":
            named = [k.value for k in node.keywords if k.arg == "mode"]
            mode = node.args[1] if len(node.args) > 1 else (named[0] if named else None)
            is_binary = isinstance(mode, ast.Constant) and isinstance(mode.value, str) and "b" in mode.value
            if not is_binary:
                found.append(f"{path.relative_to(ROOT).as_posix()}:{node.lineno} open()")
    return found


def test_every_text_read_and_write_in_the_core_names_its_encoding():
    missing = [
        line
        for folder in ("engine", "api")
        for path in sorted((ROOT / folder).rglob("*.py"))
        for line in _missing_encoding(path)
    ]
    assert missing == [], "a text file opened with no encoding reads in the code page on Windows:\n" + "\n".join(
        missing
    )
