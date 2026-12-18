"""Accounts paused until a usage limit resets (design 6.16, 8.6).

A pause is kept in the workspace's private folder, so it holds across a restart. An account that is paused is not called
until its reset; work that needs it waits, and the router uses another account in the tier's chain when one is allowed.
Nothing here calls a provider or reads a provider's words: the reset time comes from the adapter's classified error.
"""

from __future__ import annotations

import contextlib
import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from engine.legacy_names import private_dir
from engine.state_file import changing, write_whole
from engine.today import zone

_LOCK = threading.Lock()

#: A pause with no reset to wait for (an account out of credit): it holds until a check of the account is answered or
#: the AI accounts change. Stored as a time far ahead so every reader of pauses keeps working.
NO_RESET = datetime(9999, 1, 1, tzinfo=UTC)


def no_reset(until: datetime) -> bool:
    """Whether a pause waits for the person rather than for a time."""
    return until >= NO_RESET


def pauses_path(store: Any) -> Path:
    """Where the workspace keeps its pauses."""
    return private_dir(store.path.parent) / "ai-pauses.json"


class Pauses:
    def __init__(self, path: Path, now: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self.path = path
        self.now = now

    def _load(self) -> dict[str, str]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return (
            {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)}
            if isinstance(data, dict)
            else {}
        )

    def _save(self, data: dict[str, str]) -> None:
        with contextlib.suppress(OSError):
            write_whole(self.path, json.dumps(data, sort_keys=True))

    def active(self) -> dict[str, datetime]:
        """The accounts paused now and when each one's limit resets. A pause whose time has passed is dropped."""
        now = self.now()
        live: dict[str, datetime] = {}
        for account, stamp in self._load().items():
            try:
                until = datetime.fromisoformat(stamp)
            except ValueError:
                continue
            if until.tzinfo is None:
                until = until.replace(tzinfo=UTC)
            if until > now:
                live[account] = until
        return live

    def until(self, account: str) -> datetime | None:
        return self.active().get(account)

    def pause(self, account: str, until: datetime) -> None:
        """Leave an account alone until `until`. A later reset replaces an earlier one; a pause never gets shorter."""
        with _LOCK:
            data = {k: v.isoformat() for k, v in self.active().items()}
            current = data.get(account)
            if current is None or datetime.fromisoformat(current) < until:
                data[account] = until.isoformat()
            self._save(data)

    def clear(self, account: str | None = None) -> None:
        """Lift one account's pause, or every pause."""
        with _LOCK:
            data = {} if account is None else {k: v.isoformat() for k, v in self.active().items() if k != account}
            self._save(data)


LOCKDOWN_FILE = "ai-lockdown.json"


def hold_unsafe(private: Path, account: str, why: str) -> None:
    """An agent account whose lock-down check failed is paused with no reset, and the reason is kept for its Today
    line. Its waiting work stays queued and nothing counts as an attempt; it runs again once a check passes
    (`release_unsafe`)."""
    with changing(private / LOCKDOWN_FILE):  # read, change and write as one step: two accounts held at once both stay
        kept = _unsafe(private)
        kept[account] = why
        with contextlib.suppress(OSError):
            write_whole(private / LOCKDOWN_FILE, json.dumps(kept, sort_keys=True))
    Pauses(private / "ai-pauses.json").pause(account, NO_RESET)


def release_unsafe(private: Path, account: str) -> bool:
    """An account whose lock-down check passed again is let go. True when it was held for that."""
    with changing(private / LOCKDOWN_FILE):
        kept = _unsafe(private)
        if account not in kept:
            return False
        del kept[account]
        with contextlib.suppress(OSError):
            write_whole(private / LOCKDOWN_FILE, json.dumps(kept, sort_keys=True))
    Pauses(private / "ai-pauses.json").clear(account)
    return True


def _unsafe(private: Path) -> dict[str, str]:
    try:
        data = json.loads((private / LOCKDOWN_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return (
        {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(data, dict) else {}
    )


def unsafe_reason(private: Path, account: str) -> str | None:
    """Why an account is held for its lock-down check, or None when it isn't."""
    return _unsafe(private).get(account)


def held_unsafe(private: Path) -> dict[str, str]:
    """Every account held for its lock-down check, with the reason."""
    return _unsafe(private)


def unsafe_text(account: str, why: str) -> str:
    """What work waits on while an account's lock-down check hasn't passed: the reason and the way out."""
    return (
        f"Waiting for {account}: it can't be used safely yet. {why} Change its command so its tools are off, or "
        "choose another account, then check it again under AI accounts; the waiting work goes on by itself"
    )


def when_text(cfg: Any, until: datetime, now: datetime) -> str:
    """A time in the person's time zone in plain words: the time alone today, otherwise the day and the time."""
    here = zone(cfg)
    local, today = until.astimezone(here), now.astimezone(here).date()
    clock = f"{local.hour % 12 or 12}:{local.minute:02d} {'am' if local.hour < 12 else 'pm'}"
    if local.date() == today:
        return clock
    return f"{local.strftime(cfg.language.messages.date_format)} at {clock}"


#: The same order the router uses. Kept here so this module does not import the router.
_LEVELS = ("open", "internal", "restricted")


def backups_not_allowed(cfg: Any, account: str, data_level: str = "internal") -> list[str]:
    """Accounts in a chain with `account`, other than `account`, that cannot see material at `data_level`."""
    if data_level not in _LEVELS:
        return []
    need = _LEVELS.index(data_level)
    found: list[str] = []
    for settings in getattr(getattr(cfg, "ai", None), "tiers", {}).values():
        refs = [settings.use, *settings.fallback] if settings.use else list(settings.fallback)
        names: list[str] = []
        for ref in refs:
            name = str(ref).partition("/")[0]
            if name and name not in names:
                names.append(name)
        if account not in names:
            continue
        for name in names:
            if name == account or name in found:
                continue
            provider = cfg.ai.providers.get(name)
            if provider is None:
                continue
            allowed = [level for level in provider.allowed_data if level in _LEVELS]
            ceiling = max((_LEVELS.index(level) for level in allowed), default=-1)
            if need > ceiling:
                found.append(name)
    return found


def used_up_key(cfg: Any, account: str) -> str:
    """The wording-sheet suffix for an account with nothing left and no reset given: a subscription's plan allowance
    (a flat-rate account, `pricing.is_flat`) or a pay-per-use account's credit. A disconnect is never either."""
    from engine.ai.pricing import is_flat

    return "plan_used_up" if is_flat(cfg, account) else "no_credit"


def waiting_text(cfg: Any, account: str, until: datetime, now: datetime, data_level: str = "internal") -> str:
    """What work waits on while an account's limit is not yet reset. A backup that cannot see this material is named."""
    if no_reset(until):
        from engine.sides import word

        text = word(cfg, f"waiting.{used_up_key(cfg, account)}").format(account=account)
    else:
        text = f"Waiting for {account}'s limit to reset at {when_text(cfg, until, now)}"
    blocked = backups_not_allowed(cfg, account, data_level)
    if not blocked:
        return text
    named = " and ".join(blocked)
    verb = "isn't" if len(blocked) == 1 else "aren't"
    return (
        f"{text} {named} {verb} allowed to see this work. In Settings, on that account, allow it to read your "
        "work mail and notes"
    )
