"""The installed Mac app's removal card (Settings, Advanced): what it says, "Open the folder" and "Quit and show the
app". Only on the computer the app runs on, and only for the installed Mac app; anywhere else the card is not offered
and the actions are refused. Nothing is deleted. Also "Show the log files": the folder the app writes its logs in,
opened with the computer's own file program, on the computer the app runs on only."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, HTTPException

from api.schemas import LogFilesView, RemovalView
from engine import app_removal
from engine.config import Config
from engine.kept_files import start_program
from engine.launcher import InstanceLock, ask_to_show
from engine.legacy_names import private_dir
from engine.route_words import said
from engine.workspace import Workspace


def build_desktop_router(
    ws: Workspace,
    cfg: Config,
    current: Callable[[], app_removal.Removal] | None = None,
    logs: Callable[[], Path] | None = None,
    start: Callable[[Path], object] = start_program,
) -> APIRouter:
    r = APIRouter(prefix="/api/desktop")
    here = current or (lambda: app_removal.current(os.environ, Path.home()))

    def logs_folder() -> Path:
        if cfg.server.mode != "local":
            raise HTTPException(status_code=403, detail=said("routes.the_log_files_are_on_the_computer_the"))
        if logs is not None:
            return logs()
        from engine import app_log

        # The folder the running app writes its log to, whether started from its icon or a command line.
        return app_log.log_path(ws).parent

    def removal() -> app_removal.Removal:
        found = here()
        if cfg.server.mode != "local" or not found.available:
            raise HTTPException(status_code=403, detail=said("routes.removing_the_app_is_something_a_mac"))
        return found

    @r.get("/removal")
    def view() -> RemovalView:
        """Whether the removal card shows, and the folder the work stays in."""
        found = here()
        shown = cfg.server.mode == "local" and found.available
        return RemovalView(available=shown, folder=str(found.folder) if shown and found.folder else "")

    @r.post("/removal/open-folder", status_code=204)
    def open_folder() -> None:
        if not app_removal.open_folder(removal()):
            raise HTTPException(status_code=409, detail=said("routes.the_folder_is_not_there_yet"))

    @r.get("/logs")
    def log_files() -> LogFilesView:
        """Whether the log files button shows (only on the computer the app runs on) and the folder it opens."""
        if cfg.server.mode != "local":
            return LogFilesView(available=False, folder="")
        return LogFilesView(available=True, folder=str(logs_folder()))

    @r.post("/logs/open-folder", status_code=204)
    def open_logs() -> None:
        folder = logs_folder()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            start(folder)
        except OSError:
            raise HTTPException(status_code=409, detail=said("routes.the_folder_is_not_there_yet")) from None

    @r.post("/removal/show-app", status_code=204)
    def show_app(background: BackgroundTasks) -> None:
        """Show the app in Finder, then quit it by the menu's own path once the answer is sent."""
        found = removal()
        app_removal.show_app(found)

        def quit_app() -> None:
            port = InstanceLock(private_dir(ws.root)).control_port()
            if port is not None:
                ask_to_show(port, ws.install_token(), what="quit")

        background.add_task(quit_app)

    return r
