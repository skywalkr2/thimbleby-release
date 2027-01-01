"""Settling a divergence between two computers from the screen: the situation described in counts and times, the line
Today shows, the choice noted and carried out at the next start through the same `keep` the command uses (so its lease
check holds), and a held start that writes nothing to the folder."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from tests.test_handover import change, projects, two, write  # noqa: F401  (two is a fixture)

TOKEN = "test-token-value"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def diverge(two):  # noqa: F811
    """Computer A and B each change while they can't sync; B wrote the folder last and closed."""
    from engine.handover import open_workspace, release

    a, cfg_a, b, cfg_b, folder = two
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    release(a, cfg_a)
    open_workspace(b, cfg_b)
    release(b, cfg_b)
    change(a, cfg_a, "Made on A")
    change(a, cfg_a, "Also on A")
    change(b, cfg_b, "Made on B")
    write(b, cfg_b)
    release(b, cfg_b)
    return a, cfg_a, b, cfg_b, folder


def test_the_situation_counts_what_each_side_has_that_the_other_lacks(two):  # noqa: F811
    import socket

    from engine.handover import situation

    a, cfg_a, _, _, _ = diverge(two)
    found = situation(a, cfg_a)
    assert found.kind == "diverged"
    assert found.here.computer == socket.gethostname() and found.here.changes > found.folder.changes > 0
    assert found.here.latest and found.folder.latest
    assert projects(a, cfg_a).count("Made on A") == 1  # describing changes nothing


def test_nothing_is_described_when_the_copies_agree(two):  # noqa: F811
    from engine.handover import open_workspace, situation

    a, cfg_a, _, _, _ = two
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    assert situation(a, cfg_a) is None


def test_a_fresh_lease_elsewhere_is_its_own_situation_with_the_wait(two):  # noqa: F811
    from engine.handover import open_workspace, situation, take

    a, cfg_a, b, cfg_b, _ = two
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    take(b, cfg_b, ledger=0)
    found = situation(a, cfg_a)
    assert found.kind == "elsewhere" and found.computer and 1 <= found.minutes_left <= 10
    later = datetime.now(UTC) + timedelta(minutes=11)
    assert situation(a, cfg_a, later) is None or situation(a, cfg_a, later).kind != "elsewhere"


def test_a_choice_is_noted_only_when_the_copies_diverged_and_the_other_computer_is_closed(two):  # noqa: F811
    from engine.handover import Refused, choose, chosen, clear_choice, take

    a, cfg_a, b, cfg_b, _ = diverge(two)
    with pytest.raises(ValueError):
        choose(a, cfg_a, "both")
    choose(a, cfg_a, "here")
    assert chosen(a) == "here"
    clear_choice(a)
    assert chosen(a) is None
    take(b, cfg_b, ledger=0)  # the other computer opened it
    with pytest.raises(Refused, match="open on the other computer"):
        choose(a, cfg_a, "folder")
    assert chosen(a) is None


def test_nothing_is_noted_when_there_is_nothing_to_choose_between(two):  # noqa: F811
    from engine.handover import Refused, choose, chosen, open_workspace

    a, cfg_a, _, _, _ = two
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    with pytest.raises(Refused, match="nothing to choose"):
        choose(a, cfg_a, "here")
    assert chosen(a) is None


def test_starting_on_diverged_copies_holds_the_sync_and_changes_nothing(two):  # noqa: F811
    from engine.handover import open_or_hold, read_lease

    a, cfg_a, b, cfg_b, folder = diverge(two)
    before = read_lease(folder)
    opened = open_or_hold(a, cfg_a)
    assert opened.action == "held" and opened.message
    assert read_lease(folder) == before  # the lease was not taken
    assert "Made on B" not in projects(a, cfg_a) and "Made on A" in projects(a, cfg_a)


def test_a_held_worker_writes_nothing_and_leaves_the_lease_alone(two):  # noqa: F811
    from engine.handover import read_lease
    from engine.storage import Store
    from engine.worker import Events, Worker

    a, cfg_a, _, _, folder = diverge(two)
    before = (folder / ".cockpit" / "export" / "ledger.jsonl").read_bytes(), read_lease(folder)
    store = Store(a.db_path, cfg=cfg_a)
    try:
        worker = Worker(a, store, cfg_a, Events())
        worker.hold_sync()
        assert worker.handover_state() == ("diverged", read_lease(folder).computer)
        assert not worker.sync_if_changed()
        worker.release_folder()
        assert (folder / ".cockpit" / "export" / "ledger.jsonl").read_bytes() == before[0]
        assert read_lease(folder) == before[1]
    finally:
        store.close()


