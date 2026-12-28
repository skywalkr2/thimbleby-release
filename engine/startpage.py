"""The starting window's page, and what each way of not starting says.

The page is one bundled file (`engine/defaults/starting.html`) filled from the wording sheet and the brand's mark; it
shows the steps as they finish and turns into one of the messages. A failure is classified here from its type and
error number, never from message text, and never shown raw: the details are only copied when the person asks."""

from __future__ import annotations

import errno
import html
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from engine import brandmark, shipped

PAGE = Path(__file__).resolve().parent / "defaults" / "starting.html"
#: The steps the starting window lists, in order, by wording key.
STEPS = ("desktop.step.workspace", "desktop.step.app", "desktop.step.screens")
#: The steps the window lists while the app updates itself, in order, by wording key (`engine.app_update.STEPS`).
UPDATE_STEPS = tuple(f"desktop.update.step.{name}" for name in ("copy", "download", "check", "install", "open"))
#: What the window can show: the starting steps, an update's steps, the failed-update screen, or the screen that says
#: the copy of the work isn't back yet (Try again and Quit only).
VIEWS = ("start", "update", "failed", "unrestored")
#: Error numbers that mean the disk has no room, and that something else holds the address the app needs.
_FULL = {errno.ENOSPC, errno.EDQUOT}
_HELD = {errno.EADDRINUSE, errno.EACCES, 10048, 10013}


def causes(error: BaseException) -> list[BaseException]:
    """The error and what led to it, outermost first: the app starts on the server's thread, so what stopped it reaches
    the window as the cause of a plainer error."""
    chain: list[BaseException] = []
    current: BaseException | None = error
    while current is not None and current not in chain:
        chain.append(current)
        current = current.__cause__ or current.__context__
    return chain


def classify(error: BaseException) -> str:
    """Which message a failure to start gets: disk_full, elsewhere, in_use, not_answering, ports, config,
    half_restored, held or other."""
    from engine.config.loader import ConfigError
    from engine.handover import Refused
    from engine.launcher import NotAnswering, PortsTaken
    from engine.storage.lease import LeaseHeld
    from engine.workspace import HalfRestored

    chain = causes(error)
    for item in chain:
        if isinstance(item, Refused):
            return "elsewhere"
        if isinstance(item, LeaseHeld):
            return "in_use" if item.here else "elsewhere"
        if isinstance(item, NotAnswering):
            return "not_answering"
        if isinstance(item, PortsTaken):
            return "ports"
        if isinstance(item, ConfigError) and item.unknown:
            return "config"
        if isinstance(item, HalfRestored):
            return "half_restored"
    for item in chain:
        number = getattr(item, "errno", None) if isinstance(item, OSError) else None
        if number in _FULL:
            return "disk_full"
        if number in _HELD:
            return "held"
    return "other"


def message(words: Mapping[str, str], kind: str) -> tuple[str, str]:
    """The title and the text of a way of not starting."""
    return words[f"desktop.problem.{kind}.title"], words[f"desktop.problem.{kind}.text"]


def engine_message(words: Mapping[str, str], facts: Mapping[str, Any]) -> tuple[str, str]:
    """What a computer without the engine that draws the window is told, naming the page to get it from."""
    title, text = message(words, "webview")
    return title, text.format(address=facts.get("windows_engine_page") or "Microsoft")


