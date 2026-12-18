"""Settings > Backups reads where backups go, how the last one went, the newest copies and whether backups run on their
own from the settings and the folders themselves (design 5.0). Restoring a whole backup is `cockpit restore --backup`;
the screen says so, and restoring to a moment in time isn't built."""

from datetime import datetime

from engine import backup_crypto
from tests.test_first_backup import _choose, _watching, make
from tests.test_setup import client


def test_with_no_folder_the_local_copy_still_runs_on_its_own_and_the_page_says_so(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    body = c.get(f"{api}/backups").json()
    assert body["targets"] == [] and body["copies"] == []
    # The switch covers the copy kept on this computer, so it runs on its own with no folder chosen (S-0794).
    assert body["switch"] is True and body["schedule"] is True
    # No folder off the computer and no copy yet is no warning: the header warns only for a failed or old copy (S-0788),
    # and Today's nudge says no folder is chosen.
    assert body["state"]["configured"] is False and body["state"]["needs_attention"] is False
    assert body["state"]["folder"] == ""


def test_choosing_a_folder_and_backing_up_now_shows_the_last_backup_and_the_copy_made(tmp_path):
    """The person's path: they choose a folder in Settings, press Back up now, and the page shows the folder as there,
    the last backup and the dated copy with where to restore it from."""
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    started = _watching(c.app.state.worker)
    folder = tmp_path / "drive"
    folder.mkdir()
    chosen = _choose(c, api, folder)
    assert chosen.status_code == 200 and chosen.json()["made"]
    # The first copy waits for the person to say they have the key (S-1110).
    assert c.post(f"{api}/setup/backup-first").status_code == 200
    started[0].join(timeout=15)
    before = c.get(f"{api}/backups").json()
    assert c.post(f"{api}/backup").status_code == 200
    body = c.get(f"{api}/backups").json()
    assert body["schedule"] is True and body["switch"] is True
    [target] = body["targets"]
    assert target["path"].endswith("drive") and target["reachable"] is True and target["last_error"] is None
    assert target["last_success"] and body["state"]["last_success"] == target["last_success"]
    assert body["message"].startswith("Backed up") and body["state"]["needs_attention"] is False
    assert len(body["copies"]) >= len(before["copies"]) >= 1
    # The copy in the chosen folder is listed; the local copy made the same second may sort before it.
    in_folder = [c for c in body["copies"] if c["path"].startswith(str(folder))]
    assert in_folder, body["copies"]
    newest = in_folder[0]
    assert (
        newest["encrypted"] is True
        and backup_crypto.encrypted(folder / newest["name"])
        and datetime.fromisoformat(newest["made_at"])
    )


def test_a_folder_that_is_gone_is_shown_as_not_there_with_why_the_backup_failed(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    started = _watching(c.app.state.worker)
    folder = tmp_path / "drive"
    folder.mkdir()
    assert _choose(c, api, folder).status_code == 200
    c.post(f"{api}/setup/backup-first")
    started[0].join(timeout=15)
    folder.rename(tmp_path / "unplugged")
    c.post(f"{api}/backup")
    [target] = c.get(f"{api}/backups").json()["targets"]
    assert target["reachable"] is False and target["last_error"]
