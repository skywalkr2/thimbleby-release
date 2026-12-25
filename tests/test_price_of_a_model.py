"""A typed price belongs to the model it was given for (S-2281): it is kept with that model's id and counts for no
other, and it goes in the same save that changes the model or removes the account, so one Undo brings both back."""

from __future__ import annotations

from typing import Any

import pytest
import yaml

from engine.ai import pricing
from engine.config import load_config
from tests.test_account_price_form import PAID, web  # noqa: F401  (fixture)

GIVEN = {"input_per_million": 3.0, "output_per_million": 15.0}
REF = "priced/everyday"


@pytest.fixture
def account(web):  # noqa: F811
    ws, c, api = web
    added = {
        "name": "priced",
        "adapter": PAID["adapter"],
        "endpoint": PAID["id"],
        "key_ref": "env:SOME_KEY",
        "models": {"everyday": "model-a"},
        "prices": {"everyday": GIVEN},
    }
    post(c, api, "ai/accounts", added)
    return ws, c, api


def post(c: Any, api: str, path: str, body: dict[str, Any]) -> dict[str, Any]:
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    done = c.post(f"{api}/{path}", json={**body, "fingerprint": fingerprint})
    assert done.status_code == 200, done.text
    return done.json()


def undo(c: Any, api: str, saved: dict[str, Any]) -> None:
    """What the screen's Undo sends: every value the save changed, as it was."""
    changes = {x["key"]: x["before"] for x in saved["changes"] if not x["was_default"]}
    reset = [x["key"] for x in saved["changes"] if x["was_default"]]
    post(c, api, "settings", {"changes": changes, "reset": reset})


def ai(ws: Any) -> Any:
    return load_config(ws.config_dir, env={}).ai


def test_the_price_is_kept_with_the_id_of_the_model_it_was_given_for(account):
    ws, _c, _api = account
    assert ai(ws).prices[REF].model_dump(exclude_none=True) == {"model": "model-a", **GIVEN}


@pytest.mark.parametrize("remove", [False, True])
def test_the_price_goes_with_its_model_and_one_undo_brings_both_back(account, remove):
    ws, c, api = account
    before = ai(ws)
    saved = post(
        c,
        api,
        "ai/accounts/priced" + ("/remove" if remove else ""),
        {} if remove else {"models": {"everyday": "model-b"}},
    )
    assert REF not in ai(ws).prices
    cfg = load_config(ws.config_dir, env={})
    assert pricing.own_price(cfg, "priced", "everyday") is None
    if not remove:
        # With no price known the spending rules ask, as for any unknown price.
        assert pricing.account_price(cfg, "priced", NoCatalog())["kind"] == "unknown"
    undo(c, api, saved)
    assert ai(ws) == before


class NoCatalog:
    def model(self, provider, model_id, fetch):
        return None


def test_a_change_of_one_model_leaves_the_other_models_price_alone(account):
    ws, c, api = account
    post(c, api, "ai/accounts/priced", {"models": {"everyday": "model-a", "harder": "model-b"}})
    assert ai(ws).prices[REF].input_per_million == 3.0


def test_a_price_written_for_another_model_counts_nowhere(account):
    """The settings file can be edited by hand, so the model a price names is looked at wherever a price is read."""
    from engine.ai import check_cost, model_watch
    from engine.submit_disclosure import _price_known

    ws, _c, _api = account
    path = ws.config_dir / "ai.yaml"
    for model, known in (("model-a", True), ("model-z", False), (None, True)):
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        raw["prices"][REF] = {**GIVEN, **({"model": model} if model else {})}
        path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
        cfg = load_config(ws.config_dir, env={})
        assert (pricing.own_price(cfg, "priced", "everyday") is not None) is known
        assert (model_watch.quote_of(cfg, "priced", "model-a", {}) is not None) is known
        assert (check_cost.cost(cfg, "priced", NoCatalog()) is not None) is known
        assert _price_known(cfg, None, NoCatalog(), "priced", "everyday", "model-a") is known