def page(
    words: Mapping[str, str],
    version: str = "",
    brand: Path = brandmark.BRAND_FOLDER,
    *,
    view: str = "start",
    reason: str = "",
    facts: Mapping[str, Any] | None = None,
    problem: tuple[str, str] | None = None,
) -> str:
    """The starting window's page, in the person's words. `view` is what it shows from the first moment, with no script
    needed: the starting steps, an update's steps (`version` is the one running), or the failed-update screen
    (`version` is the one still running, `reason` why the update didn't finish). `facts` are the build's own
    (`catalog/product.yaml` when not given): wherever the page offers to copy the details, it says where a person can
    send them, when the build names a place. With a `problem` (its title and text) the page opens on that message."""
    if view not in VIEWS:
        raise ValueError(f"unknown view {view!r}")
    steps = "".join(f'<li><span class="m" aria-hidden="true"></span>{html.escape(words[k])}</li>' for k in STEPS)
    update_steps = "".join(
        f'<li><span class="m" aria-hidden="true"></span>{html.escape(words[k])}<span class="d"></span></li>'
        for k in UPDATE_STEPS
    )
    heading, subtitle = words["desktop.starting.title"], words["desktop.starting.subtitle"]
    if view == "update":
        heading, subtitle = words["desktop.update.title"], words["desktop.update.subtitle"]
    elif view == "failed":
        heading, subtitle = (
            words["desktop.update.failed.title"].format(version=version),
            words["desktop.update.failed.text"],
        )
    elif view == "unrestored":
        heading, subtitle = (
            words["desktop.update.unrestored.title"],
            words["desktop.update.failed.title"].format(version=version),
        )
    marks = {
        "mark_day": _inline(brand / "mark-day.svg", "d"),
        "mark_night": _inline(brand / "mark-night.svg", "n"),
    }
    values = {
        "title": html.escape(words["desktop.title"]),
        "heading": html.escape(heading),
        "subtitle": html.escape(subtitle),
        "version": html.escape(words["desktop.starting.version"].format(version=version)) if version else "",
        "steps": steps,
        "step_count": str(len(STEPS)),
        "view": view,
        "update_steps": update_steps,
        "update_count": str(len(UPDATE_STEPS)),
        "failed_reason": html.escape(reason),
        "open_app": html.escape(words.get("desktop.open", "")),
        "quit_app": html.escape(words.get("desktop.quit", "")),
        "details_to": _details_to(words, shipped.product() if facts is None else facts),
        "copy_details": html.escape(words["desktop.copy_details"]),
        "try_again": html.escape(words["desktop.try_again"]),
        "earlier_use": html.escape(words.get("desktop.earlier.use", "")),
        "earlier_fresh": html.escape(words.get("desktop.earlier.fresh", "")),
        **marks,
    }
    text = PAGE.read_text(encoding="utf-8")
    for name, value in values.items():
        text = text.replace("{{" + name + "}}", value)
    if problem is not None:
        said = script_problem(*problem).replace("<", "\\u003c")  # inside the page a "<" could end the script
        text = text.replace("</body>", f"<script>{said}</script>\n</body>")
    return text


def _details_to(words: Mapping[str, str], facts: Mapping[str, Any]) -> str:
    """The line that says where to send the copied details: the address a person can write to, else the form on the
    makers' site, which is the site the app's reports go to (`report_to`); nothing in a build that names neither. The
    address the app itself posts to is never shown: a person can't open it."""
    address = facts.get("feedback_to")
    if isinstance(address, str) and address.strip():
        said = words["desktop.details_to"].format(address=address.strip())
    elif site := _site_of(facts.get("report_to")):
        said = words["desktop.details_to_site"].format(site=site)
    else:
        return ""
    return f'<p class="msg to">{html.escape(said)}</p>'


def _site_of(address: Any) -> str:
    """The web site an address is on ("https" and its host), or nothing when it isn't a secure web address."""
    parts = urlsplit(address.strip()) if isinstance(address, str) else None
    return f"https://{parts.netloc}" if parts and parts.scheme == "https" and parts.hostname else ""


def _inline(path: Path, prefix: str) -> str:
    """A brand SVG as inline markup, its ids made distinct so two marks on one page don't share a gradient."""
    text = path.read_text(encoding="utf-8")
    text = text.split("?>", 1)[-1] if text.lstrip().startswith("<?xml") else text
    for ident in ("ground", "brass", "dimple-pattern", "thimble-clip"):
        text = text.replace(f'id="{ident}"', f'id="{prefix}-{ident}"').replace(
            f"url(#{ident})", f"url(#{prefix}-{ident})"
        )
    return text.strip()


def script_tick(done: int) -> str:
    return f"tick({int(done)})"


def script_problem(title: str, text: str) -> str:
    return f"problem({json.dumps(title)}, {json.dumps(text)})"


def script_choice(title: str, found: str, facts: str, text: str) -> str:
    return f"choice({json.dumps(title)}, {json.dumps(found)}, {json.dumps(facts)}, {json.dumps(text)})"


def script_update_tick(done: int, fraction: float | None, detail: str) -> str:
    return f"update_tick({int(done)}, {json.dumps(fraction)}, {json.dumps(detail)})"


def script_resume(title: str, sub: str) -> str:
    return f"resume({json.dumps(title)}, {json.dumps(sub)})"
