"""A map of settings with shipped entries (the checks, the tiers, the limit of one kind of work) is laid over the
shipped one: an entry is off or gone only where a file says so (design 4.0). Each test starts from a workspace made by
`init_workspace`."""

from __future__ import annotations

import pytest
from pydantic import BaseModel

from engine import settings
from engine.config import FILES, load_config
from engine.config.loader import is_laid_over
from engine.config.yaml_edit import set_key
from engine.storage import Store
from engine.workspace import init_workspace


@pytest.fixture
def ws(tmp_path):
    return init_workspace(tmp_path / "ws", git=False)


def hold(ws, name: str, path: list[str], value) -> None:
    file = ws.config_dir / f"{name}.yaml"
    file.write_text(set_key(file.read_text(encoding="utf-8"), path, value), encoding="utf-8")


def test_a_file_that_names_one_check_leaves_every_other_as_shipped(ws):
    shipped = FILES["checks"]().lints
    changed = next(k for k, v in shipped.items() if v != "off")
    (ws.config_dir / "checks.yaml").write_text(f"version: 1\nlints: {{{changed}: 'off'}}\n", encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    assert cfg.checks.lints == {**shipped, changed: "off"}
    # And a check of the workspace's own, or an add-on's, stands beside them.
    hold(ws, "checks", ["lints", "own/check"], "warn")
    assert load_config(ws.config_dir, env={}).checks.lints == {**shipped, changed: "off", "own/check": "warn"}
    assert load_config(None, env={"THIMBLEBY__CHECKS__LINTS": "{}"}).checks.lints == shipped


def test_a_limit_of_your_own_leaves_the_shipped_one_in_place(ws):
    shipped = FILES["ai"]().budgets.per_task
    (name, limit), *_ = shipped.items()
    hold(ws, "ai", ["budgets", "per_task"], {"notes": {"per_day_usd": 1.0}})
    held = load_config(ws.config_dir, env={}).ai.budgets.per_task
    assert held[name] == limit and held["notes"].per_day_usd == 1.0
    # Part of the shipped limit changed: the other part stands, and goes only where the file says so.
    hold(ws, "ai", ["budgets", "per_task"], {name: {"per_day_usd": 1.0}})
    held = load_config(ws.config_dir, env={}).ai.budgets.per_task[name]
    assert (held.per_day_usd, held.per_month_usd) == (1.0, limit.per_month_usd)
    hold(ws, "ai", ["budgets", "per_task"], {name: {"per_day_usd": None, "per_month_usd": None}})
    held = load_config(ws.config_dir, env={}).ai.budgets.per_task[name]
    assert held.per_day_usd is None and held.per_month_usd is None


def test_choosing_an_account_for_one_tier_leaves_the_others_there(ws):
    account = {"adapter": "stub", "models": {"default": "scripted"}}
    store = Store(ws.db_path)
    try:
        settings.save(
            ws,
            load_config(ws.config_dir, env={}),
            store,
            changes={"ai.providers.mine": account, "ai.tiers.routine.use": "mine/default"},
            reset=[],
            read_fingerprint=settings.fingerprint(ws.config_dir),
            env={},
            allow=("ai.providers.", "ai.tiers."),
        )
    finally:
        store.close()
    ai = load_config(ws.config_dir, env={}).ai
    assert set(ai.tiers) == set(FILES["ai"]().tiers) and ai.tiers["routine"].use == "mine/default"
    assert set(FILES["ai"]().tasks) <= set(ai.tasks)


def _maps(default: BaseModel, at: str):
    for key, info in type(default).model_fields.items():
        value = getattr(default, key)
        if isinstance(value, BaseModel):
            yield from _maps(value, f"{at}.{key}")
        elif isinstance(value, dict) and value:
            yield f"{at}.{key}", info


def test_every_map_that_ships_with_entries_is_laid_over_them():
    found = {key: is_laid_over(info) for name, model in FILES.items() for key, info in _maps(model(), name)}
    assert found and [key for key, over in found.items() if not over] == []