@pytest.mark.parametrize("which", ["here", "folder"])
def test_a_choice_is_carried_out_at_the_next_start_and_the_other_side_is_saved(two, which):  # noqa: F811
    from engine.handover import choose, chosen, open_or_hold

    a, cfg_a, _, _, _ = diverge(two)
    choose(a, cfg_a, which)
    opened = open_or_hold(a, cfg_a)
    assert opened.action != "held" and opened.kept[0] == which and opened.kept[1]
    assert chosen(a) is None  # carried out once
    kept = projects(a, cfg_a)
    if which == "here":
        assert "Made on A" in kept and "Made on B" not in kept
    else:
        assert "Made on B" in kept and "Made on A" not in kept
    assert open_or_hold(a, cfg_a).action != "held"


def test_a_choice_still_meets_the_leases_check_when_it_is_carried_out(two):  # noqa: F811
    from engine.handover import Refused, choose, chosen, open_or_hold, take

    a, cfg_a, b, cfg_b, _ = diverge(two)
    choose(a, cfg_a, "folder")
    take(b, cfg_b, ledger=0)  # the other computer opened the workspace after the choice was noted
    with pytest.raises(Refused):
        open_or_hold(a, cfg_a)
    assert chosen(a) is None  # never retried unasked
    assert "Made on A" in projects(a, cfg_a) and "Made on B" not in projects(a, cfg_a)  # nothing was replaced


# ---- the screen's routes ----------------------------------------------------------------------------------


def app_for(ws, cfg, tmp_path, held=True):
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", sync_held=held)
    return TestClient(app, headers=HEADERS), app


def test_today_has_a_line_and_the_page_shows_both_sides(two, tmp_path):  # noqa: F811
    a, cfg_a, _, _, _ = diverge(two)
    with app_for(a, cfg_a, tmp_path)[0] as client:
        [line] = [x for x in client.get("/api/today/queue").json() if x["kind"] == "handover"]
        assert line["state"] == "diverged" and line["group"] == "decide" and line["text"]
        page = client.get("/api/sync/handover").json()
        assert page["state"] == "diverged" and page["chosen"] is None
        assert page["here"]["changes"] > page["folder"]["changes"] > 0
        assert page["here"]["latest"] and page["folder"]["computer"] == line["text"]
        assert client.get("/api/sync").json()["handover"] == "diverged"


def test_choosing_notes_the_choice_and_the_line_waits_for_the_restart(two, tmp_path):  # noqa: F811
    from engine.handover import chosen

    a, cfg_a, _, _, _ = diverge(two)
    with app_for(a, cfg_a, tmp_path)[0] as client:
        done = client.post("/api/sync/handover", json={"which": "folder"})
        assert done.status_code == 200 and done.json()["state"] == "chosen" and done.json()["chosen"] == "folder"
        assert chosen(a) == "folder"
        assert "Made on A" in projects(a, cfg_a)  # nothing changes until the restart
        [line] = [x for x in client.get("/api/today/queue").json() if x["kind"] == "handover"]
        assert line["state"] == "chosen"
        changed_mind = client.delete("/api/sync/handover").json()
        assert changed_mind["state"] == "diverged" and changed_mind["chosen"] is None and chosen(a) is None


def test_the_screen_refuses_a_choice_while_the_other_computer_has_the_workspace_open(two, tmp_path):  # noqa: F811
    from engine.handover import chosen, take

    a, cfg_a, b, cfg_b, _ = diverge(two)
    take(b, cfg_b, ledger=0)
    with app_for(a, cfg_a, tmp_path)[0] as client:
        refused = client.post("/api/sync/handover", json={"which": "here"})
        assert refused.status_code == 409 and "Close it there first" in refused.json()["detail"]
        assert chosen(a) is None


def test_the_screen_offers_no_choice_to_an_app_that_is_not_waiting_for_one(two, tmp_path):  # noqa: F811
    a, cfg_a, _, _, _ = two
    with app_for(a, cfg_a, tmp_path, held=False)[0] as client:
        assert client.post("/api/sync/handover", json={"which": "here"}).status_code == 409
        assert client.get("/api/sync/handover").json()["state"] == "clear"
        assert not [x for x in client.get("/api/today/queue").json() if x["kind"] == "handover"]


