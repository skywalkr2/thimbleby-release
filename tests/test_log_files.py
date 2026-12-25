"""Settings, Advanced: "Show the log files" opens the folder the app writes its logs in, on the computer the app runs on
only. The folder is the one the desktop app already decides (`engine.desktop.places`)."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.desktop_routes import build_desktop_router
from engine.desktop import places
from engine.workspace import init_workspace
from tests.platforms import AppPlaces


@pytest.fixture
def client(tmp_path):
    ws = init_workspace(tmp_path / "ws", git=False)
    opened: list[Path] = []
    logs = tmp_path / "state" / "logs"

    def build(mode="local", start=opened.append):
        cfg = ws.config(env={}, flags={"server.mode": mode})
        app = FastAPI()
        app.include_router(build_desktop_router(ws, cfg, logs=lambda: logs, start=start))
        return TestClient(app)

    build.opened, build.logs = opened, logs
    return build


def test_the_button_names_the_logs_folder_and_opens_it_even_before_anything_was_logged(client):
    api = client()
    assert api.get("/api/desktop/logs").json() == {"available": True, "folder": str(client.logs)}
    assert not client.logs.exists()
    assert api.post("/api/desktop/logs/open-folder").status_code == 204
    assert client.opened == [client.logs] and client.logs.is_dir()


def test_a_hosted_install_does_not_offer_it_and_refuses_the_open(client):
    hosted = client("hosted")
    assert hosted.get("/api/desktop/logs").json() == {"available": False, "folder": ""}
    assert hosted.post("/api/desktop/logs/open-folder").status_code == 403
    assert client.opened == []


def test_a_computer_that_cannot_open_the_folder_says_so(client):
    def refuse(path):
        raise OSError("no program")

    api = client(start=refuse)
    assert api.post("/api/desktop/logs/open-folder").status_code == 409


def test_the_button_opens_the_folder_the_running_app_writes_its_log_to(tmp_path):
    from engine import app_log

    ws = init_workspace(tmp_path / "ws", git=False)
    cfg = ws.config(env={}, flags={"server.mode": "local"})
    app = FastAPI()
    app.include_router(build_desktop_router(ws, cfg, start=lambda folder: None))
    shown = TestClient(app).get("/api/desktop/logs").json()
    # Never the start-failure folder, which holds nothing on a day the app started fine.
    assert shown == {"available": True, "folder": str(app_log.log_path(ws).parent)}


def test_the_folder_is_the_one_the_desktop_app_writes_to(tmp_path):
    here = AppPlaces(tmp_path)
    assert places(here.env, tmp_path, here.system)[1] == here.logs("thimbleby")
