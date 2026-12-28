"""What the person sees while the app updates itself, and what happens at the next start (design 11.7).

`install` runs the update steps (`engine.app_update`) with the starting window showing their progress; a step that
fails turns the window into the failed-update screen (one reason, Try again, Open Thimbleby, Copy details). `settle`
runs at the start of the app: when the script outside the app put the old version back, it puts the database copy back
too and shows the same screen; while that copy can't be put back the app stays closed (Try again, Quit, Copy details);
when the version the update was for is the one running, it tells the script so.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from engine import app_update, launcher, update_offer, updating
from engine.app_update import Steps, UpdateFailed

log = logging.getLogger(__name__)

#: How many characters of the script's own log go in "Copy details".
LOG_TAIL = 1500


def reason(words: Mapping[str, str], kind: str) -> str:
    """One reason in the person's words for a way an update fails."""
    return words.get(f"desktop.update.reason.{kind}") or words["desktop.update.reason.other"]


def _log_tail(ws: Any) -> str:
    try:
        log_file = Path(ws.private_dir) / app_update.HELPER_FOLDER / "hand-over.log"
        text = log_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text[-LOG_TAIL:]


def install(
    ws: Any,
    cfg: Any,
    shell: Any,
    version: str,
    *,
    current: str | None = None,
    steps: Steps | None = None,
    install_at: app_update.Install | None = None,
    environ: Mapping[str, str] | None = None,
    work: Any = None,
) -> bool:
    """Update to `version` from the starting window. True when the hand-over has started, so the caller ends the app
    (and calls `last_copy` once it has stopped); False when the person chose to go on with the version they have (or
    quit). `work` is the running app's background work, stopped for the last steps (`app_update.run`)."""
    offer = update_offer.offer_for(ws, cfg)
    running = current or update_offer.current_version()
    here = install_at if install_at is not None else app_update.own_install()
    shell.show_update(running)
    began, current_step = time.monotonic(), [""]

    def progress(step: str, fraction: float | None, detail: str) -> None:
        """Each step's start is noted with its time, for the build machines' check and for "Copy details"."""
        if step != current_step[0]:
            current_step[0] = step
            launcher.note(f"update step {step} at {time.monotonic() - began:.1f}s")
        shell.update_step(step, fraction, detail)

    while True:
        try:
            if offer is None or offer.version != version:
                raise UpdateFailed("download", "that version isn't on offer any more")
            app_update.run(
                ws,
                offer,
                cfg.updates,
                install=here,
                from_version=running,
                progress=progress,
                steps=steps,
                environ=environ,
                work=work,
            )
            return True
        except UpdateFailed as err:
            log.warning("the update to %s didn't finish: %s", version, err)
            details = f"Update from {running} to {version}\n{err.kind}: {err.detail}"
            choice = shell.update_failed(running, reason(shell.words, err.kind), details)
            if choice != "again":
                return False
        except Exception as err:  # any other failure ends on the failed-update screen, never on "Updating"
            log.exception("the update to %s stopped on an unexpected error", version)
            details = f"Update from {running} to {version}\nother: {type(err).__name__}: {err}"
            choice = shell.update_failed(running, reason(shell.words, "other"), details)
            if choice != "again":
                return False


def last_copy(ws: Any, version: str | None = None) -> None:
    """The app has stopped for a hand-over that waits for it to end: the copy the update can go back to is made once
    more, so everything saved up to the last moment is in it. When it can't be made the one from just before stays."""
    try:
        updating.copy_database(ws, version or update_offer.current_version())
    except updating.UpdateError as err:
        log.warning("the last copy before updating couldn't be made, so the one before it stays: %s", err)


def _put_back(ws: Any, shell: Any, shown: str) -> str | None:
    """Put the copy of the work back, as often as the person says to try. Returns what to add to the details once it
    is back, or none when the person quit with it still not back: the note that it is needed stays, the workspace is
    not opened, and the next start tries again. An update that opened the workspace had made a copy first, so none to
    be found is a copy that went missing."""
    while (why := put_back_work(ws)) is not None:
        details = f"Update didn't finish, still on {shown}\n{why}\n{_log_tail(ws)}"
        gone = isinstance(why, updating.CopyUnusable)
        said = shell.words["desktop.update.unrestored.no_copy" if gone else "desktop.update.unrestored.text"]
        if shell.restore_failed(shown, said, details) != "again":
            return None
    return "\nThe copy of the work made before updating was put back."


def put_back_work(ws: Any) -> updating.UpdateError | None:
    """Put back the copy of the work a rolled-back update needs back. None once it is, and only then does the note that
    it is needed go; otherwise why it isn't."""
    try:
        if not updating.restore(ws):
            raise updating.CopyUnusable("The copy made before updating isn't there any more, so it wasn't put back.")
    except updating.UpdateError as err:
        log.warning("the copy of the work couldn't be put back: %s", err)
        return err
    app_update.clear_restore(ws)
    return None


def settle(
    ws: Any,
    cfg: Any,
    shell: Any,
    *,
    current: str | None = None,
    steps: Steps | None = None,
    install_at: app_update.Install | None = None,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """At the start of the app, before the workspace is opened: deal with what the last update left. True when the app
    goes on starting; False when the person chose to try the update again and it has been handed over, or quit.

    A rolled-back update whose copy of the work has to be put back is noted on its own (`app_update.mark_restore`)
    before anything else, and the note stays until the copy is back: while it can't be put back the screen offers Try
    again and Quit only, and the workspace is never opened. The copy is put back only when the version the update opened
    got as far as opening the workspace: otherwise the records are as the app left them."""
    running = current or update_offer.current_version()
    found = app_update.read_result(ws)
    failed = found is not None and found.get("status") == "failed"
    pending = app_update.restore_needed(ws)
    shown = str((found or {}).get("from") or (pending or {}).get("from") or running)
    if failed and found.get("restore") and pending is None and app_update.was_opened(ws):
        app_update.mark_restore(ws, shown)
        pending = app_update.restore_needed(ws)
    extra = ""
    if pending is not None:
        back = _put_back(ws, shell, shown)
        if back is None:
            if not shell.quit_event.is_set():
                shell.quit()
            return False
        extra = back
    if found is None or not failed:
        app_update.drop_stale_plan(ws, running)
        app_update.note_opened(ws, running)
        if pending is not None:
            shell.resume_starting()
        return True
    kind = str(found.get("reason") or "other")
    details = f"Update didn't finish ({kind}), still on {shown}{extra}\n{_log_tail(ws)}"
    app_update.clear(ws)
    choice = shell.update_failed(shown, reason(shell.words, kind), details)
    if choice == "again":
        offer = update_offer.offer_for(ws, cfg)
        if offer is not None and install(
            ws, cfg, shell, offer.version, current=running, steps=steps, install_at=install_at, environ=environ
        ):
            shell.quit()
            return False
    if shell.quit_event.is_set():
        return False
    shell.resume_starting()
    return True


def started(ws: Any, version: str | None = None) -> bool:
    """The app is running: when a hand-over is waiting for the new version to say so, it says so now."""
    return app_update.record_started(ws, version or update_offer.current_version())
