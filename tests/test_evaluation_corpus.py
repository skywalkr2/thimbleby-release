"""The packaged evaluation corpus (S-0878): the skill check finds the same cases in an installed app as in the
checkout, from one allowlisted copy of the fictional workspace's evaluation files; the four states of a check are told
apart; and counting and pricing the cases makes no AI call. No evaluation runs here."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest
import yaml

import engine.shipped as shipped
from engine.ai import adapters, measure, switch_check
from engine.shipped import EVALUATION, evaluation, evaluation_found
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "deploy" / "desktop" / "build_support"))

from build_model import bundled_data, evaluation_manifest, missing_evaluation_paths  # noqa: E402


def _files(folder: Path) -> set[str]:
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}


def _bundle(root: Path) -> Path:
    """What the freeze puts in the app, made as the build's own list says: each allowlisted folder to its destination
    under the internal resource folder, under a root standing in for the frozen one."""
    for source, destination in bundled_data(REPO):
        if destination.startswith("engine/_shipped/"):
            shutil.copytree(source, root / destination)
    return root / "engine" / "_shipped"


def test_the_manifest_lists_only_paths_that_exist_and_the_bundled_set_is_exactly_what_it_names(tmp_path):
    manifest = evaluation_manifest()
    source = REPO / manifest["source"]
    assert source == DEMO_B
    assert manifest["paths"] and missing_evaluation_paths(REPO) == []
    packaged = _bundle(tmp_path)
    expected = {f"{path}/{rel}" for path in manifest["paths"] for rel in _files(source / path)}
    assert _files(packaged / manifest["destination"]) == expected
    assert manifest["destination"] == EVALUATION
    # Nothing else of the workspace goes in, and the folder is not a workspace a person could open or start from.
    assert not {"briefs", "history", "inbox"} & {rel.split("/")[0] for rel in expected}
    assert not (packaged / EVALUATION / "workspace.yaml").exists()
    assert not any(destination.startswith("workspaces") for _, destination in bundled_data(REPO))


def test_a_path_the_manifest_names_that_is_missing_fails_the_build(tmp_path):
    shutil.copytree(DEMO_B, tmp_path / "tests" / "workspaces" / "made-up-b")
    assert missing_evaluation_paths(tmp_path) == []
    shutil.rmtree(tmp_path / "tests" / "workspaces" / "made-up-b" / "pairs")
    assert [Path(p).name for p in missing_evaluation_paths(tmp_path)] == ["pairs"]


@pytest.mark.parametrize("level", ["open", "internal", "restricted"])
def test_the_packaged_corpus_has_the_same_eligible_case_count_as_the_checkout(tmp_path, monkeypatch, level):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    in_checkout = switch_check._visible(ws, level)
    assert in_checkout > 0 or level == "open"  # every case is work material, so an open-only account sees none
    packaged = _bundle(tmp_path / "frozen")
    monkeypatch.setattr(shipped, "PACKAGED", packaged)
    monkeypatch.setattr(shipped, "CHECKOUT", tmp_path / "nothing-here")  # no checkout in a frozen app
    assert evaluation() == packaged / EVALUATION
    assert switch_check._template() == packaged / EVALUATION
    assert switch_check._visible(ws, level) == in_checkout


def _plan(tmp_path, monkeypatch, allowed, *, corpus=True):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    path = ws.config_dir / "ai.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["providers"]["narrow"] = {"adapter": "stub", "models": {"default": "n-a"}, "allowed_data": allowed}
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    cfg = ws.config(env={})
    if not corpus:
        monkeypatch.setattr(shipped, "PACKAGED", tmp_path / "empty-app")
        monkeypatch.setattr(shipped, "CHECKOUT", tmp_path / "nothing-here")
    return cfg, ws


def test_no_resources_and_no_eligible_case_are_different_states(tmp_path, monkeypatch):
    cfg, ws = _plan(tmp_path, monkeypatch, ["open"])
    seen_by_open = measure.estimate(cfg, ws, "narrow")
    assert seen_by_open.found and seen_by_open.cases == 0 and seen_by_open.skipped > 0
    assert measure.check_state(seen_by_open) == measure.NONE_ELIGIBLE
    assert "only see open material" in measure.state_line(seen_by_open, cfg)
    cfg, ws = _plan(tmp_path / "b", monkeypatch, ["open"], corpus=False)
    assert not evaluation_found()
    missing = measure.estimate(cfg, ws, "narrow")
    assert not missing.found and missing.cases == 0
    assert measure.check_state(missing) == measure.NO_RESOURCES
    assert measure.state_line(missing, cfg) != measure.state_line(seen_by_open, cfg)


def test_eligible_cases_show_their_count_and_estimate_with_no_ai_call(tmp_path, monkeypatch):
    cfg, ws = _plan(tmp_path, monkeypatch, ["open", "internal", "restricted"])

    def refuse(*args, **kwargs):
        raise AssertionError("an AI call was made while counting and pricing the cases")

    monkeypatch.setattr(adapters, "make_adapter", refuse)
    import engine.evaluate as ev
    import engine.pairs as pairs

    monkeypatch.setattr(ev, "make_adapter", refuse, raising=False)
    monkeypatch.setattr(pairs, "make_adapter", refuse, raising=False)
    monkeypatch.setattr(ev, "_run_case", refuse)
    monkeypatch.setattr(ev, "evaluate", refuse)
    plan = measure.estimate(cfg, ws, "narrow")
    assert plan.found and plan.cases > 0
    assert measure.check_state(plan) == measure.ELIGIBLE
    line = measure.state_line(plan, cfg)
    assert str(plan.cases) in line and "Nothing runs until you say so" in line
    assert measure.check_state(plan, measured=True) == measure.MEASURED


def test_an_estimate_with_no_price_says_why_and_never_shows_a_placeholder(tmp_path, monkeypatch):
    """The packaged build said "about unknown" for an account with no price. A subscription's check draws on its plan's
    allowance; any other unpriced model says its price isn't known. No line carries a cost word it can't fill."""
    from dataclasses import replace

    from engine.ai import pricing

    cfg, ws = _plan(tmp_path, monkeypatch, ["open", "internal", "restricted"])
    plan = replace(measure.estimate(cfg, ws, "narrow"), usd=None)
    monkeypatch.setattr(pricing, "is_flat", lambda cfg, account: True)
    plan_line = measure.state_line(plan, cfg)
    monkeypatch.setattr(pricing, "is_flat", lambda cfg, account: False)
    unpriced = measure.state_line(plan, cfg)
    assert "plan's allowance" in plan_line and "price isn't known" in unpriced
    for line in (plan_line, unpriced):
        assert "unknown" not in line and "{" not in line and str(plan.cases) in line


def test_a_case_runs_where_a_plugin_its_starting_records_name_is_not_installed(tmp_path):
    """The packaged build carries no example plugin, and every case of a skill check failed before it ran: its starting
    records hold one record of that plugin. A case's throwaway workspace leaves those records out; a person's own import
    still refuses them."""
    from engine.evaluate import evaluate
    from engine.storage import Store
    from engine.storage.store import StoreError

    template = tmp_path / "corpus"
    shutil.copytree(DEMO_B, template, ignore=shutil.ignore_patterns("history", "briefs", "inbox"))
    settings = template / "config" / "workspace.yaml"
    raw = yaml.safe_load(settings.read_text(encoding="utf-8"))
    unloaded = raw["plugins"]["enabled"][0]
    raw["plugins"]["enabled"] = raw["plugins"]["enabled"][1:]  # as an app that doesn't carry that plugin loads it
    settings.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    assert (template / "data" / unloaded).is_dir()
    with pytest.raises(StoreError, match="enable the record plugins"):
        init_workspace(tmp_path / "person", template=template, git=False)
    ws = init_workspace(tmp_path / "case", template=template, git=False, leave_out_unloaded=True)
    store = Store(ws.db_path)
    try:
        kinds = store.read().kinds()
    finally:
        store.close()
    assert "person" in kinds and not any(k.startswith(f"{unloaded}/") for k in kinds)
    case = sorted(p.stem for p in (template / "evals").glob("*.yaml"))[0]
    report = evaluate(template, stub=True, only=[case], packs_of=template)
    assert report.results and all(r.error is None and not r.not_run for r in report.results)
