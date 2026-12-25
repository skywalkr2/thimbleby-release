"""Checking an AI account before it is saved (design 6.16, 7.8): the check that runs the moment a key is pasted.

It is the same check an added account gets (`engine.ai.smoke.smoke_test`): every kind of work on every tier, with the
exact settings it will use, and for a command-line agent the lock-down and sign-in checks. The account is put into a
copy of the settings with each tier pointed at it, the pasted key is handed to the adapter and kept nowhere, and
nothing is written. A new key for an account already saved is checked the same way before it replaces the old one
(`check_new_key`).

The result is one reason, worded for the kind of account (a hosted service never gets the advice for one on this
computer), and the sign-in the account runs as where the check could find it. The reason comes from the failure's own
kind (the call's status or transport), never from the words of a service or a model.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any, Literal

from engine.ai.adapters import make_adapter
from engine.ai.presets import suggest_models
from engine.ai.program_age import older_note
from engine.ai.smoke import SmokeResult, account_test, smoke_test, where_of
from engine.ai.task import (
    CERTIFICATE_ADVICE,
    CERTIFICATE_PLAIN,
    NO_ALLOWED_MODEL_ADVICE,
    NO_ALLOWED_MODEL_PLAIN,
    RETIRED_PLAIN,
    UNSUPPORTED_ADVICE,
    UNSUPPORTED_PLAIN,
    ModelInfo,
    work_in_words,
)
from engine.config import Config
from engine.config.schema import ProviderSettings, TierSettings

Reason = Literal[
    "works",
    "key_missing",
    "key_refused",
    "no_credit",
    "unreachable",
    "wait",
    "not_signed_in",
    "model_retired",
    "failed",
]

#: The name the account has inside the copy of the settings the check runs on.
CHECKED = "checked"


@dataclass(frozen=True)
class KeyCheck:
    ok: bool
    reason: Reason
    message: str  # in words that fit the kind of account; "" when it works
    identity: str | None = None  # the sign-in it runs as, when the check found it
    identity_unknown: str | None = None  # why that can't be told, in plain words, when it can't
    model: str | None = None  # for model_retired: the id of the model the service no longer offers
    next_model: str | None = None  # for model_retired: the id of the next model that fits, when the listing has one
    program_note: str | None = None  # an agent program older than the tested versions: the line saying so


#: What a failure means for an account reached with a key, by the kind the call itself gave.
_KEYED = {
    "auth": ("key_refused", "That key wasn't recognized. Check that it was copied whole and is still active."),
    "no_key": ("key_missing", "Paste your key to go on."),
    "unsupported": ("failed", f"{UNSUPPORTED_PLAIN}. {UNSUPPORTED_ADVICE}."),
    "quota": (
        "no_credit",
        "That account has no credit left. Add credit on the service's billing page, then paste the key again.",
    ),
    "rate_limited": ("wait", "The service asked to wait a moment. Try again shortly."),
    "certificate": ("failed", f"{CERTIFICATE_PLAIN}. {CERTIFICATE_ADVICE}."),
    "no_allowed_model": ("failed", f"{NO_ALLOWED_MODEL_PLAIN}. {NO_ALLOWED_MODEL_ADVICE}."),
}
#: What it means when the service can't be reached, by where the account lives.
_UNREACHABLE = {
    "hosted": "Couldn't reach the service. Check your internet connection and try again.",
    "local": "Couldn't reach it. Check the address, or start it if it runs on this computer.",
    "program": "The program didn't answer. Check this computer's network connection and try again.",
}
_TRANSPORT = frozenset({"provider_down", "offline", "timeout"})


def _failure(bad: SmokeResult, where: str) -> tuple[Reason, str]:
    """The reason and the words for a failed part of the check."""
    kind = bad.error_kind
    if where == "program" and not bad.started:
        return "failed", bad.detail  # the program couldn't be started: where the app looked, and what to do
    if kind in _TRANSPORT:
        return "unreachable", _UNREACHABLE.get(where, _UNREACHABLE["local"])
    if where == "program" and kind in ("auth", "no_work"):
        return "not_signed_in", bad.detail
    if kind in _KEYED:
        reason, words = _KEYED[kind]
        return reason, words  # type: ignore[return-value]
    return "failed", bad.detail


def check_account(
    cfg: Config,
    env: Mapping[str, str],
    provider: ProviderSettings,
    key: str | None,
    *,
    use: Mapping[str, str] | None = None,
    adapter_factory: Callable[[str, Any, str | None], Any] = make_adapter,
    store: Any = None,
    listed: Callable[[], Mapping[str, ModelInfo]] | None = None,
    entry: Mapping[str, Any] | None = None,
) -> KeyCheck:
    """Check a new account on every tier of the settings. `provider` is the account as it would be saved (its models,
    address and, for an agent, its command); `key` is the pasted key, used for the calls and kept nowhere; `use` names
    the model (by its short name) each tier would use, the account's first for a tier it leaves out."""
    if not provider.models:
        return KeyCheck(False, "failed", "Choose a model to check.")
    first = next(iter(provider.models))
    tiers = {
        name: TierSettings(
            use=f"{CHECKED}/{(use or {}).get(name) if (use or {}).get(name) in provider.models else first}"
        )
        for name in cfg.ai.tiers
    }
    ai = cfg.ai.model_copy(update={"providers": {**cfg.ai.providers, CHECKED: provider}, "tiers": tiers})
    results = smoke_test(
        replace(cfg, files={**cfg.files, "ai": ai}), env, lambda name, s, _: adapter_factory(name, s, key), store
    )
    where = where_of(provider)
    if any(r.answered for r in results):
        # The service answered with this key, so the key is good: a request to wait says nothing against it.
        results = [r for r in results if r.error_kind != "rate_limited"]
    bad = next((r for r in results if not r.ok and r.error_kind != ""), None) or next(
        (r for r in results if not r.ok), None
    )
    if bad is not None and bad.error_kind == "model_retired":
        short = bad.ref.split("/", 1)[-1]
        gone = provider.models.get(short, short)
        # The next fitting model comes only from the service's listing, never the one just refused or a retired one.
        easy, _ = suggest_models(entry, listed() if listed else {}, avoid=frozenset({gone}))
        return KeyCheck(
            False, "model_retired", RETIRED_PLAIN.format(work=work_in_words(bad.tier)), model=gone, next_model=easy
        )
    if bad is not None:
        reason, words = _failure(bad, where)
        return KeyCheck(False, reason, words)
    note = None
    if entry and entry.get("tested_versions"):
        read = getattr(adapter_factory(provider.adapter, provider, key), "program_version", None)
        note = older_note(entry, read() if callable(read) else None)
    identity = next((r.identity for r in results if r.part == "identity" and r.identity), None) or {}
    if "account" in identity:
        return KeyCheck(True, "works", "", identity=identity["account"], program_note=note)
    unknown = identity.get("unknown")
    if unknown:
        return KeyCheck(True, "works", "", identity_unknown=unknown, program_note=note)
    return KeyCheck(
        True,
        "works",
        "",
        identity_unknown=(
            "the service doesn't say whose account the key belongs to"
            if where == "hosted"
            else "it doesn't say whose account this is"
        ),
        program_note=note,
    )


