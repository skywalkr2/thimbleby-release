"""Shipped files: found in the installed package when it carries them, else in the checkout; the test data is only in a
checkout and never shipped; the wheel's build hook ships every file but a workspace's runtime files."""

import importlib.util
import sys
import types
from pathlib import Path

import pytest

from engine.catalog_signature import is_public_key
from engine.shipped import CHECKOUT, is_shipped_catalog, made_up_workspace, made_up_workspace_found, product, shipped


def test_a_packaged_copy_wins_over_the_checkout(tmp_path):
    assert shipped("templates", packaged=tmp_path) == CHECKOUT / "templates"
    assert shipped("web", packaged=tmp_path) == CHECKOUT / "web" / "dist"
    (tmp_path / "templates").mkdir()
    assert shipped("templates", packaged=tmp_path) == tmp_path / "templates"
    assert made_up_workspace("made-up-a") == CHECKOUT / "tests" / "workspaces" / "made-up-a"
    with pytest.raises(KeyError):
        made_up_workspace("someone-elses")
    with pytest.raises(KeyError):
        shipped("demos")  # nothing made-up is a shipped folder


def test_the_test_data_is_found_only_where_a_checkout_holds_it(tmp_path):
    assert made_up_workspace_found() == CHECKOUT / "tests" / "workspaces" / "made-up-b"
    assert made_up_workspace_found(checkout=tmp_path, packaged=tmp_path) is None  # a public build has none
    inside = tmp_path / "made-up" / "made-up-b" / "config"
    inside.mkdir(parents=True)
    (inside / "workspace.yaml").write_text("x: 1\n", encoding="utf-8")
    assert made_up_workspace_found(checkout=tmp_path, packaged=tmp_path) == tmp_path / "made-up" / "made-up-b"


def _hook(monkeypatch):
    stand_in = types.ModuleType("interface")
    stand_in.BuildHookInterface = object
    monkeypatch.setitem(sys.modules, "hatchling.builders.hooks.plugin.interface", stand_in)
    spec = importlib.util.spec_from_file_location("hatch_build_made_up", CHECKOUT / "hatch_build.py")
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    return hook


def test_a_build_with_the_sandbox_module_carries_the_made_up_data_and_one_without_it_does_not(tmp_path, monkeypatch):
    hook = _hook(monkeypatch)
    ws = tmp_path / "tests" / "workspaces" / "made-up-a" / "config"
    ws.mkdir(parents=True)
    (ws / "workspace.yaml").write_text("x: 1\n", encoding="utf-8")
    assert hook.made_up_files(tmp_path) == {}  # no sandbox module in the tree: a public build
    (tmp_path / "engine").mkdir()
    (tmp_path / "engine" / "sandbox_command.py").write_text("", encoding="utf-8")
    assert list(hook.made_up_files(tmp_path).values()) == ["engine/_shipped/made-up/made-up-a/config/workspace.yaml"]


def test_the_build_hook_skips_runtime_files(tmp_path, monkeypatch):
    stand_in = types.ModuleType("interface")
    stand_in.BuildHookInterface = object  # the build tool isn't installed with the app; only the file walk is tested
    monkeypatch.setitem(sys.modules, "hatchling.builders.hooks.plugin.interface", stand_in)
    spec = importlib.util.spec_from_file_location("hatch_build_under_test", CHECKOUT / "hatch_build.py")
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "workspace.yaml").write_text("demo: true\n", encoding="utf-8")
    for name in (
        "thimbleby.db",
        "thimbleby.db-wal",
        ".thimbleby/lease.json",
        "cockpit.db",
        "cockpit.db-wal",
        ".cockpit/lease.json",
        "data/__pycache__/x.pyc",
    ):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("", encoding="utf-8")
    assert [rel for _, rel in hook._files(tmp_path)] == [Path("config/workspace.yaml")]


def test_product_facts_come_from_the_shipped_catalog(tmp_path):
    assert product().get("feedback_to") is None  # the repository commits no feedback address
    # The product's own catalog feed is the maintainers' setting, committed with the product, never a person's.
    assert str(product().get("pack_catalog", "")).startswith("https://")
    # The feed is signed, so a copy without the key that signed it (one run from source, too) would refuse all of it.
    assert is_public_key(str(product().get("pack_catalog_key", "")))
    # Report a problem goes to the maintainers' form at an https address the build names.
    assert str(product().get("report_to", "")).startswith("https://")
    (tmp_path / "catalog").mkdir()
    (tmp_path / "catalog" / "product.yaml").write_text("feedback_to: someone@example.com\n", encoding="utf-8")
    assert product(packaged=tmp_path)["feedback_to"] == "someone@example.com"
    (tmp_path / "catalog" / "product.yaml").write_text(": not yaml [", encoding="utf-8")
    assert product(packaged=tmp_path) == {}


def test_the_shipped_catalog_address_uses_the_current_repository_name():
    facts = product()
    current = facts["pack_catalog"]

    assert current.startswith("https" + "://raw.githubusercontent.com/")
    assert current.endswith("/Thimbleby-Catalog/main/packs.yaml")
    former = facts["pack_catalog_former"]
    assert former == [current.replace("/Thimbleby-Catalog/", "/PMCockpit-Catalog/")]
    assert is_shipped_catalog(current, facts)
    assert all(is_shipped_catalog(address, facts) for address in former)
    assert not is_shipped_catalog("other", facts)
