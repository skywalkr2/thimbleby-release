"""What a person sends the maintainers (design 7, Help): a problem report, an idea or a comment, or the alpha's numbers.
Each goes to the maintainers' web form, once, when the person presses Send on the exact content shown.

The request is one JSON body with `kind` (`problem`, `comment` or `numbers`), `words`, `reply_to` (the person's address,
when they gave one), `version`, `system` and `problems` (the masked problem lines the person was shown), and, when the
person left them in, `details` (the app's recent log lines, scrubbed, as shown), and nothing else: no workspace, folder,
host name, account or record text. Only a problem carries problem lines or details; for the other kinds `problems` is
empty and there are no details, whatever was handed in. No part is longer than the form's limit
(`defaults/report_limits.json`, a copy of the form's own); one that is over is never sent.
It goes through the core's web client, limited to the one host of the configured address. The address is the setting
`ui.report_to`, else the build's fact `report_to`; with neither, nothing can be sent.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from engine import problems as problems_mod
from engine.net import LOCAL, WebClient
from engine.shipped import product


def _limits() -> dict[str, int]:
    found = json.loads((Path(__file__).parent / "defaults" / "report_limits.json").read_text(encoding="utf-8"))
    return {key: value for key, value in found.items() if not key.startswith("_")}


#: The most characters of each part, as the form accepts them (a copy of the form's own file).
LIMITS = _limits()

#: The packages whose code places an exception's frames are kept for.
OWN_PACKAGES = ("engine/", "api/")
_ADDRESS = re.compile(r"(?<![^\s@<>\"'])[^\s@<>\"']++@[^\s@<>\"']+\.[A-Za-z]{2,}")

#: What is sent, as the form names it.
Kind = Literal["problem", "comment", "numbers"]

Why = Literal["offline", "busy", "refused", "unavailable", "certificate"]
_WHY: dict[str, Why] = {
    "offline": "offline",
    "certificate": "certificate",
    "throttled": "busy",
    "auth": "refused",
    "no_access": "refused",
}


@dataclass(frozen=True)
class Outcome:
    ok: bool
    why: Why | None = None


def address(chosen: str = "", facts: dict[str, Any] | None = None) -> str | None:
    """Where a report goes: the settings' address, else the build's. None when there is none, or it is neither https
    nor on this computer."""
    facts = product() if facts is None else facts
    found = chosen.strip() or facts.get("report_to")
    if not isinstance(found, str):
        return None
    parts = urlsplit(found)
    if parts.hostname and (parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in LOCAL)):
        return found
    return None


def system_text() -> str:
    """The operating system with its real version and the processor type, such as "macOS 15.2 arm64": no computer
    name and no user (`run_record.system_text`)."""
    from engine.run_record import system_text as said

    return said()[: LIMITS["system"]]


#: The most characters of an exception's message a report carries.
MESSAGE_MAX = 2000


def exception_lines(
    error: BaseException, *, masker: Callable[[str | None], str] | None = None, folders: dict[str, str] | None = None
) -> list[str]:
    """An exception as its type, its message and one line per frame inside the app's own packages, as
    `file:line in function`: never a variable's value and never the code's text. The type and the places are code and
    stay as they are; the message is masked, with each value it quotes hidden unless it is a word of the code."""
    from engine.app_log import error_type, own_frames

    def hide(text: str | None) -> str:
        return scrub(text or "", masker=masker, folders=folders)

    kind = type(error).__name__
    said = problems_mod.hide_message(
        error_type(error), problems_mod.cut_first(str(error), MESSAGE_MAX), hide, problems_mod.code_words(error)
    )
    if len(said) > MESSAGE_MAX:
        said = said[: MESSAGE_MAX - 1] + "…"
    return [f"{kind}: {said}", *(f"  {place}" for place in own_frames(error, OWN_PACKAGES))]


def scrub(
    text: str, *, masker: Callable[[str | None], str] | None = None, folders: dict[str, str] | None = None
) -> str:
    """The text with what must not leave replaced: first each folder of `folders` by its name (the home folder as "~",
    the workspace as "<workspace>"), so a folder whose name holds a space is taken whole, then secrets, paths, hosts
    and the person's own names (the core's mask), then any email address left."""
    hide = masker or problems_mod.mask
    text = hide(problems_mod.swap_folders(text, (folders or {}).items()))
    return _ADDRESS.sub(problems_mod.ADDRESS, text)


def units(text: str) -> int:
    """The length of `text` as the form counts it: in UTF-16 code units, so a character outside the basic plane (most
    emoji) counts twice."""
    return len(text.encode("utf-16-le")) // 2


def fit(text: str, limit: int) -> str:
    """The newest lines that fit in `limit` characters as the form counts them, the oldest dropped first; a newest line
    longer than the limit keeps its end."""
    if units(text) <= limit:
        return text
    kept: list[str] = []
    size = 0
    for line in reversed(text.split("\n")):
        cost = units(line) + (1 if kept else 0)
        if size + cost > limit:
            if not kept:
                end = line
                while end and units(end) > limit:
                    end = end[max(1, units(end) - limit) // 2 or 1 :]
                kept.append(end)
            break
        kept.append(line)
        size += cost
    return "\n".join(reversed(kept))


def _newest(text: str, most: int) -> str:
    """The end of a text, from the start of a line (of a word, in a line longer than that): all a report can show of it
    once it is masked, so a log of any size is masked in the same short time."""
    if len(text) <= most:
        return text
    text = text[-most:]
    line = text.find("\n")
    if line >= 0:
        return text[line + 1 :]
    word = re.search(r"\s", text)
    return text[word.end() :] if word is not None else text


def details_text(
    log_text: str,
    *,
    error: BaseException | None = None,
    masker: Callable[[str | None], str] | None = None,
    folders: dict[str, str] | None = None,
    limit: int | None = None,
) -> str:
    """The technical details: the exception (when there is one) then the last lines of the app's log, scrubbed and
    trimmed to the form's limit with the oldest log lines dropped first. No AI: the same input gives the same text."""
    limit = LIMITS["details"] if limit is None else limit
    head = "\n".join(exception_lines(error, masker=masker, folders=folders)) if error else ""
    tail = scrub(_newest(log_text.strip("\n"), limit * problems_mod.READ_FACTOR), masker=masker, folders=folders)
    room = max(0, limit - units(head) - (1 if head and tail else 0))
    return fit("\n".join(part for part in (head, fit(tail, room) if tail else "") if part), limit)


