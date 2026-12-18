"""The main screens' time budget (design 6.13): each request's time is kept with its route, and a main screen whose
route is slower than `server.slow_screen_ms` on three loads in a row is one incident, until three loads in a row are
fast again. An incident is offered only in Report a problem, never as a Today line; it has a fingerprint (the screen
and the day it began), so the same screen slow again the same day is the same incident, and once one has been sent
with a report its fingerprint is kept in the workspace's private folder, so it is never offered again, whatever
restarts happen. The times themselves live in this process only. A request's time says how long the app took, never
what was in it, so the text drafted from it holds no names."""

from __future__ import annotations

import json
import logging
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

#: How many loads in a row make a screen slow, and how many make it fast again.
RUN = 3

#: Each main screen, and the route that loads its list. A route not named here is logged and never a screen.
SCREEN_ROUTES: dict[str, str] = {
    "/api/today/queue": "today",
    "/api/today/todo": "todos",
    "/api/open-items": "todos",
    "/api/people": "people",
    "/api/changes": "changes",
}
SCREENS = tuple(dict.fromkeys(SCREEN_ROUTES.values()))


@dataclass
class _Screen:
    recent: deque[float] = field(default_factory=lambda: deque(maxlen=RUN))
    showing: bool = False
    #: The day the current incident began (ISO date); part of its fingerprint.
    began: str = ""


class SlowScreens:
    """The recent load times of each main screen, and which are slow now."""

    def __init__(self, limit_ms: int):
        self.limit_ms = limit_ms
        self._lock = threading.Lock()
        self._screens: dict[str, _Screen] = {}

    def note(self, route: str, ms: float) -> None:
        """Keep one request's time. Logged for every route; a main screen's route also counts toward its screen."""
        log.info("request %s took %.0f ms", route, ms)
        screen = SCREEN_ROUTES.get(route)
        if screen is None:
            return
        with self._lock:
            state = self._screens.setdefault(screen, _Screen())
            state.recent.append(ms)
            if len(state.recent) < RUN:
                return
            if not state.showing and all(t > self.limit_ms for t in state.recent):
                state.showing = True
                state.began = datetime.now(UTC).date().isoformat()
            elif state.showing and all(t <= self.limit_ms for t in state.recent):
                state.showing = False

    def slow(self) -> dict[str, float]:
        """The screens that are slow now, each with the seconds its latest load took."""
        with self._lock:
            return {name: s.recent[-1] / 1000 for name, s in self._screens.items() if s.showing and s.recent}

    def incidents(self) -> list[tuple[str, str, float]]:
        """The incidents under way, as (fingerprint, screen, seconds the latest load took), one per screen."""
        with self._lock:
            return [
                (fingerprint_of(name, s.began), name, s.recent[-1] / 1000)
                for name, s in self._screens.items()
                if s.showing and s.recent
            ]


def fingerprint_of(screen: str, began: str) -> str:
    """The identity of an incident: the screen and the day it began."""
    return f"{screen}@{began}"


REPORTED_FILE = "slow-screens-reported.json"


def reported(ws: Any) -> set[str]:
    """The fingerprints of the incidents already sent with a report. Kept in the workspace's private folder, so they
    outlast a restart; an unreadable file reads as none."""
    try:
        found = json.loads((ws.private_dir / REPORTED_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {x for x in found if isinstance(x, str)} if isinstance(found, list) else set()


def mark_reported(ws: Any, fingerprints: Any) -> None:
    """Remember that these incidents were sent, so they are never offered again."""
    from engine.state_file import write_whole

    kept = sorted(reported(ws) | set(fingerprints))
    write_whole(ws.private_dir / REPORTED_FILE, json.dumps(kept, indent=2) + "\n")


@dataclass(frozen=True)
class Offer:
    """One incident as Report a problem offers it."""

    fingerprint: str
    screen: str
    name: str
    seconds: float
    title: str
    text: str


def offers(ws: Any, cfg: Any, store: Any, limit_ms: int | None = None) -> list[Offer]:
    """The incidents under way that have not been sent, one copy of each, in the order of the screens."""
    from engine.sides import word

    found = for_workspace(ws.root, limit_ms if limit_ms is not None else cfg.server.slow_screen_ms)
    done, seen, out = reported(ws), set(), []
    for fingerprint, screen, seconds in found.incidents():
        if fingerprint in done or fingerprint in seen:
            continue
        seen.add(fingerprint)
        title, text = report_text(cfg, store, screen, seconds, found.limit_ms)
        out.append(Offer(fingerprint, screen, word(cfg, f"slow_screen.name.{screen}"), round(seconds, 1), title, text))
    return out


_by_workspace: dict[str, SlowScreens] = {}
_registry_lock = threading.Lock()


def for_workspace(root: Path | str, limit_ms: int | None = None) -> SlowScreens:
    """The one record of a workspace's load times in this process. `limit_ms` sets the limit when it is given."""
    with _registry_lock:
        found = _by_workspace.setdefault(str(root), SlowScreens(limit_ms if limit_ms is not None else 3000))
        if limit_ms is not None:
            found.limit_ms = limit_ms
        return found


def report_text(cfg: Any, store: Any, screen: str, seconds: float, limit_ms: int) -> tuple[str, str]:
    """A report for the product's maintainers about a slow screen, as a title and the text, for the person to read and
    send (the app sends nothing): the screen's name, how long it took, the limit, and how many records of each kind
    the workspace holds (counts only). Nothing in it names a person, project or file."""
    from engine.sides import word

    name = word(cfg, f"slow_screen.name.{screen}")
    held = ", ".join(f"{count} {kind}" for kind, count in counts_of(store).items())
    title = word(cfg, "slow_screen.report_title").format(screen=name)
    text = word(cfg, "slow_screen.report_text").format(
        screen=name, seconds=f"{seconds:.1f}", limit=f"{limit_ms / 1000:.1f}", held=held
    )
    return title, text


def counts_of(store: Any) -> dict[str, int]:
    """How many records of the kinds a main screen reads the workspace holds, as counts only."""
    view = store.read()
    return {kind: len(view.list(kind)) for kind in ("action", "person", "request", "changeset", "source")}
