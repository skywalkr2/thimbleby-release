"""What a service charges for writing the repeated part of a prompt to its cache is counted (design 6.16): in the cost
of a run, the estimate before it, the totals and the limits, from the price the app ships or the account's own. A
service that doesn't say how much was written, or a price that doesn't say what writing costs, is counted as ordinary
input. Everything runs against a stubbed transport; no service is named here."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import yaml

from engine.ai import model_watch, shipped_prices, spending
from engine.ai.adapters import ADAPTERS
from engine.ai.calibration import estimate_tokens
from engine.ai.smoke import smoke_test
from engine.ai.task import AiTask, ModelInfo
from engine.config.schema import Price, ProviderSettings
from tests.test_ai import MODELS_BODY, NOW, TASK, adapter, cfg, host, ok_body, router_with, store  # noqa: F401

CLAIMS = Path(__file__).parent / "fixtures" / "ai" / "catalog-claims.yaml"
NATIVE = yaml.safe_load(CLAIMS.read_text("utf-8"))["native_adapter"]
SERVICE = next(iter(shipped_prices._table()))
#: A model whose page gives $4 to read, $5 to write to the cache, $0.20 to read from it and $20 to answer, a million.
PRICED = next(e for e in shipped_prices._table()[SERVICE]["models"] if e["version"] == "5.6" and e["input"] == 4)
MODEL = f"{PRICED['family']}-5-6"
USAGE = {
    "input_tokens": 1_200,
    "cache_creation_input_tokens": 6_000,
    "cache_read_input_tokens": 48_000,
    "output_tokens": 900,
}
#: 1,200 x $4 + 6,000 x $5 + 48,000 x $0.20 + 900 x $20, a million each.
CHARGED = 0.0624


def answer(usage):
    """An answer as the service writes one, with what it says it used."""
    said = {"type": "message", "role": "assistant", "model": "served-model", "stop_reason": "end_turn"}
    return {**said, "content": [{"type": "text", "text": "{}"}], "usage": usage}


def on_the_service(cfg, usage=USAGE):  # noqa: F811
    """The main account on the service whose prices the app ships, answering every call with this usage."""
    cfg.ai.providers["main"] = ProviderSettings(
        adapter=NATIVE["adapter"],
        base_url=NATIVE["base_url"],
        kind=SERVICE,
        auth="env:MAIN_KEY",
        models={"small": MODEL},
        allowed_data=["open", "internal"],
        send_temperature=False,
    )
    cfg.ai.prices.clear()
    cfg.ai.tiers["routine"].fallback = []
    cfg.ai.budgets.per_run_usd = cfg.ai.budgets.per_day_usd = 0.5
    return {"main": lambda _request: httpx.Response(200, json=answer(usage=usage))}


def test_a_run_costs_what_the_services_own_page_says_with_what_it_wrote_to_the_cache(cfg, store):  # noqa: F811
    router, _ = router_with(cfg, store, on_the_service(cfg))
    _, _, run_id = router.call(TASK, request_id="REQ-1")
    run = store.read().get("run", run_id).data
    assert run["cost_usd"] == pytest.approx(CHARGED)
    assert (run["input_tokens"], run["cached_input_tokens"], run["cache_write_tokens"]) == (55_200, 48_000, 6_000)
    assert spending.totals(store, cfg, NOW)[0] == pytest.approx(CHARGED)


def test_the_limit_counts_what_was_written(cfg, store):  # noqa: F811
    """At the ordinary input price this run would leave room for another; at what it is charged there is none."""
    handlers = on_the_service(cfg)
    cfg.ai.budgets.per_day_usd = CHARGED - 0.002
    router, seen = router_with(cfg, store, handlers)
    router.call(TASK, request_id="REQ-1")
    with pytest.raises(spending.BudgetReached):
        router.call(TASK, request_id="REQ-2")
    assert len(seen) == 1


def test_a_service_that_doesnt_say_what_it_wrote_is_priced_as_ordinary_input(cfg, store):  # noqa: F811
    router, _ = router_with(cfg, store, on_the_service(cfg, {"input_tokens": 7_200, "output_tokens": 900}))
    _, _, run_id = router.call(TASK, request_id="REQ-1")
    run = store.read().get("run", run_id).data
    assert run["cost_usd"] == pytest.approx((7_200 * 4 + 900 * 20) / 1e6) and run["cache_write_tokens"] is None


@pytest.mark.parametrize(("own", "writing"), [(3.0, 3.0), (None, 1.0)])
def test_the_accounts_own_price_says_what_writing_costs_or_it_is_the_input_price(cfg, store, own, writing):  # noqa: F811
    body = ok_body()
    body["usage"] = {
        "prompt_tokens": 2_000,
        "completion_tokens": 500,
        "prompt_tokens_details": {"cached_tokens": 400, "cache_write_tokens": 600},
    }
    router, _ = router_with(cfg, store, {"main": lambda _request: httpx.Response(200, json=body)})
    cfg.ai.prices["main/small"] = Price(
        input_per_million=1.0, output_per_million=5.0, cached_input_per_million=0.1, cache_write_per_million=own
    )
    _, _, run_id = router.call(TASK, request_id="REQ-1")
    charged = (1_000 * 1.0 + 600 * writing + 400 * 0.1 + 500 * 5.0) / 1e6
    assert store.read().get("run", run_id).data["cost_usd"] == pytest.approx(charged)


def test_the_estimate_before_a_run_counts_the_repeated_part_at_the_price_of_writing_it(cfg, store):  # noqa: F811
    handlers = on_the_service(cfg)
    router, _ = router_with(cfg, store, handlers)
    task = AiTask("notes", "Do it. " * 1_000, "Reference. " * 2_000, "Input. " * 300, {}, expected_output=500)
    whole, stable = estimate_tokens(task.size), estimate_tokens(len(task.instructions) + len(task.stable))
    written = ((whole - stable) * 4 + stable * 5 + 500 * 20) / 1e6
    assert router.estimate(task) == pytest.approx(written, rel=1e-3)
    price = router.run_price(task)
    assert price.full == pytest.approx(written, rel=1e-3)
    assert price.warm == pytest.approx(((whole - stable) * 4 + stable * 0.2 + 500 * 20) / 1e6, rel=1e-3)
    # An estimate made from counts alone says how many of them repeat.
    assert router.estimate_for("notes", whole, 500, stable=stable) == pytest.approx(written, rel=1e-3)


def test_an_accounts_check_counts_what_it_wrote_too(cfg, store):  # noqa: F811
    handlers = on_the_service(cfg)
    transport = httpx.MockTransport(handlers["main"])
    cfg.ai.tiers = {"routine": cfg.ai.tiers["routine"]}
    smoke_test(cfg, {"MAIN_KEY": "k"}, lambda name, s, secret: ADAPTERS[name](s, secret, transport=transport), store)
    checks = [r.data for r in store.read().list("run") if r.data["task"] == spending.ACCOUNT_CHECK]
    assert checks and all(r["cost_usd"] == pytest.approx(CHARGED) for r in checks)


def test_a_model_list_that_gives_the_price_of_writing_is_read(cfg):  # noqa: F811
    body = {"data": [dict(MODELS_BODY["data"][0])]}
    body["data"][0]["pricing"] = {**body["data"][0]["pricing"], "input_cache_write": "0.00000125"}
    listed = adapter(cfg, "main", lambda _r: httpx.Response(200, json=body)).catalog()["vendor/listed-model"]
    assert listed.cache_write_per_million == 1.25


def test_the_shipped_prices_of_writing_are_the_services_five_minute_rate():
    """The app asks for the short cache, which this service charges a quarter more than ordinary input."""
    for entry in shipped_prices._table()[SERVICE]["models"]:
        assert entry["cache_write"] == pytest.approx(entry["input"] * 1.25)


def test_what_a_newer_model_would_cost_a_day_counts_the_writing(cfg, store):  # noqa: F811
    router, _ = router_with(cfg, store, on_the_service(cfg))
    router.call(TASK, request_id="REQ-1")
    use = model_watch.use_of(store, "main", "routine", NOW, 1, 1)
    quote = model_watch.quote_of(cfg, "main", MODEL, shipped_prices.with_prices(SERVICE, {MODEL: ModelInfo()}))
    assert model_watch.per_day(quote, use) == pytest.approx(CHARGED)