#: The most characters of a stopped request's last answer a report may carry, and the room its heading takes; the
#: answer travels in the details part, so the log lines are trimmed by this much when an answer is offered.
ANSWER_MAX = 19000
ANSWER_HEADING_ROOM = 1000


def answer_block(answer: str, made: str, *, gaps: Callable[[str], str] | None = None) -> str:
    """The assistant's last answer as a report carries it: a heading line saying which request, then the answer as
    kept, cut at `ANSWER_MAX`. Names and addresses stay, since the person sees exactly this text before choosing to
    send it; a password or a code the app knows has a gap (`gaps`)."""
    cut = gaps(answer) if gaps is not None else answer
    while units(cut) > ANSWER_MAX:
        cut = cut[: ANSWER_MAX - (units(cut) - ANSWER_MAX)]
    return f"The assistant's last answer, from the request made {made}:\n{cut}"


#: How many characters in a row of the assistant's or a service's words make a line hold them.
PRIVATE_RUN = 40


def _plain(text: str) -> str:
    return " ".join(text.casefold().split())


def without_private(
    text: str, material: list[str], removed: str, masker: Callable[[str | None], str] | None = None
) -> tuple[str, int]:
    """The part with each line that holds `PRIVATE_RUN` characters in a row of the material (as kept or as masked, case
    and spacing ignored) put as `removed`, and how many lines were. The material is what can carry the assistant's or a
    service's words: kept answers, round reasons, failed runs' error text and the content log. The rest of the part is
    left as it was, so a report always goes, with only what may hold the person's material taken out. No AI: the same
    input gives the same answer."""
    lines = text.split("\n")
    where: dict[str, list[int]] = {}
    for n, line in enumerate(lines):
        said = _plain(line)
        for i in range(len(said) - PRIVATE_RUN + 1):
            where.setdefault(said[i : i + PRIVATE_RUN], []).append(n)
    if not where:
        return text, 0
    hit: set[int] = set()
    for item in material:
        for form in {_plain(item), _plain(masker(item)) if masker is not None else ""}:
            for i in range(len(form) - PRIVATE_RUN + 1):
                hit.update(where.get(form[i : i + PRIVATE_RUN], ()))
    if not hit:
        return text, 0
    return "\n".join(removed if n in hit else line for n, line in enumerate(lines)), len(hit)