def test_a_copy_that_lost_the_workspace_to_the_other_computer_says_so(two, tmp_path):  # noqa: F811
    from engine.handover import open_workspace, take

    a, cfg_a, b, cfg_b, _ = two
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    client, app = app_for(a, cfg_a, tmp_path, held=False)
    with client:
        take(b, cfg_b, ledger=0)
        app.state.worker.sync_if_changed()
        [line] = [x for x in client.get("/api/today/queue").json() if x["kind"] == "handover"]
        assert line["state"] == "elsewhere" and line["text"]
        page = client.get("/api/sync/handover").json()
        assert page["state"] == "elsewhere" and page["computer"] and page["minutes_left"] >= 1


def test_a_copy_that_another_copy_took_over_after_sleep_says_so_and_saves_nothing_more(two, tmp_path, monkeypatch):  # noqa: F811
    from datetime import timedelta

    from engine.storage import Store
    from engine.storage import lease as lease_module
    from engine.storage.lease import Lease

    a, cfg_a, *_ = two
    client, app = app_for(a, cfg_a, tmp_path, held=False)
    with client:
        mine = Lease(app.state.store, ttl_seconds=60)
        mine.acquire()
        mine.guard_writes()
        real = lease_module._now
        monkeypatch.setattr(lease_module, "_now", lambda: real() + timedelta(minutes=10))  # the computer slept
        other = Store(a.db_path)
        Lease(other, holder="another-copy", ttl_seconds=60).acquire()
        refused = client.post(
            "/api/todos", json={"text": "Written after waking", "owners": [cfg_a.workspace.user.person]}
        )
        assert refused.status_code == 409 and "took over" in refused.json()["detail"]
        [line] = [x for x in client.get("/api/today/queue").json() if x["kind"] == "handover"]
        assert line["state"] == "taken" and line["group"] == "decide"
        assert client.get("/api/sync/handover").json()["state"] == "taken"
        assert client.get("/api/sync").json()["handover"] == "taken"
        other.close()
        mine.release()


# ---- checking the folder now --------------------------------------------------------------------------------


def test_a_pass_notes_when_it_finished_and_a_failing_pass_leaves_that_unchanged(two, tmp_path):  # noqa: F811
    import shutil

    from engine.handover import open_workspace

    a, cfg_a, _, _, folder = two
    open_workspace(a, cfg_a)
    client, app = app_for(a, cfg_a, tmp_path, held=False)
    with client:
        worker = app.state.worker
        worker.sync_checked_at = None
        worker.sync_if_changed()
        first = worker.sync_checked_at
        assert first is not None and worker.sync_problem is None
        shutil.rmtree(folder)
        assert not worker.sync_if_changed()
        assert worker.sync_problem and worker.sync_checked_at == first


def test_checking_now_with_no_folder_changes_nothing_and_returns_the_view(two, tmp_path):  # noqa: F811
    a, _, _, _, _ = two
    from engine.config import load_config

    bare = load_config(a.config_dir, env={})
    bare.storage.sync.folder = ""
    client, app = app_for(a, bare, tmp_path, held=False)
    with client:
        seen = client.post("/api/sync/check")
        assert seen.status_code == 200
        assert seen.json()["folder_set"] is False and seen.json()["last_checked"] is None
        assert app.state.worker.sync_checked_at is None and app.state.worker.sync_problem is None


def test_checking_now_never_writes_while_held(two, tmp_path):  # noqa: F811
    a, cfg_a, _, _, folder = diverge(two)
    with app_for(a, cfg_a, tmp_path)[0] as client:  # held
        before = sorted(p.name for p in folder.rglob("*"))
        done = client.post("/api/sync/check")
        assert done.status_code == 200 and done.json()["state"] == "diverged" and done.json()["last_checked"] is None
        assert sorted(p.name for p in folder.rglob("*")) == before


