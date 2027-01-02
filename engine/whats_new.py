"""What's new: the highlights of each version, shown once on a page in the app after an upgrade and kept under Help.

They are written once, in `CHANGELOG.md`: a version's section starts with `### What's new`, a list of
`- **Title.** One or two sentences.`, each with an optional line under it that names a picture
(`  ![What it shows](web/public/whats-new/<file>.png)`). `uv run python -m engine.whats_new` writes them to
`engine/defaults/whats-new.json`, which the app is installed with, so nothing is fetched and the page works offline. The
self-check refuses a file that isn't what the changelog says, and a highlight that breaks the form (`problems`).

Which of them a person still has to see is worked out from one small file in the workspace's private folder, which stays
on this computer: the last version whose highlights were seen. A new workspace starts with the version that made it. A
workspace that has no such file was made by a version before this page: it is shown the running version's highlights,
and those after the version an update it just had came from."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from packaging.version import Version

from engine.state_file import changing, write_whole

REPO = Path(__file__).resolve().parents[1]
CHANGELOG = "CHANGELOG.md"
SHIPPED = Path(__file__).resolve().parent / "defaults" / "whats-new.json"
#: Where the pictures are kept, and the folder the built screens serve them from.
PICTURES = "web/public/"
TITLE = "### What's new"
#: The last version seen, in the private folder.
STATE_FILE = "whats-new.json"
#: The most characters of one highlight, its title and its words together.
MOST_CHARS = 240

_VERSION = re.compile(r"##\s+(\S+)(?:\s+\((.*)\))?\s*$")
_HIGHLIGHT = re.compile(r"- \*\*(.+?)\*\*\s*(.*)$")
_PICTURE = re.compile(r"!\[(.*?)\]\((.+?)\)\s*$")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}$")


# ---- the highlights, from the changelog ----------------------------------------------------------------------------


def read_changelog(text: str) -> tuple[list[dict[str, Any]], list[tuple[int, str]]]:
    """The versions that have highlights, newest first as the changelog has them, and what is wrong with any of them as
    (line, message)."""
    versions: list[dict[str, Any]] = []
    wrong: list[tuple[int, str]] = []
    version: dict[str, Any] | None = None
    started = inside = False  # whether the version's section has begun, and whether its list is being read
    item: dict[str, Any] | None = None
    for number, line in enumerate(text.splitlines(), start=1):
        if heading := _VERSION.match(line):
            date = (heading[2] or "").strip()
            version = {"version": heading[1], "date": date if _DATE.match(date) else None, "highlights": []}
            started = inside = False
            continue
        if version is None or not line.strip():
            continue
        if line.strip() == TITLE:
            if started:
                wrong.append((number, f'"{TITLE}" comes first in the section of {version["version"]}'))
            started, inside, item = True, True, None
            versions.append(version)
            continue
        started = True
        if line.startswith("#"):
            inside = False
        if not inside:
            continue
        if line.startswith("- "):
            found = _HIGHLIGHT.match(line)
            if found is None:
                wrong.append((number, "a highlight starts with its title in bold: - **Title.** What it does"))
                item = None
                continue
            title = found[1].strip().removesuffix(".").strip()
            item = {"title": title, "words": found[2].strip(), "picture": None, "line": number}
            version["highlights"].append(item)
        elif item is not None and line.startswith("  "):
            if picture := _PICTURE.match(line.strip()):
                item["picture"] = {"shows": picture[1].strip(), "file": picture[2].strip()}
            else:
                item["words"] = f"{item['words']} {line.strip()}".strip()
        else:
            wrong.append((number, "only highlights stand under What's new"))
    return versions, wrong


def problems(root: Path = REPO) -> list[tuple[int, str]]:
    """What is wrong with the highlights the changelog holds, each with its line."""
    versions, wrong = read_changelog((root / CHANGELOG).read_text(encoding="utf-8"))
    for version in versions:
        if not version["highlights"]:
            wrong.append((0, f"{version['version']} has the title {TITLE!r} and no highlight"))
        for item in version["highlights"]:
            line, title, words = item["line"], item["title"], item["words"]
            if not title:
                wrong.append((line, "a highlight has no title"))
            if not words:
                wrong.append((line, f'"{title}" says nothing under its title'))
            if (size := len(f"{title}. {words}")) > MOST_CHARS:
                wrong.append((line, f'"{title}" is {size} characters long; {MOST_CHARS} is the most'))
            if re.search(r"[*`\[\]<>]", title + words):
                wrong.append((line, f'"{title}" holds marks; the page shows plain words'))
            picture = item["picture"]
            if picture is None:
                continue
            if not picture["file"].startswith(f"{PICTURES}whats-new/") or not (root / picture["file"]).is_file():
                wrong.append((line, f'the picture of "{title}" isn\'t at {picture["file"]}'))
            if not picture["shows"]:
                wrong.append((line, f'the picture of "{title}" doesn\'t say what it shows'))
    return wrong


def build(text: str) -> str:
    """The file the app is installed with, from the changelog's text."""
    versions, _ = read_changelog(text)
    for version in versions:
        for item in version["highlights"]:
            del item["line"]
            if item["picture"] is not None:
                item["picture"]["file"] = item["picture"]["file"].removeprefix(PICTURES)
    return json.dumps([v for v in versions if v["highlights"]], ensure_ascii=False, indent=2) + "\n"


