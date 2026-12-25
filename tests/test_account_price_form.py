"""A model with no price anywhere is asked for its price when an account is added (P97, option B): the service's list,
then the app's shipped table, then `ai.prices`. The route says which picked models the shipped table has no price
for (a service on this computer, a program and a typed address on this computer are never asked), and adding the account
keeps the price the person gave where `ai.prices` keeps prices, by account and short model name."""

from __future__ import annotations

import pytest

from engine.ai import shipped_prices
from engine.config import load_config
from engine.setup import known_endpoints
from tests.test_setup import client, make

PAID = next(e for e in known_endpoints() if e["base_url"] and not e["local"] and not e["program"])
LOCAL = next((e for e in known_endpoints() if e["local"]), None)
TABLE = {PAID["id"]: {"models": [{"family": "fit", "version": "2", "input": 5, "output": 25}]}}


@pytest.fixture
def web(tmp_path, monkeypatch, services_out_of_reach):
    monkeypatch.setenv("SOME_KEY", "a-made-up-key")
    monkeypatch.setattr(shipped_prices, "_table", lambda: TABLE)
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    return ws, c, api


def test_a_model_the_shipped_table_prices_is_not_asked_and_one_it_does_not_is(web):
    _ws, c, api = web
    asked = c.post(
        f"{api}/ai/prices/missing", json={"endpoint": PAID["id"], "models": ["vendor-fit-2", "other-model-7"]}
    )
    assert asked.status_code == 200, asked.text
    assert asked.json() == {"unpriced": ["other-model-7"]}


def test_a_service_on_this_computer_or_a_typed_address_on_it_is_never_asked(web):
    _ws, c, api = web
    if LOCAL is not None:
        assert c.post(f"{api}/ai/prices/missing", json={"endpoint": LOCAL["id"], "models": ["any-model"]}).json() == {
            "unpriced": []
        }
    typed = c.post(
        f"{api}/ai/prices/missing",
        json={"endpoint": PAID["id"], "models": ["any-model"], "base_url": "http://localhost:11434/v1"},
    )
    assert typed.json() == {"unpriced": []}
    assert c.post(f"{api}/ai/prices/missing", json={"endpoint": "no-such-kind", "models": ["m"]}).status_code == 400


def test_the_price_the_person_gives_is_kept_with_the_account_where_prices_are_kept(web):
    ws, c, api = web
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    account = {
        "name": "priced",
        "adapter": PAID["adapter"],
        "endpoint": PAID["id"],
        "key_ref": "env:SOME_KEY",
        "models": {"everyday": "model-without-price", "harder": "another-without-price"},
        "prices": {
            "everyday": {"input_per_million": 0.25, "output_per_million": 1.25},
            "harder": {"input_per_million": 3, "output_per_million": 15},
        },
        "use_for": ["routine"],
        "fingerprint": fingerprint,
    }
    done = c.post(f"{api}/ai/accounts", json=account)
    assert done.status_code == 200, done.text
    prices = load_config(ws.config_dir, env={}).ai.prices
    assert (prices["priced/everyday"].input_per_million, prices["priced/everyday"].output_per_million) == (0.25, 1.25)
    assert (prices["priced/harder"].input_per_million, prices["priced/harder"].output_per_million) == (3, 15)


def test_a_price_for_a_model_the_account_does_not_have_is_refused_and_a_negative_one_too(web):
    ws, c, api = web
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    base = {
        "name": "priced",
        "adapter": PAID["adapter"],
        "endpoint": PAID["id"],
        "key_ref": "env:SOME_KEY",
        "models": {"everyday": "model-without-price"},
        "fingerprint": fingerprint,
    }
    stray = c.post(
        f"{api}/ai/accounts", json={**base, "prices": {"harder": {"input_per_million": 1, "output_per_million": 2}}}
    )
    assert stray.status_code == 400
    negative = c.post(
        f"{api}/ai/accounts", json={**base, "prices": {"everyday": {"input_per_million": -1, "output_per_million": 2}}}
    )
    assert negative.status_code == 422
    assert "priced" not in load_config(ws.config_dir, env={}).ai.providers
    # No price given: the account is added as before (the form is what asks).
    assert c.post(f"{api}/ai/accounts", json=base).status_code == 200
    assert load_config(ws.config_dir, env={}).ai.prices == {}