def test_checking_now_never_writes_after_the_workspace_was_lost(two, tmp_path):  # noqa: F811
    from engine.handover import open_workspace, take

    a2, cfg_a2, b2, cfg_b2, folder = two
    open_workspace(a2, cfg_a2)
    client, app = app_for(a2, cfg_a2, tmp_path, held=False)
    with client:
        take(b2, cfg_b2, ledger=0)
        app.state.worker.sync_if_changed()  # now lost
        before = sorted(p.name for p in folder.rglob("*"))
        done = client.post("/api/sync/check")
        assert done.json()["state"] == "elsewhere" and sorted(p.name for p in folder.rglob("*")) == before


def test_a_successful_check_updates_when_it_was_last_checked_and_a_failing_one_says_why(two, tmp_path):  # noqa: F811
    import shutil

    from engine.handover import open_workspace

    a, cfg_a, _, _, folder = two
    open_workspace(a, cfg_a)
    client, app = app_for(a, cfg_a, tmp_path, held=False)
    with client:
        assert client.get("/api/sync/handover").json()["last_checked"] is None
        done = client.post("/api/sync/check").json()
        assert done["state"] == "clear" and done["folder_set"] is True and done["last_checked"]
        shutil.rmtree(folder)
        client.post("/api/sync/check")
        assert app.state.worker.sync_problem
        assert client.get("/api/sync/handover").json()["last_checked"] == done["last_checked"]


def test_the_route_and_the_background_pass_never_run_at_once(two, tmp_path):  # noqa: F811
    import threading

    from engine.handover import open_workspace

    a, cfg_a, _, _, _ = two
    open_workspace(a, cfg_a)
    client, app = app_for(a, cfg_a, tmp_path, held=False)
    with client:
        worker = app.state.worker
        seen: list[str] = []
        worker._sync_lock.acquire()  # a pass is running
        try:
            t = threading.Thread(target=lambda: seen.append(str(client.post("/api/sync/check").status_code)))
            t.start()
            t.join(0.3)
            assert t.is_alive() and not seen  # the route waits for the pass in progress
        finally:
            worker._sync_lock.release()
        t.join(10)
        assert seen == ["200"]


def test_each_side_lists_its_newest_changes_in_words_and_the_newer_copy_is_marked(two):  # noqa: F811
    from engine.handover import situation

    a, cfg_a, _, _, _ = diverge(two)
    found = situation(a, cfg_a)
    assert found.here.recent and len(found.here.recent) <= 5 and found.folder.recent
    assert "Made on A" in " ".join(found.here.recent) and "Made on B" in " ".join(found.folder.recent)
    assert not any("PRJ-" in line for line in found.here.recent + found.folder.recent)


# ---- a folder whose history can't be read (S-1664) -------------------------------------------------------------


