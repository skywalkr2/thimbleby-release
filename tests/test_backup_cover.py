"""A backup covers a kind of work only when it can see that work and do what it asks (decision 2026-11-28).

The judgment never raises what an account may see. A pause is not a missing capability.
"""

from __future__ import annotations

import yaml
from fastapi.testclient import TestClient

from api.app import create_app
from engine.ai.backup_cover import backup_limits
from engine.config.yaml_edit import set_key
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, without_first_go

TOKEN = "backup-cover-token"


def _cfg(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    return ws, ws.config(env={})


def _stand_in(cfg, **update):
    """A second account set to take over everyday and harder work, able to until `update` says otherwise."""
    first = cfg.ai.tiers["routine"].use.partition("/")[0]
    cfg.ai.providers["second"] = cfg.ai.providers[first].model_copy(
        update={
            "allowed_data": ["open", "internal", "restricted"],
            "accepted_unchecked": True,
            "image_models": ["default"],
            "transcribe_models": ["default"],
            "content_levels": None,
            **update,
        }
    )
    for tier in ("routine", "deep"):
        cfg.ai.tiers[tier].fallback = ["second/default"]
    return "second"


def test_open_material_is_not_coverage_and_hides_the_other_reasons(tmp_path):
    _, cfg = _cfg(tmp_path)
    _stand_in(cfg, allowed_data=["open"], accepted_unchecked=False, image_models=[], transcribe_models=[])
    assert backup_limits(cfg, "second") == [("routine", "data"), ("deep", "data")]


def test_an_account_that_has_not_passed_its_check_does_not_cover(tmp_path):
    _, cfg = _cfg(tmp_path)
    _stand_in(cfg, accepted_unchecked=False)
    assert {why for _, why in backup_limits(cfg, "second")} == {"unchecked"}
    _stand_in(cfg, accepted_unchecked=True)
    failed = backup_limits(cfg, "second", check_failed_for=["routine", "deep"])
    assert {why for _, why in failed} == {"unchecked"}
    _stand_in(cfg, accepted_unchecked=False)
    assert backup_limits(cfg, "second", checked_for=["routine", "deep"]) == []


def test_pictures_and_voice_are_named_only_when_the_account_can_see_the_work(tmp_path):
    _, cfg = _cfg(tmp_path)
    _stand_in(cfg, image_models=[], transcribe_models=[])
    limits = backup_limits(cfg, "second")
    routine = [why for tier, why in limits if tier == "routine"]
    assert routine == ["pictures", "voice"]
    assert not any(tier == "deep" for tier, _why in limits)
    # The model key or the id it points at is enough. Nothing is assumed from a name that is not listed.
    _stand_in(cfg, image_models=["scripted"], transcribe_models=["default"])
    assert backup_limits(cfg, "second") == []


def test_a_content_gap_is_named_beside_a_picture_and_a_voice_note(tmp_path):
    _, cfg = _cfg(tmp_path)
    _stand_in(cfg, content_levels=[], image_models=[], transcribe_models=[])
    routine = [why for tier, why in backup_limits(cfg, "second") if tier == "routine"]
    deep = [why for tier, why in backup_limits(cfg, "second") if tier == "deep"]
    assert routine == ["content", "pictures", "voice"]
    assert deep == ["content"]


def test_the_account_in_use_is_not_a_backup_for_its_own_work(tmp_path):
    _, cfg = _cfg(tmp_path)
    name = cfg.ai.tiers["routine"].use.partition("/")[0]
    cfg.ai.tiers["routine"].fallback = [cfg.ai.tiers["routine"].use]
    cfg.ai.tiers["deep"].fallback = [cfg.ai.tiers["deep"].use]
    assert backup_limits(cfg, name) == []


def test_a_sign_in_limited_to_open_material_cannot_cover_ordinary_work(tmp_path):
    _, cfg = _cfg(tmp_path)
    _stand_in(cfg, identity_level=["open"])
    assert {why for _, why in backup_limits(cfg, "second")} == {"data"}


def test_an_empty_permission_list_is_not_coverage_and_does_not_raise(tmp_path):
    _, cfg = _cfg(tmp_path)
    _stand_in(cfg, allowed_data=[])
    assert {why for _, why in backup_limits(cfg, "second")} == {"data"}


def test_a_tier_it_is_not_set_to_take_over_is_absent(tmp_path):
    _, cfg = _cfg(tmp_path)
    _stand_in(cfg, allowed_data=["open"])
    cfg.ai.tiers["deep"].fallback = []
    assert backup_limits(cfg, "second") == [("routine", "data")]


def test_an_eligible_account_has_no_limits(tmp_path):
    """A pause is not read here: an account that can see the work and do what it asks has nothing to explain."""
    _, cfg = _cfg(tmp_path)
    _stand_in(cfg)
    assert backup_limits(cfg, "second") == []


def test_the_accounts_list_explains_a_backup_that_cannot_see_the_work_before_anything_fails(tmp_path):
    """The list says why while the account in use is still the one configured, and the backup's permissions stay."""
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    without_first_go(ws.config_dir)
    path = ws.config_dir / "ai.yaml"
    text = set_key(
        path.read_text(encoding="utf-8"),
        ["providers", "second"],
        {"adapter": "stub", "models": {"default": "scripted"}, "allowed_data": ["open"]},
    )
    path.write_text(set_key(text, ["tiers", "routine", "fallback"], ["second/default"]), encoding="utf-8")
    cfg = ws.config(env={}, flags={"server.base_path": "/", "storage.backups.automatic": False})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        listed = {row["name"]: row for row in client.get("/api/ai/accounts").json()}
    assert "routine" in listed["second"]["backup_for"]
    assert listed["second"]["backup_limits"] == [{"tier": "routine", "why": "data"}]
    assert listed["stub"]["backup_limits"] == []
    on_disk = yaml.safe_load(path.read_text(encoding="utf-8"))["providers"]["second"]
    assert on_disk["allowed_data"] == ["open"]
