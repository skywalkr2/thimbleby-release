"""The installed app never offers the demo or runs work on the stand-in assistant (`engine/made_up.py`); a source
checkout keeps the stand-in, and the demo command only where its module (`engine/sandbox_command.py`) is, which the
exported code never holds."""

import importlib.util

import pytest

from engine import made_up
from engine.ai.adapters import make_adapter
from engine.ai.router import NoProvider, choices
from engine.ai.smoke import ai_state
from engine.cli import _parser
from engine.workspace import init_workspace
from tests.conftest import DEMO_B


@pytest.fixture
def hidden():
    made_up.hide_made_up()
    yield
    made_up.hide_made_up(False)


def commands(parser):
    return set(next(a for a in parser._actions if a.choices).choices)


def test_a_source_checkout_has_the_stand_in():
    assert not made_up.made_up_hidden()
    assert make_adapter("stub", None, None) is not None


def test_the_command_line_offers_the_sandbox_only_where_its_module_is(monkeypatch):
    present = importlib.util.find_spec("engine.sandbox_command") is not None
    assert ("demo" in commands(_parser())) is present  # a source checkout may carry it
    real = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util, "find_spec", lambda name, *a: None if name == "engine.sandbox_command" else real(name, *a)
    )
    assert "demo" not in commands(_parser())


def test_the_exported_code_has_no_sandbox_module_so_no_demo_command_and_typing_it_is_not_a_command(monkeypatch, capsys):
    real = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util, "find_spec", lambda name, *a: None if name == "engine.sandbox_command" else real(name, *a)
    )
    parser = _parser()
    assert "demo" not in commands(parser)
    with pytest.raises(SystemExit) as stop:
        parser.parse_args(["demo"])
    assert stop.value.code != 0
    assert "demo" not in parser.format_help()


def test_the_installed_app_has_no_demo_command_even_where_the_module_is(hidden):
    assert "demo" not in commands(_parser())


def test_the_installed_app_never_builds_the_stand_in_adapter(hidden):
    with pytest.raises(ValueError, match="add an AI account"):
        make_adapter("stub", None, None)


def test_work_named_for_the_stand_in_is_told_to_add_an_account_not_run(hidden, tmp_path):
    ws = init_workspace(tmp_path / "w", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    assert any(p.adapter == "stub" for p in cfg.ai.providers.values())
    task = next(k for k, t in cfg.ai.tasks.items() if cfg.ai.tiers[t.tier].use)
    with pytest.raises(NoProvider) as stop:
        choices(cfg, task, "open")
    assert stop.value.no_account
    assert ai_state(ws, cfg, ws.store() if hasattr(ws, "store") else None)[0] == "not_set_up"


def test_from_the_repository_the_same_work_runs_on_the_stand_in(tmp_path):
    ws = init_workspace(tmp_path / "w", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    task = next(k for k, t in cfg.ai.tasks.items() if cfg.ai.tiers[t.tier].use)
    assert choices(cfg, task, "open")
