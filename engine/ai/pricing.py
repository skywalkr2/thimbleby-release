"""What an account's cost is, and when a run on it waits for the person's go (design 6.16, "Waiting for a go").

A model's cost is one of three. *Priced*: the adapter's `models()` or `ai.prices` gives it a price. *Flat*: a
subscription or a model on the person's own computer, where a run costs the person nothing more; the account says so
itself (`flat_rate`), or its kind declares it (the stand-in, a server on this computer). A command-line agent can run
on a subscription or on a pay-per-use key, so it is flat only once the person has said so; until then its runs count as
money.
*Unknown*: anything else. An unknown price is never counted as nothing: a run on it waits for the person's go every
time, until they give the model a price (`ai.prices`) or say the account is flat. A flat account asks only when
`ai.budgets.confirm_unpriced` is on.
"""

from __future__ import annotations

from typing import Any

PRICED = "priced"
FLAT = "flat"
UNKNOWN = "unknown"

#: The adapters whose accounts cost nothing per run by what they are: the stand-in used for trying the app and for
#: tests calls no service at all.
FLAT_ADAPTERS = ("stub",)


def is_flat(cfg: Any, provider: str) -> bool:
    """Whether the account is flat-rate: the person said so, or its adapter or its kind in the catalog declares it."""
    settings = cfg.ai.providers.get(provider)
    if settings is None:
        return False
    if settings.flat_rate is not None:  # the person's own answer wins over what the kind declares
        return settings.flat_rate
    if settings.adapter in FLAT_ADAPTERS:
        return True
    if not settings.kind:
        return False
    from engine.setup import known_endpoints

    return any(e["id"] == settings.kind and e.get("local") for e in known_endpoints())


def state_of(cfg: Any, provider: str, price: float | None) -> str:
    """`priced` when a price is known, else `flat` or `unknown` by the account."""
    if price is not None:
        return PRICED
    return FLAT if is_flat(cfg, provider) else UNKNOWN


def go_needed(cfg: Any, state: str | None) -> bool:
    """Whether a run whose cost is in this state waits for the person's go for want of a price: always when unknown, and
    when flat only if the person asked to be asked about those too. A priced run, or none no account takes, never does
    (the amount to ask above covers a priced one)."""
    if state == UNKNOWN:
        return True
    return state == FLAT and cfg.ai.budgets.confirm_unpriced


def allowed_without_price(cfg: Any, state: str, go_given: bool) -> bool:
    """Whether a call on an account in this state may be made: with a go given for an unpriced run any may; without one,
    a flat account only when the person didn't ask to be asked about those, and an unknown one never."""
    if state == PRICED or go_given:
        return True
    return state == FLAT and not cfg.ai.budgets.confirm_unpriced


def covered_by_the_persons_go(cfg: Any) -> Any:
    """Make every account of a practice workspace one a run may use without waiting for a go for want of a price. A
    practice run is the person's own command (an evaluation, the check after switching accounts), with its cost shown
    to them first, so the go has been given; the practice workspace is thrown away, never the person's own settings."""
    for settings in cfg.ai.providers.values():
        settings.flat_rate = True
    return cfg


def account_price(cfg: Any, name: str, catalogs: Any) -> dict[str, Any]:
    """The one statement of what an account costs, from the price sources only and never from a check or a sign-in.
    `included` where the account establishes it (flat: a subscription, a program or a model on this computer, or the
    person said so); else `priced` when every model of the account has a price (the person's own in `ai.prices`, else
    the service's list from the kept catalog); else `unknown`. A priced statement gives the rates per million text
    units by kind of work (`uses`: the tiers the account does, those that share a rate merged, no model named) and
    whether they differ. `catalogs` is read only here: nothing is fetched."""
    provider = cfg.ai.providers.get(name)
    models = dict(provider.models) if provider is not None else {}
    found: dict[str, tuple[float, float]] = {}
    complete = bool(models)
    for short, model_id in models.items():
        price = cfg.ai.prices.get(f"{name}/{short}")
        if price is not None:
            read, write = price.input_per_million, price.output_per_million
        else:
            info = catalogs.model(name, model_id, lambda: {})
            read, write = (info.input_per_million, info.output_per_million) if info else (None, None)
        if read is None or write is None:
            complete = False
            continue
        found[short] = (read, write)
    if is_flat(cfg, name):
        return {"kind": "included", "uses": [], "varies": False}
    if not complete:
        return {"kind": "unknown", "uses": [], "varies": False}
    by_rate: dict[tuple[float, float], list[str]] = {}
    for tier, settings in cfg.ai.tiers.items():
        if "/" in tier:
            continue  # an add-on's own tiers are listed under the add-on
        refs = [ref for ref in [settings.use, *settings.fallback] if ref and ref.partition("/")[0] == name]
        rate = found.get(refs[0].partition("/")[2]) if refs else None
        if rate is not None:
            by_rate.setdefault(rate, []).append(tier)
    if not by_rate:  # an account no kind of work uses yet: its models' rates, with no kind of work to name
        for rate in found.values():
            by_rate.setdefault(rate, [])
    uses = [{"tiers": tiers, "input_per_million": r, "output_per_million": w} for (r, w), tiers in by_rate.items()]
    return {"kind": "priced", "uses": uses, "varies": len(uses) > 1}
