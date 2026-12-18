"""An account's price is one statement from the price sources only: a price with its rates, included, or unknown.
A passing check or a sign-in never makes it known (design 6.16)."""

from __future__ import annotations

from types import SimpleNamespace

from engine.ai import pricing
from engine.config.schema import AiFile, ProviderSettings, TierSettings


class NoCatalog:
    def model(self, provider, model_id, fetch):
        return None


class Catalog:
    def __init__(self, table):
        self.table = table

    def model(self, provider, model_id, fetch):
        row = self.table.get(model_id)
        return SimpleNamespace(input_per_million=row[0], output_per_million=row[1]) if row else None


def _cfg(adapter="adapter-x", models=None, prices=None, flat=None, tiers=None):
    ai = AiFile(providers={"a": ProviderSettings(adapter=adapter, models=models or {"everyday": "m1"}, flat_rate=flat)})
    if tiers is not None:
        ai.tiers = {k: TierSettings(use=v) for k, v in tiers.items()}
    cfg = SimpleNamespace(ai=ai)
    cfg.ai.prices = prices or {}
    return cfg


def test_a_model_with_a_price_gives_its_rate_by_kind_of_work_and_no_variation():
    got = pricing.account_price(_cfg(tiers={"routine": "a/everyday"}), "a", Catalog({"m1": (1.0, 5.0)}))
    assert got == {
        "kind": "priced",
        "uses": [{"tiers": ["routine"], "input_per_million": 1.0, "output_per_million": 5.0}],
        "varies": False,
    }


def test_a_flat_account_is_included_whatever_the_catalog_says():
    assert pricing.account_price(_cfg(flat=True), "a", NoCatalog())["kind"] == "included"
    assert pricing.account_price(_cfg(adapter="cli-agent", flat=True), "a", NoCatalog())["kind"] == "included"
    assert pricing.account_price(_cfg(adapter="cli-agent"), "a", NoCatalog())["kind"] == "unknown"


def test_a_model_with_no_price_is_unknown_and_never_guessed():
    got = pricing.account_price(_cfg(), "a", NoCatalog())
    assert got == {"kind": "unknown", "uses": [], "varies": False}


def test_one_unpriced_model_makes_the_account_unknown():
    cfg = _cfg(models={"everyday": "m1", "harder": "m2"})
    assert pricing.account_price(cfg, "a", Catalog({"m1": (1.0, 5.0)}))["kind"] == "unknown"


def test_kinds_of_work_on_different_priced_models_give_two_entries_and_name_no_model():
    cfg = _cfg(models={"everyday": "m1", "harder": "m2"}, tiers={"routine": "a/everyday", "deep": "a/harder"})
    got = pricing.account_price(cfg, "a", Catalog({"m1": (1.0, 5.0), "m2": (3.0, 15.0)}))
    assert got["kind"] == "priced" and got["varies"] is True
    assert got["uses"] == [
        {"tiers": ["routine"], "input_per_million": 1.0, "output_per_million": 5.0},
        {"tiers": ["deep"], "input_per_million": 3.0, "output_per_million": 15.0},
    ]
    assert "m1" not in str(got) and "everyday" not in str(got)


def test_kinds_of_work_that_share_one_model_merge_into_one_entry_and_do_not_vary():
    cfg = _cfg(tiers={"routine": "a/everyday", "deep": "a/everyday"})
    got = pricing.account_price(cfg, "a", Catalog({"m1": (1.0, 5.0)}))
    assert got["uses"] == [{"tiers": ["routine", "deep"], "input_per_million": 1.0, "output_per_million": 5.0}]
    assert got["varies"] is False