def _files(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def _damage_history(folder, *, manifest_matches):
    """Change one byte in the middle of the folder's sealed history, as a writer's fault or a bad copy would; with
    `manifest_matches` the manifest's hash is made to match, so the check that fails is the unsealing."""
    import hashlib
    import json

    path, manifest_path = folder / ".cockpit" / "export" / "ledger.jsonl", folder / ".cockpit" / "manifest.json"
    good = {path: path.read_bytes(), manifest_path: manifest_path.read_bytes()}
    raw = bytearray(good[path])
    raw[len(raw) // 2] ^= 0x01
    path.write_bytes(bytes(raw))
    if manifest_matches:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest[".cockpit/export/ledger.jsonl"] = hashlib.sha256(bytes(raw)).hexdigest()
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return good


def ahead_of_a_damaged_folder(two, manifest_matches):  # noqa: F811
    """This computer is ahead of the folder, and one byte of the folder's sealed history is changed."""
    from engine.handover import open_workspace, release

    a, cfg_a, _, _, folder = two
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    release(a, cfg_a)
    change(a, cfg_a, "Made here after the write")
    good = _damage_history(folder, manifest_matches=manifest_matches)
    return a, cfg_a, folder, good


@pytest.mark.parametrize("manifest_matches", [False, True], ids=["hash", "seal"])
def test_a_start_on_a_damaged_folder_history_opens_held_takes_no_lease_and_writes_nothing(two, manifest_matches):  # noqa: F811
    from engine.handover import open_or_hold, read_lease
    from engine.storage import Store
    from engine.worker import Events, Worker

    a, cfg_a, folder, _ = ahead_of_a_damaged_folder(two, manifest_matches)
    before, lease = _files(folder), read_lease(folder)
    opened = open_or_hold(a, cfg_a)
    assert opened.action == "held" and opened.held == "unreadable" and opened.problem
    assert opened.problem in opened.message and "Settings" in opened.message
    assert "Made here after the write" in projects(a, cfg_a)  # this computer's own copy, untouched
    store = Store(a.db_path, cfg=cfg_a)
    try:
        worker = Worker(a, store, cfg_a, Events())
        worker.hold_sync(unreadable=opened.problem)
        assert worker.handover_state() == ("unreadable", opened.problem)
        assert not worker.sync_if_changed()  # no write, no outside-edit pass, no heartbeat
        worker.release_folder()
    finally:
        store.close()
    assert _files(folder) == before and read_lease(folder) == lease


def test_the_next_start_reads_the_folder_again_and_carries_on_once_it_reads_cleanly(two):  # noqa: F811
    from engine.handover import install_id, open_or_hold, read_lease

    a, cfg_a, folder, good = ahead_of_a_damaged_folder(two, manifest_matches=True)
    assert open_or_hold(a, cfg_a).action == "held"
    # The person puts the folder right (a good copy back from the other computer or the sync service's history).
    for path, data in good.items():
        path.write_bytes(data)
    opened = open_or_hold(a, cfg_a)
    assert opened.action == "newer_here" and not opened.held
    assert read_lease(folder).holder == install_id(a)


def test_a_damaged_history_drops_a_choice_noted_against_the_earlier_folder(two):  # noqa: F811
    from engine.handover import choose, chosen, open_or_hold

    a, cfg_a, _, _, folder = diverge(two)
    choose(a, cfg_a, "folder")
    _damage_history(folder, manifest_matches=True)
    opened = open_or_hold(a, cfg_a)
    assert opened.held == "unreadable" and chosen(a) is None
    assert "Made on A" in projects(a, cfg_a) and "Made on B" not in projects(a, cfg_a)  # nothing was replaced


def test_today_and_the_page_show_the_refusals_words_and_a_choice_is_refused(two, tmp_path):  # noqa: F811
    from engine.handover import open_or_hold

    a, cfg_a, folder, _ = ahead_of_a_damaged_folder(two, manifest_matches=True)
    opened = open_or_hold(a, cfg_a)
    app = create_app(a, cfg_a, TOKEN, ui_dist=tmp_path / "no-ui", sync_held=True, folder_unreadable=opened.problem)
    with TestClient(app, headers=HEADERS) as client:
        [line] = [x for x in client.get("/api/today/queue").json() if x["kind"] == "handover"]
        assert line["state"] == "unreadable" and line["group"] == "decide" and line["text"] == opened.problem
        page = client.get("/api/sync/handover").json()
        assert page["state"] == "unreadable" and page["problem"] == opened.problem and page["folder_set"]
        assert client.get("/api/sync").json()["handover"] == "unreadable"
        assert client.post("/api/sync/handover", json={"which": "folder"}).status_code == 409  # it can't be read
        assert client.post("/api/sync/check").json()["state"] == "unreadable"  # Check now writes nothing either


def test_the_installed_apps_start_builds_the_held_app_on_a_damaged_history(two, tmp_path):  # noqa: F811
    from engine.cli import make_app
    from engine.handover import open_or_hold, read_lease

    a, cfg_a, folder, _ = ahead_of_a_damaged_folder(two, manifest_matches=True)
    before, lease = _files(folder), read_lease(folder)
    opened = open_or_hold(a, cfg_a)
    app, shut_down = make_app(a, cfg_a, TOKEN, opened, on_restart=lambda: None, on_erased=lambda: None)
    try:
        worker = app.state.worker
        assert worker.sync_held and worker.handover_state() == ("unreadable", opened.problem)
    finally:
        shut_down()
    assert _files(folder) == before and read_lease(folder) == lease


@pytest.mark.parametrize("lost", ["damaged history", "no list"])
def test_a_folder_that_is_lost_for_good_is_replaced_from_the_screen_and_set_aside_first(two, tmp_path, lost):  # noqa: F811
    """S-2979: the message offers to keep this computer's copy; the restart sets aside what is there and replaces it."""
    from pathlib import Path

    from engine.handover import install_id, open_or_hold, read_lease

    a, cfg_a, folder, _ = ahead_of_a_damaged_folder(two, manifest_matches=True)
    if lost == "no list":
        (folder / ".cockpit" / "manifest.json").unlink()
    there = (folder / ".cockpit" / "export" / "ledger.jsonl").read_bytes()
    opened = open_or_hold(a, cfg_a)
    assert opened.held == "unreadable"
    app = create_app(a, cfg_a, TOKEN, ui_dist=tmp_path / "no-ui", sync_held=True, folder_unreadable=opened.problem)
    with TestClient(app, headers=HEADERS) as client:
        before = _files(folder)
        kept = client.post("/api/sync/handover", json={"which": "here"}).json()
        assert (kept["state"], kept["chosen"]) == ("unreadable", "here") and _files(folder) == before
        assert client.delete("/api/sync/handover").json()["chosen"] is None
        client.post("/api/sync/handover", json={"which": "here"})
    opened = open_or_hold(a, cfg_a)
    assert not opened.held and opened.kept[0] == "here"
    assert (Path(opened.kept[1]) / "export" / "ledger.jsonl").read_bytes() == there  # what was there is set aside
    assert read_lease(folder).holder == install_id(a) and "Made here after the write" in projects(a, cfg_a)
    assert not open_or_hold(a, cfg_a).held  # and it reads cleanly from then on


def test_the_choice_to_replace_a_lost_copy_is_dropped_once_the_folder_reads_again(two):  # noqa: F811
    from engine.handover import choose_unread, chosen_unread, open_or_hold

    a, cfg_a, _folder, good = ahead_of_a_damaged_folder(two, manifest_matches=True)
    assert open_or_hold(a, cfg_a).held == "unreadable"
    choose_unread(a, cfg_a, "here")
    for path, data in good.items():
        path.write_bytes(data)
    opened = open_or_hold(a, cfg_a)
    assert not opened.held and opened.kept is None
    _damage_history(_folder, manifest_matches=True)
    assert not chosen_unread(a) and open_or_hold(a, cfg_a).held == "unreadable"  # never carried out later, unasked


def test_what_cant_be_set_aside_is_never_replaced(two, monkeypatch):  # noqa: F811
    import shutil

    from engine.handover import choose_unread, open_or_hold

    a, cfg_a, folder, _ = ahead_of_a_damaged_folder(two, manifest_matches=True)
    open_or_hold(a, cfg_a)
    choose_unread(a, cfg_a, "here")
    before = _files(folder)

    def refuses(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(shutil, "copytree", refuses)
    opened = open_or_hold(a, cfg_a)
    assert opened.held == "unreadable" and "Permission denied" in opened.problem and _files(folder) == before


def test_a_computer_left_running_says_to_restart_once_the_others_changes_have_come_whole(two, tmp_path):  # noqa: F811
    """S-2979: while they are on their way it waits; once all of it is there, one restart loads it."""
    from engine.handover import COME, NEWER_THERE, open_or_hold, open_workspace, release, take
    from engine.storage import Store
    from engine.worker import Events, Worker

    a, cfg_a, b, cfg_b, folder = two
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    store = Store(a.db_path, cfg=cfg_a)
    try:
        worker = Worker(a, store, cfg_a, Events())
        worker.HEARTBEAT_SECONDS = 0
        worker.sync_if_changed()
        release(a, cfg_a)
        open_workspace(b, cfg_b)
        worker.sync_if_changed()
        assert worker.handover_state()[0] == "elsewhere"  # the other one has it open
        change(b, cfg_b, "Made on B")
        write(b, cfg_b)
        release(b, cfg_b)
        manifest = folder / ".cockpit" / "manifest.json"
        whole = manifest.read_bytes()
        manifest.write_bytes(whole[: len(whole) // 2])
        before = _files(folder)
        assert not worker.sync_if_changed() and worker.handover_state()[0] == "elsewhere"
        manifest.write_bytes(whole)
        assert not worker.sync_if_changed() and worker.handover_state()[0] == "newer"
        assert worker.sync_problem == COME and worker.sync_problem != NEWER_THERE
        assert {k: v for k, v in _files(folder).items() if k not in before} == {}
        take(b, cfg_b, ledger=0)  # it opens there again: back to waiting for it
        worker.sync_if_changed()
        assert worker.handover_state()[0] == "elsewhere"
        release(b, cfg_b)
    finally:
        store.close()
    assert open_or_hold(a, cfg_a).action == "loaded" and "Made on B" in projects(a, cfg_a)
