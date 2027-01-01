"""One setting says how many rows a page of a long list holds (design 7.5, `ui.list_rows`). The settings it took
the place of are still read, and the screens are given the number as the app runs."""

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine.config import ConfigError, load_config
from engine.config.levels import level_of
from engine.worker import is_live
from engine.workspace import init_workspace

TOKEN = "list-rows"
OLD = ("handled_rows_shown", "since_rows_shown", "open_rows_shown")


def written(tmp_path, lines: str):
    (tmp_path / "ui.yaml").write_text(f"version: 1\n{lines}\n", encoding="utf-8")
    return load_config(tmp_path, env={})


@pytest.mark.parametrize("old", OLD)
def test_a_file_that_still_says_an_old_rows_setting_is_read_under_the_one_that_took_its_place(tmp_path, old):
    """Any number the old settings took is still a page."""
    for rows in (5, 40, 500):
        cfg = written(tmp_path, f"{old}: {rows}")
        assert cfg.ui.list_rows == rows
        assert cfg.deprecated[f"ui.{old}"] == "ui.list_rows"


def test_the_new_setting_wins_over_an_old_one_and_the_retired_one_is_set_aside(tmp_path):
    cfg = written(tmp_path, "handled_rows_shown: 40\nlist_rows: 10\nhandled_groups_shown: 30")
    assert cfg.ui.list_rows == 10
    assert cfg.retired == ["ui.handled_groups_shown"]


def test_a_page_has_from_five_to_five_hundred_rows(tmp_path):
    assert load_config(None, env={}).ui.list_rows == 25
    for rows in (4, 501):
        with pytest.raises(ConfigError):
            written(tmp_path, f"list_rows: {rows}")


def test_the_rows_of_a_page_are_a_row_of_settings_that_holds_at_once_and_reach_the_screens(tmp_path):
    assert level_of("ui.list_rows") == "advanced" and is_live("ui.list_rows")
    ws = init_workspace(tmp_path / "ws", git=False)
    cfg = ws.config(env={"THIMBLEBY__UI__LIST_ROWS": "12"})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        assert client.get("/api/runtime-config").json()["list_rows"] == 12