# ---- what a person is shown ----------------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def releases() -> tuple[dict[str, Any], ...]:
    """The versions that have highlights, newest first."""
    found = [r for r in json.loads(SHIPPED.read_text(encoding="utf-8")) if _version(r["version"]) is not None]
    return tuple(sorted(found, key=lambda r: Version(r["version"]), reverse=True))


def running() -> str:
    from engine import update_offer

    return update_offer.current_version()


def _version(text: object) -> Version | None:
    """A version to compare, or none for what isn't one, as when a copy can't tell its own."""
    try:
        found = Version(str(text))
    except ValueError:  # not a version, or a number too long to read
        return None
    return None if found.local == "unknown" else found


def _file(ws: Any) -> Path:
    return Path(ws.private_dir) / STATE_FILE


def _seen(ws: Any) -> Version | None:
    try:
        data = json.loads(_file(ws).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return _version(data.get("version")) if isinstance(data, dict) else None


def _write(ws: Any, version: str) -> None:
    write_whole(_file(ws), json.dumps({"version": version}, separators=(",", ":")))


def _came_from(ws: Any, now: Version) -> Version | None:
    """The version the app was before the update that brought this one, when the app updated itself. Until the new
    version has said it runs, the update's plan still says it."""
    from engine import app_update

    for found in (app_update.read_result(ws), app_update.read_plan(ws)):
        if found is not None and found.get("status", "ok") == "ok" and _version(found.get("version")) == now:
            return _version(found.get("from"))
    return None


def unseen(ws: Any) -> list[dict[str, Any]]:
    """The versions whose highlights the person hasn't seen, newest first: none for a version older than one seen."""
    now = _version(running())
    if now is None:
        return []
    after = _seen(ws) or _came_from(ws, now)
    if after is None:
        return [r for r in releases() if Version(r["version"]) == now]
    return [r for r in releases() if after < Version(r["version"]) <= now]


def page(ws: Any) -> str | None:
    """The web page of the running version's release, when an update or the last look for one named it."""
    from engine import app_update, update_offer

    now = _version(running())
    for found in (app_update.read_result(ws), update_offer.kept(ws.private_dir)):
        if now is None or found is None or _version(found.get("version")) != now:
            continue
        address = found.get("page")
        if isinstance(address, str) and address.startswith("https://"):
            return address
    return None


def last_seen(ws: Any) -> str | None:
    """The newest version whose highlights the person has seen, as a backup says it; none when nothing says so."""
    seen = _seen(ws)
    return None if seen is None else str(seen)


def carry_over(ws: Any, seen: object) -> None:
    """A workspace was restored from a copy that says what the person had seen, so only what is newer is news to them.
    A version after the running one, or what isn't a version, says nothing."""
    before, now = _version(seen), _version(running())
    if before is not None and now is not None and before <= now:
        _write(ws, str(before))


def start_new(ws: Any) -> None:
    """A workspace was just made: whoever made it starts with this version, so nothing in it is news to them."""
    if _version(running()) is not None:
        _write(ws, running())


def settle(ws: Any) -> None:
    """The app opens a workspace. A version with nothing to show counts as seen, and a workspace of an earlier version
    gets its file, so what is still to be seen stays so when the next version comes before the person has looked."""
    now = _version(running())
    if now is None:
        return
    with changing(_file(ws)):
        seen, waiting = _seen(ws), unseen(ws)
        if not waiting:
            if seen is None or seen < now:
                _write(ws, running())
        elif seen is None:
            oldest = Version(waiting[-1]["version"])
            earlier = next((r["version"] for r in releases() if Version(r["version"]) < oldest), "0")
            _write(ws, str(_came_from(ws, now) or earlier))


def mark_seen(ws: Any) -> None:
    """The person has seen what is new: the page doesn't open by itself again, and Today's line on the update goes."""
    from engine import app_update

    now = _version(running())
    with changing(_file(ws)):
        seen = _seen(ws)
        if now is not None and (seen is None or seen < now):
            _write(ws, running())
    app_update.mark_seen(ws)


def main() -> int:
    wrong = problems()
    for line, message in wrong:
        print(f"{CHANGELOG}:{line}: {message}")
    if wrong:
        return 1
    write_whole(SHIPPED, build((REPO / CHANGELOG).read_text(encoding="utf-8")))
    print(f"Wrote {SHIPPED.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
