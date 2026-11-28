"""Whether an account set as a backup can actually take that kind of work.

A different account in the fallback is not enough. It covers a kind of work when it may see the ordinary material
that kind uses and can do what that kind asks. The judgment never raises what an account may see.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

_LEVELS = ("open", "internal", "restricted")
_ORDINARY = "internal"
_WHY_ORDER = ("data", "unchecked", "content", "pictures", "voice")


def _sees_ordinary(provider: Any) -> bool:
    """Whether the account may see ordinary work: internal material, and no tighter sign-in limit."""
    need = _LEVELS.index(_ORDINARY)
    allowed = [level for level in provider.allowed_data if level in _LEVELS]
    top = max((_LEVELS.index(level) for level in allowed), default=-1)
    if provider.identity_level is not None:
        ident = [level for level in provider.identity_level if level in _LEVELS]
        top = min(top, max((_LEVELS.index(level) for level in ident), default=-1))
    return top >= need


def _needs(cfg: Any) -> dict[str, set[str]]:
    """What each tier's own kinds of work ask for, beyond text: pictures, voice, or both."""
    from engine.tasks import TASKS, settings

    found: dict[str, set[str]] = {}
    for kind in TASKS.values():
        tier = settings(cfg, kind).tier
        if "/" in tier:
            continue
        if kind.name == "read-image":
            found.setdefault(tier, set()).add("pictures")
        elif kind.name == "transcribe":
            found.setdefault(tier, set()).add("voice")
    return found


def _can(provider: Any, keys: list[str], listed: list[str]) -> bool:
    """Whether one of the fallback's models is listed as able to do this. Nothing is assumed from a model's name."""
    if not listed:
        return False
    named = set(keys)
    for key in keys:
        named.add(str(provider.models.get(key, key)))
    return bool(named & set(listed))


def backup_limits(
    cfg: Any,
    name: str,
    *,
    checked_for: Collection[str] = (),
    check_failed_for: Collection[str] = (),
) -> list[tuple[str, str]]:
    """Why this account does not cover a tier it is set to back up, as ``(tier, why)``.

    ``why`` is ``data`` (it cannot see ordinary work), ``unchecked`` (it has not passed the check and was not accepted
    without one, or the last check failed), ``content`` (it does not take every content level), ``pictures`` or
    ``voice``. A tier it is not set to back up, and a tier whose account in use is this one, are absent. An empty list
    means every tier it backs up is covered. The account's permissions are not changed.
    """
    provider = cfg.ai.providers.get(name)
    if provider is None:
        return []
    sees = _sees_ordinary(provider)
    needs = _needs(cfg)
    defined = set(cfg.ai.content_levels)
    held = provider.content_levels
    content_gap = held is not None and not defined <= set(held)
    found: list[tuple[str, str]] = []
    for tier, settings in cfg.ai.tiers.items():
        if "/" in tier:
            continue
        if (settings.use or "").partition("/")[0] == name:
            continue
        refs = [ref for ref in settings.fallback if ref.partition("/")[0] == name]
        if not refs:
            continue
        if not sees:
            found.append((tier, "data"))
            continue
        failed = tier in check_failed_for
        checked = tier in checked_for or provider.accepted_unchecked
        if failed or not checked:
            found.append((tier, "unchecked"))
            continue
        whys: list[str] = []
        if content_gap:
            whys.append("content")
        keys = [ref.partition("/")[2] for ref in refs]
        if "pictures" in needs.get(tier, set()) and not _can(provider, keys, list(provider.image_models)):
            whys.append("pictures")
        if "voice" in needs.get(tier, set()) and not _can(provider, keys, list(provider.transcribe_models)):
            whys.append("voice")
        for why in _WHY_ORDER:
            if why in whys:
                found.append((tier, why))
    return found
