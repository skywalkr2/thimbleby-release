"""Accounts paused until a usage limit resets (design 6.16, 8.6).

A pause is kept in the workspace's private folder, so it holds across a restart. An account that is paused is not called
until its reset; work that needs it waits, and the router uses another account in the tier's chain when one is allowed.
Nothing here calls a provider or reads a provider's words: the reset time comes from the adapter's classified error.
"""

from __future__ import annotations

import contextlib
import json
import threading
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from engine.legacy_names import private_dir
from engine.state_file import changing, write_whole
from engine.today import zone
from engine.written_dates import dated

_LOCK = threading.Lock()

#: A pause with no reset to wait for (an account out of credit): it holds until a check of the account is answered or
#: the AI accounts change. Stored as a time far ahead so every reader of pauses keeps working.
NO_RESET = datetime(9999, 1, 1, tzinfo=UTC)


#: Where the pauses for a limit read from words alone are kept, beside the pauses: how long the last one was, and when.
BACKOFF_FILE = "ai-pause-backoff.json"
#: The longest pause a limit read from words alone grows to.
LONGEST_BACKOFF_SECONDS = 86400.0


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

    def backoff(self, account: str, start: float) -> float:
        """How long to leave an account alone after a limit read only from the words of its answer, with no error
        signal from the program: `start` seconds the first time; twice the last pause when it comes again within twice
        that pause of the last one (soon after that pause ended), up to a day. Quieter than that, it starts over. Never
        a pause with no reset, since words alone may be quoted from anywhere."""
        path = self.path.with_name(BACKOFF_FILE)
        now = self.now()
        with changing(path):
            try:
                kept = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                kept = {}
            kept = kept if isinstance(kept, dict) else {}
            seconds = start
            last = kept.get(account)
            try:
                was, at = float(last["seconds"]), datetime.fromisoformat(last["at"])
                if now - at <= timedelta(seconds=2 * was):
                    seconds = 2 * was
            except (KeyError, TypeError, ValueError):
                pass
            seconds = min(max(seconds, start), LONGEST_BACKOFF_SECONDS)
            kept[account] = {"seconds": seconds, "at": now.isoformat()}
            with contextlib.suppress(OSError):
                write_whole(path, json.dumps(kept, sort_keys=True))
        return seconds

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


#: Why an agent of a kind that has to show its tools are off is held before a check has shown it.
UNPROVEN = "No check has shown yet that it can't read your files or open web pages."


def hold_unproven(private: Path, accounts: Iterable[str]) -> None:
    """Hold each of these agent accounts until a check passes, unless a failed check holds it already."""
    held = _unsafe(private)
    for account in accounts:
        if account not in held:
            hold_unsafe(private, account, UNPROVEN)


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


REFUSED_FILE = "ai-refused.json"
#: The failures that hold an account until a check of it passes or the accounts change: a refused key or sign-in, a key
#: that wasn't found, and a service that no longer lets the program run with this kind of account. Each says the same
#: for every request, so a later one is not sent to it.
HELD_ON = frozenset({"auth", "no_key", "unsupported"})
#: The hold of an account whose model can't hold one ordinary read, made by the router or a check, never by the kind
#: of failure alone: one long request says nothing about the others.
TOO_LONG = "too_long"
#: How a hold is named, by the failure that made it: a refused sign-in of a command-line agent (one that has a sign-in
#: command to give) is `signed_out`, a refused key is `auth`.
HOLD_KINDS = ("auth", "signed_out", "no_key", "unsupported", TOO_LONG)


def hold_kind(kind: str, hint: str | None) -> str:
    """The hold a failure makes: a refused call that came with a sign-in command is a sign-in that ended."""
    return "signed_out" if kind == "auth" and hint else kind


def hold_refused(private: Path, account: str, kind: str, hint: str | None = None) -> None:
    """An account that refused its key or sign-in, whose key wasn't found, or that the service no longer lets run, is
    paused with no reset and the cause kept for its Today line. The work that needs it waits without calling it; it
    runs again once a check of the account passes (`release_refused`) or the accounts change."""
    with changing(private / REFUSED_FILE):
        kept = _refused(private)
        kept[account] = {"kind": hold_kind(kind, hint), **({"hint": hint} if hint else {})}
        with contextlib.suppress(OSError):
            write_whole(private / REFUSED_FILE, json.dumps(kept, sort_keys=True))
    Pauses(private / "ai-pauses.json").pause(account, NO_RESET)


def release_refused(private: Path, account: str | None = None) -> bool:
    """Let one account held for a refusal go (or every one): its cause is dropped and its pause lifted. True when it
    was held for that."""
    with changing(private / REFUSED_FILE):
        kept = _refused(private)
        gone = list(kept) if account is None else [account] if account in kept else []
        if not gone:
            return False
        for name in gone:
            del kept[name]
        with contextlib.suppress(OSError):
            write_whole(private / REFUSED_FILE, json.dumps(kept, sort_keys=True))
    pauses = Pauses(private / "ai-pauses.json")
    for name in gone:
        pauses.clear(name)
    return True


def _refused(private: Path) -> dict[str, dict[str, str]]:
    try:
        data = json.loads((private / REFUSED_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        k: {f: str(x) for f, x in v.items() if f in ("kind", "hint") and isinstance(x, str)}
        for k, v in data.items()
        if isinstance(k, str) and isinstance(v, dict) and v.get("kind") in HOLD_KINDS
    }


def refused_hold(private: Path, account: str) -> dict[str, str] | None:
    """Why an account is held for a refusal ({kind, hint}), or None when it isn't."""
    return _refused(private).get(account)


#: The hold of an agent account whose check didn't show its tools are off, beside the refusals of `HOLD_KINDS`.
UNSAFE = "unsafe"


def hold_cause(private: Path, account: str) -> str | None:
    """Why an account is held when it isn't a usage limit, for every screen that shows the hold: its lock-down check
    hasn't passed (`UNSAFE`), or one of the refusals of `HOLD_KINDS`. None for a limit, or no hold."""
    if unsafe_reason(private, account) is not None:
        return UNSAFE
    refused = refused_hold(private, account)
    return refused["kind"] if refused else None


def held_refused(private: Path) -> dict[str, dict[str, str]]:
    """Every account held for a refusal, with its cause."""
    return _refused(private)


def refused_text(cfg: Any, account: str, held: dict[str, str]) -> str:
    """What work waits on while an account is held for a refusal: the account, what happened and the way out, from
    the wording sheet."""
    from engine.sides import word

    hint = (held.get("hint") or "").strip().rstrip(".")
    return word(cfg, f"waiting.held.{held['kind']}").format(account=account, hint=hint)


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
    return f"{local.strftime(dated(cfg.language.messages.date_format, local.date(), today))} at {clock}"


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