def test_the_person_can_say_the_account_is_flat_and_it_is_kept_with_the_account(web):
    ws, c, api = web
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    account = {
        "name": "flat",
        "adapter": PAID["adapter"],
        "endpoint": PAID["id"],
        "key_ref": "env:SOME_KEY",
        "models": {"everyday": "model-without-price"},
        "flat_rate": True,
        "fingerprint": fingerprint,
    }
    assert c.post(f"{api}/ai/accounts", json=account).status_code == 200
    providers = load_config(ws.config_dir, env={}).ai.providers
    assert providers["flat"].flat_rate is True and load_config(ws.config_dir, env={}).ai.prices == {}
    # Left out, it is not set: the account's kind decides, and a hosted service with no price is not flat.
    again = {**account, "name": "unsaid", "fingerprint": c.get(f"{api}/settings").json()["fingerprint"]}
    del again["flat_rate"]
    assert c.post(f"{api}/ai/accounts", json=again).status_code == 200
    from engine.ai import pricing

    cfg = load_config(ws.config_dir, env={})
    assert cfg.ai.providers["unsaid"].flat_rate is None and not pricing.is_flat(cfg, "unsaid")
    assert pricing.is_flat(cfg, "flat")


def test_a_programs_example_models_have_display_names_and_no_two_share_a_role_or_a_label():
    """Setup's model list reads each choice as its role and the model's display name, so no two choices read alike."""
    for kind in known_endpoints():
        if not kind["model_examples"]:
            continue
        roles = [kind["model_roles"].get(m) for m in kind["model_examples"] if kind["model_roles"].get(m)]
        assert len(roles) == len(set(roles)), kind["id"]
        labels = [kind["model_labels"].get(m, m) for m in kind["model_examples"]]
        assert len(labels) == len(set(labels)), kind["id"]
        assert all(kind["model_labels"].get(m) not in (None, m) for m in kind["model_roles"]), kind["id"]


def test_an_account_view_says_its_content_levels_and_whether_its_price_is_known(web):
    ws, c, api = web
    base = {
        "name": "priced",
        "adapter": PAID["adapter"],
        "endpoint": PAID["id"],
        "key_ref": "env:SOME_KEY",
        "models": {"everyday": "model-without-price"},
    }
    given = {"everyday": {"input_per_million": 0.25, "output_per_million": 1.25}}
    for extra in ({"name": "priced", "prices": given}, {"name": "unpriced"}):
        fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
        assert c.post(f"{api}/ai/accounts", json={**base, **extra, "fingerprint": fingerprint}).status_code == 200
    by_name = {a["name"]: a for a in c.get(f"{api}/ai/accounts").json()}
    assert by_name["priced"]["price"] == {
        "kind": "priced",
        "uses": [{"tiers": ["routine", "deep"], "input_per_million": 0.25, "output_per_million": 1.25}],
        "varies": False,
    }
    assert by_name["unpriced"]["price"]["kind"] == "unknown" and by_name["unpriced"]["price"]["uses"] == []
    # No levels set: every level.
    assert by_name["priced"]["content_levels"] is None
    # With levels set on the account: exactly those.
    import yaml

    path = ws.config_dir / "ai.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["content_levels"] = {**(data.get("content_levels") or {}), "lvl-a": "x", "lvl-b": "y"}
    data["providers"]["priced"]["content_levels"] = ["lvl-a"]
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    again = {a["name"]: a for a in c.get(f"{api}/ai/accounts").json()}
    assert again["priced"]["content_levels"] == ["lvl-a"] and again["unpriced"]["content_levels"] is None
