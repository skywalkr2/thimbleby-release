"""The third-party notices (S-1876): every library the app runs with, its licence and the licence text its authors
ship, the web screens' part and the data licences; a build's file wins over one made at run time, and the app serves it
to Settings."""

from __future__ import annotations

import importlib.metadata
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from engine import notices

REPO = Path(__file__).resolve().parents[1]


def test_the_notices_list_each_library_the_app_runs_with_and_its_own_licence_text():
    text = notices.make("9.9.9")
    fastapi = importlib.metadata.distribution("fastapi")
    assert f"--- fastapi {fastapi.version} (MIT) ---" in text
    assert "Permission is hereby granted" in text  # the licence's own words, not only its name
    assert f"Python {sys.version_info[0]}.{sys.version_info[1]}" in text
    assert "--- Unicode-3.0 ---" in text  # the data the app carries under its own licence
    # The app's development tools are never listed: only what the app needs to run.
    assert "--- pytest " not in text and "--- ruff " not in text


def test_the_desktop_extra_is_listed_and_a_library_with_no_licence_file_names_its_author(tmp_path):
    names = {d.metadata["Name"].lower() for d in notices.shipped_distributions()}
    assert "truststore" in names and "thimbleby" not in names
    if sys.platform != "linux":
        assert "pywebview" in names  # the window, from the desktop extra
    meta = tmp_path / "quiet-1.0.dist-info"
    meta.mkdir()
    (meta / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: quiet\nVersion: 1.0\nAuthor: A. Maker\n", encoding="utf-8"
    )
    (meta / "RECORD").write_text("quiet-1.0.dist-info/METADATA,,\n", encoding="utf-8")
    [quiet] = importlib.metadata.distributions(path=[str(tmp_path)])
    part = notices.python_part([quiet])
    assert "--- quiet 1.0 (unknown) ---" in part and "ships no licence file" in part and "A. Maker" in part


def test_the_web_part_is_read_from_the_built_screens_and_its_absence_is_said(tmp_path):
    assert "built without their notices" in notices.web_part(tmp_path)
    (tmp_path / notices.WEB_NAME).write_text("Web libraries\n--- react 19 (MIT) ---\n", encoding="utf-8")
    assert "--- react 19 (MIT) ---" in notices.web_part(tmp_path)


def test_a_builds_own_notices_file_is_the_one_shown(tmp_path):
    (tmp_path / notices.NAME).write_text("the build's notices\n", encoding="utf-8")
    assert notices.current(tmp_path) == "the build's notices\n"
    assert notices.current(tmp_path / "none").startswith("Third-party notices for Thimbleby")


def test_the_app_serves_the_notices_and_the_wheel_and_the_installed_app_carry_the_data_licences(tmp_path, demo):
    from api.app import create_app
    from engine.config import load_config
    from engine.workspace import init_workspace

    ws = init_workspace(tmp_path / "ws", template=demo, git=False)
    client = TestClient(create_app(ws, load_config(ws.config_dir, env={}), "token"))
    body = client.get("/api/notices", headers={"Authorization": "Bearer token"}).json()
    assert body["text"].startswith("Third-party notices for Thimbleby")
    sys.path.insert(0, str(REPO / "deploy" / "desktop" / "build_support"))
    from build_model import BUNDLED_FOLDERS

    assert "docs/licenses" in BUNDLED_FOLDERS
    hatch = (REPO / "hatch_build.py").read_text(encoding="utf-8")
    assert '"docs/licenses": "licenses"' in hatch
