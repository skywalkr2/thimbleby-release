"""The third-party notices: every library the app holds, with its version, its licence and the licence text its authors
ship, plus the Python that runs it, the web screens' libraries and the data the app carries under its own licence.

A desktop build writes the file once, from the libraries it froze (`deploy/desktop/build_support/freeze_common.py`),
and carries it beside its code (`engine/_shipped/THIRD-PARTY-NOTICES.txt`). A command-line install or a checkout makes
the same text from the libraries installed with it, so what is listed is always what runs. The web screens' part is
written when they are built (`web/scripts/notices.mjs`) and read from the built screens.
"""

from __future__ import annotations

import importlib.metadata
import re
import sys
from collections.abc import Iterable
from pathlib import Path

from engine.shipped import PACKAGED, shipped

NAME = "THIRD-PARTY-NOTICES.txt"
#: The web screens' part, written into the built screens by their build.
WEB_NAME = "third-party-notices.txt"
_LICENCE_FILE = re.compile(r"(?i)^(licen[cs]e|copying|notice|copyright)")
_RULE = "=" * 78


def name_of(raw: str) -> str:
    """A library's name as package indexes compare them (PEP 503)."""
    return re.sub(r"[-_.]+", "-", raw).lower()


def licence_of(dist: importlib.metadata.Distribution) -> str:
    """A distribution's licence from its metadata: its SPDX expression, else its short licence field, else its licence
    classifiers; `unknown` when it states none."""
    meta = dist.metadata
    value = meta.get("License-Expression") or ""
    if not value:
        field = (meta.get("License") or "").strip()
        value = field if 0 < len(field) <= 80 and "\n" not in field else ""
    if not value:
        value = "; ".join(c.split("::")[-1].strip() for c in meta.get_all("Classifier") or [] if "License" in c)
    return value or "unknown"


def shipped_distributions(root: str = "thimbleby", extras: Iterable[str] = ("desktop",)) -> list:
    """The installed distributions the app runs with: its own requirements and the extras named, and theirs in turn,
    as their markers choose them on this computer. The app's own distribution is not among them."""
    from packaging.requirements import Requirement

    seen: dict[str, importlib.metadata.Distribution] = {}
    todo = [(root, tuple(extras))]
    while todo:
        name, wanted = todo.pop()
        try:
            dist = importlib.metadata.distribution(name)
        except importlib.metadata.PackageNotFoundError:
            continue
        for line in dist.requires or []:
            requirement = Requirement(line)
            marker = requirement.marker
            if marker is not None and not any(marker.evaluate({"extra": extra}) for extra in (*wanted, "")):
                continue
            key = name_of(requirement.name)
            if key not in seen:
                try:
                    seen[key] = importlib.metadata.distribution(requirement.name)
                except importlib.metadata.PackageNotFoundError:
                    continue
                todo.append((requirement.name, tuple(requirement.extras)))
    return sorted(seen.values(), key=lambda d: name_of(d.metadata["Name"]))


def licence_texts(dist: importlib.metadata.Distribution) -> list[tuple[str, str]]:
    """The licence, copying and notice files a distribution ships in its metadata folder, as (file name, text)."""
    found: list[tuple[str, str]] = []
    for path in dist.files or []:
        parts = path.parts
        if not parts or not parts[0].endswith(".dist-info") or not _LICENCE_FILE.match(path.name):
            continue
        try:
            found.append((path.name, Path(path.locate()).read_text(encoding="utf-8", errors="replace").strip()))
        except OSError:
            continue
    return found


def python_part(dists: Iterable[importlib.metadata.Distribution]) -> str:
    lines = [_RULE, "Python libraries", _RULE]
    for dist in dists:
        meta = dist.metadata
        lines += ["", f"--- {meta['Name']} {dist.version} ({licence_of(dist)}) ---"]
        texts = licence_texts(dist)
        if not texts:
            author = meta.get("Author") or meta.get("Author-email") or meta.get("Maintainer") or ""
            home = meta.get("Home-page") or next(iter(meta.get_all("Project-URL") or []), "")
            lines.append("This library ships no licence file; its licence is named above.")
            lines += [f"Author: {author}"] if author else []
            lines += [f"Project: {home.split(',')[-1].strip()}"] if home else []
        for filename, text in texts:
            lines += [f"[{filename}]", text, ""]
    return "\n".join(lines)


def interpreter_part() -> str:
    """Python itself, which brings OpenSSL, SQLite and the other libraries its licence file lists."""
    found = [Path(sys.base_prefix) / "lib" / f"python{sys.version_info[0]}.{sys.version_info[1]}" / "LICENSE.txt"]
    found.append(Path(sys.base_prefix) / "LICENSE.txt")
    text = next((p.read_text(encoding="utf-8", errors="replace").strip() for p in found if p.is_file()), "")
    version = ".".join(str(n) for n in sys.version_info[:3])
    lines = [_RULE, f"Python {version}", _RULE]
    lines.append(text or "Python Software Foundation License Version 2 (PSF-2.0)")
    return "\n".join(lines)


def data_part(folder: Path | None = None) -> str:
    """The licences of data the app carries (such as the Unicode time-zone names), from the shipped licence folder."""
    folder = folder if folder is not None else shipped("licenses")
    lines = [_RULE, "Data", _RULE]
    for path in sorted(folder.glob("*.txt")) if folder.is_dir() else []:
        lines += ["", f"--- {path.stem} ---", path.read_text(encoding="utf-8", errors="replace").strip()]
    return "\n".join(lines)


def web_part(screens: Path | None = None) -> str:
    """The web screens' part, as their build wrote it; a line saying so when the screens were built without it."""
    path = (screens if screens is not None else shipped("web")) / WEB_NAME
    if path.is_file():
        return path.read_text(encoding="utf-8", errors="replace").strip()
    return "\n".join([_RULE, "Web libraries", _RULE, "(the screens were built without their notices)"])


def make(version: str, dists: Iterable[importlib.metadata.Distribution] | None = None) -> str:
    """The whole notices text."""
    head = (
        f"Third-party notices for Thimbleby {version}\n\n"
        "This app includes the software below. Each part is listed with its version, its licence and the licence text "
        "its authors ship. Thimbleby's own licence is in LICENSE and NOTICE."
    )
    parts = [head, interpreter_part(), python_part(shipped_distributions() if dists is None else dists)]
    parts += [web_part(), data_part()]
    return "\n\n".join(parts) + "\n"


def current(packaged: Path = PACKAGED) -> str:
    """The notices of this copy of the app: the file a build wrote, else made now from what is installed."""
    path = packaged / NAME
    if path.is_file():
        return path.read_text(encoding="utf-8", errors="replace")
    from engine import __version__

    return make(__version__)