def with_answer(details: str, answer: str) -> str:
    """The details part as sent when the person included the answer: the details (when any), a blank line, then the
    answer block exactly as previewed."""
    return "\n\n".join(part for part in (details, answer) if part)


def hides_for(masker: Callable[[str | None], str], gaps: Callable[[str], str]) -> Callable[[str | None], str]:
    """The report's mask with a gap for each password or code the app knows, left out first, so no name or address
    hidden inside one leaves the rest of it standing."""
    return lambda text: masker(gaps(text or ""))


def details_for(
    ws: Any,
    store: Any,
    cfg: Any,
    *,
    gaps: Callable[[str], str] | None = None,
    error: BaseException | None = None,
    answer_offered: bool = False,
) -> str:
    """The details for this workspace: the end of its own log file, scrubbed with the workspace's own names, with a gap
    for each password or code the app knows (`gaps`). When an answer is offered with the report, the log lines leave
    room for it."""
    from engine import secrets_kept
    from engine.app_log import log_path

    path = log_path(ws)
    size = 0
    try:
        with path.open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - LIMITS["details"] * 4))
            raw = handle.read().decode("utf-8", "replace")
    except OSError:
        raw = ""
    lines = raw.split("\n")
    if size > LIMITS["details"] * 4:
        lines = lines[1:]  # the first line may be cut in two
    try:
        hide = problems_mod.masker_for(ws, store, cfg)
    except Exception:  # the shape-based masking still applies
        hide = problems_mod.Masker()
    folders = {str(Path.home()): "~", str(ws.root): "<workspace>"}
    room = ANSWER_MAX + ANSWER_HEADING_ROOM if answer_offered else 0
    hides = hides_for(hide, gaps or secrets_kept.door(store, cfg).known)
    return details_text("\n".join(lines), error=error, masker=hides, folders=folders, limit=LIMITS["details"] - room)


def send(
    to: str,
    *,
    words: str,
    reply_to: str,
    version: str,
    problems: str,
    details: str = "",
    kind: Kind = "problem",
    web_for: Callable[[str], Any] | None = None,
) -> Outcome:
    """Post it, named as what it is. Only a problem carries the problem lines and the details. Never raises: the outcome
    says why it did not go, as a reason the screen puts in words."""
    from engine.connectors import ConnectorError

    if kind != "problem":
        problems = details = ""
    body = {"words": words, "reply_to": reply_to, "version": version, "system": system_text(), "problems": problems}
    if details:
        body["details"] = details
    if any(units(value) > LIMITS[key] for key, value in body.items()):
        return Outcome(False, "refused")  # the form would refuse it: nothing is sent
    client = web_for(to) if web_for else WebClient([urlsplit(to).hostname or ""])
    try:
        response = client.post(to, json={"kind": kind, **body}, headers={"Accept": "application/json"})
    except ConnectorError as err:
        return Outcome(False, _WHY.get(err.kind, "unavailable"))
    finally:
        if web_for is None:
            client.close()
    if 200 <= response.status < 300:
        return Outcome(True)
    if response.status == 429:
        return Outcome(False, "busy")
    return Outcome(False, "refused" if 400 <= response.status < 500 else "unavailable")
