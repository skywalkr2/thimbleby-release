"""What an account's cost is, and when a run on it waits for the person's go (design 6.16, "Waiting for a go").

A model's cost is one of three. *Priced*: `ai.prices`, the adapter's `models()` or the app's own list gives it a price
(`rates_of`). *Flat*: a subscription or a model on the person's own computer, where a run costs the person nothing more;
the account says so itself (`flat_rate`), or its kind declares it (the stand-in, a server on this computer). A
command-line agent can run on a subscription or on a pay-per-use key, so it is flat only once the person has said so;
until then its runs count as money.
*Unknown*: anything else. An unknown price is never counted as nothing: a run on it waits for the person's go every
time, until they give the model a price (`ai.prices`) or say the account is flat. A flat account asks only when
`ai.budgets.confirm_unpriced` is on.
"""

from __future__ import annotations

from dataclasses import dataclass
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
    if go_given(cfg):
        return False
    if state == UNKNOWN:
        return True
    return state == FLAT and cfg.ai.budgets.confirm_unpriced


def allowed_without_price(cfg: Any, state: str, unpriced_ok: bool) -> bool:
    """Whether a call on an account in this state may be made: with a go given for an unpriced run any may; without one,
    a flat account only when the person didn't ask to be asked about those, and an unknown one never."""
    if state == PRICED or unpriced_ok or go_given(cfg):
        return True
    return state == FLAT and not cfg.ai.budgets.confirm_unpriced


def covered_by_the_persons_go(cfg: Any) -> Any:
    """Mark a practice workspace's settings as ones the person's go covers, so nothing in it waits for a second go:
    neither for want of a price nor above the amount to ask about. A practice run is the person's own command (an
    evaluation, a skill test, the check after switching accounts), with its cost shown to them first. It says nothing
    of what a call costs: an account that charges still charges, its cost is counted, and the most one run may cost
    and the spending limits still hold. The practice workspace is thrown away, never the person's own settings."""
    cfg.ai.budgets.give_go()
    return cfg


def go_given(cfg: Any) -> bool:
    """Whether the person's go already covers everything these settings run (`covered_by_the_persons_go`). It is never
    a statement about cost: whether an account costs nothing is `is_flat`."""
    return bool(getattr(cfg.ai.budgets, "go_given", False))


def own_price(cfg: Any, account: str, short: str) -> Any | None:
    """The price the person gave a model of an account (`ai.prices`, under the account and the model's short name), or
    None. The one place it is read from: a price given for another model than the one the name stands for now is no
    price at all."""
    price = cfg.ai.prices.get(f"{account}/{short}")
    if price is None or price.model is None:
        return price
    provider = cfg.ai.providers.get(account)
    stands_for = provider.models.get(short, short) if provider is not None else short
    return price if price.model == stands_for else None


@dataclass(frozen=True)
class Rates:
    """What a model costs per million tokens, in US dollars; None for a part nobody gives a price for."""

    input: float | None
    output: float | None
    cached_input: float | None = None
    cache_write: float | None = None

    @property
    def known(self) -> bool:
        """Whether the model is priced: both what it reads and what it writes have a price."""
        return self.input is not None and self.output is not None

    def cost(self, read: float, written: float, *, cached: float = 0, cache_write: float = 0) -> float | None:
        """What `read` input tokens and `written` answer tokens cost in US dollars; None when the price isn't known. Of
        the input, `cached` were served from the service's cache and `cache_write` were written to it: each is charged
        at its own rate, or as ordinary input where nobody gives one."""
        if self.input is None or self.output is None:
            return None
        cached = min(max(0, cached), read)
        cache_write = min(max(0, cache_write), read - cached)
        fresh = read - cached - cache_write
        reading = self.input if self.cached_input is None else self.cached_input
        writing = self.input if self.cache_write is None else self.cache_write
        return (fresh * self.input + cached * reading + cache_write * writing + written * self.output) / 1e6


def of_info(info: Any) -> Rates:
    """The rates a model's listing entry (`ModelInfo`) carries."""
    return Rates(
        info.input_per_million,
        info.output_per_million,
        getattr(info, "cached_input_per_million", None),
        getattr(info, "cache_write_per_million", None),
    )


def rates_of(cfg: Any, account: str, short: str, model_id: str, listed: Any | None) -> Rates:
    """What a model of an account costs: the person's own price, else what the service's list gives (`listed`, its
    entry for the model, or None), else the price the app ships for that kind of service. The one place this is
    decided, so what a run is counted at and what the screens say about it are the same; a price nobody gives stays
    unknown."""
    own = own_price(cfg, account, short)
    if own is not None:
        return Rates(
            own.input_per_million, own.output_per_million, own.cached_input_per_million, own.cache_write_per_million
        )
    said = of_info(listed) if listed is not None else Rates(None, None)
    if said.known:
        return said
    from engine.ai.shipped_prices import price_for

    shipped = price_for(getattr(cfg.ai.providers.get(account), "kind", None), model_id)
    if shipped is None:
        return said
    return Rates(shipped["input"], shipped["output"], shipped["cached_input"], shipped["cache_write"])


def account_price(cfg: Any, name: str, catalogs: Any) -> dict[str, Any]:
    """The one statement of what an account costs, from the price sources only and never from a check or a sign-in.
    `included` where the account establishes it (flat: a subscription, a program or a model on this computer, or the
    person said so); else `priced` when every model of the account has a price (`rates_of`); else `unknown`. A priced
    statement gives the rates per million text units by kind of work (`uses`: the tiers the account does, those that
    share a rate merged, no model named) and whether they differ. `catalogs` is read only here: nothing is fetched."""
    provider = cfg.ai.providers.get(name)
    models = dict(provider.models) if provider is not None else {}
    found: dict[str, tuple[float, float]] = {}
    complete = bool(models)
    for short, model_id in models.items():
        rates = rates_of(cfg, name, short, model_id, catalogs.model(name, model_id, lambda: {}))
        if rates.input is None or rates.output is None:
            complete = False
            continue
        found[short] = (rates.input, rates.output)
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