#: The failures that leave a key unproven: the service refused it, has no credit for it, asked to wait or wasn't
#: reached. Any other failure came after the key was taken, so it is about a model or the answer, not the key.
_ABOUT_THE_KEY = frozenset({"auth", "no_key", "quota", "rate_limited", "certificate"}) | _TRANSPORT


def check_new_key(
    cfg: Config,
    env: Mapping[str, str],
    name: str,
    key: str | None,
    *,
    adapter_factory: Callable[[str, Any, str | None], Any] = make_adapter,
    store: Any = None,
) -> tuple[KeyCheck, list[SmokeResult]]:
    """Check a new key for a saved account before it takes the old one's place, on every model the account's work uses
    and with that work's exact settings (its first model when it does none). `cfg` is the settings as they would be;
    the key is handed to the adapter and kept nowhere. Returns whether the key itself works, with why not, and the
    results to keep for the account once the key is saved."""
    provider = cfg.ai.providers[name].model_copy(update={"auth": None})
    ai = cfg.ai.model_copy(update={"providers": {**cfg.ai.providers, name: provider}})
    trial = replace(cfg, files={**cfg.files, "ai": ai})
    by_model: dict[str | None, list[str]] = {}
    for tier, settings in cfg.ai.tiers.items():
        for account, _, model in (ref.partition("/") for ref in dict.fromkeys([settings.use, *settings.fallback])):
            if account == name and model in provider.models:
                by_model.setdefault(model, []).append(tier)
    results: list[SmokeResult] = []
    for model, tiers in (by_model or {None: []}).items():
        found = account_test(
            trial, env, name, lambda kind, s, _: adapter_factory(kind, s, key), tiers=tiers, model=model, store=store
        )
        results.extend(found)
        bad = next((r for r in found if not r.ok and r.error_kind in _ABOUT_THE_KEY), None)
        if bad is not None and not any(r.answered for r in results):
            reason, words = _failure(bad, where_of(provider))
            return KeyCheck(False, reason, words), results
    return KeyCheck(True, "works", ""), results
