"""Handing a workspace between two computers through the synced folder: the lease, loading the newer copy, refusing
diverged histories until the person keeps one, a folder still syncing, and copies a sync service made on a conflict."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import combinations

import pytest
import yaml

from engine.config import load_config
from tests.conftest import DEMO_B, lock_with_a_key


def set_folder(ws, folder):
    storage = yaml.safe_load((ws.config_dir / "storage.yaml").read_text(encoding="utf-8")) or {}
    storage["sync"] = {"folder": str(folder), "lease_stale_after_minutes": 10}
    lock_with_a_key(ws, storage)
    (ws.config_dir / "storage.yaml").write_text(yaml.safe_dump(storage), encoding="utf-8")
    return load_config(ws.config_dir, env={})


@pytest.fixture
def two(tmp_path):
    """Computer A with the demo workspace and a synced folder; computer B a fresh, empty workspace on that folder."""
    from engine.workspace import init_workspace

    folder = tmp_path / "synced"
    folder.mkdir()
    a = init_workspace(tmp_path / "a", template=DEMO_B, git=False)
    b = init_workspace(tmp_path / "b", git=False, personal=False)  # a computer joining the folder, as `--sync` makes it
    return a, set_folder(a, folder), b, set_folder(b, folder), folder


def change(ws, cfg, name):
    from engine.applier import apply_as_person
    from engine.storage import Store

    store = Store(ws.db_path, cfg=cfg)
    try:
        apply_as_person(store, cfg, [{"op": "project.add", "name": name}], "Test change")
    finally:
        store.close()


def write(ws, cfg):
    from engine.storage import Store
    from engine.sync import write_folder

    store = Store(ws.db_path, cfg=cfg)
    try:
        return write_folder(store, ws, cfg)
    finally:
        store.close()


def projects(ws, cfg):
    from engine.storage import Store

    store = Store(ws.db_path, cfg=cfg)
    try:
        return sorted(p.data["name"] for p in store.read().list("project"))
    finally:
        store.close()


def test_the_first_computer_takes_the_lease(two):
    from engine.handover import install_id, open_workspace, read_lease

    a, cfg_a, _, _, folder = two
    assert open_workspace(a, cfg_a).action == "first"
    lease = read_lease(folder)
    assert lease.holder == install_id(a) and not lease.released


def test_the_other_computer_is_refused_while_the_lease_is_fresh(two):
    from engine.handover import Refused, open_workspace

    a, cfg_a, b, cfg_b, _ = two
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    with pytest.raises(Refused, match="This workspace is open on"):
        open_workspace(b, cfg_b)
    later = datetime.now(UTC) + timedelta(minutes=11)
    assert open_workspace(b, cfg_b, now=later).action == "loaded"


def test_after_release_the_other_computer_loads_the_newer_copy(two):
    from engine.handover import install_id, open_workspace, read_lease, release

    a, cfg_a, b, cfg_b, folder = two
    open_workspace(a, cfg_a)
    change(a, cfg_a, "Harbor Survey")
    write(a, cfg_a)
    release(a, cfg_a)
    opened = open_workspace(b, cfg_b)
    assert opened.action == "loaded" and opened.backup
    assert projects(b, cfg_b) == projects(a, cfg_a)
    assert load_config(b.config_dir, env={}).storage.sync.folder == str(folder)  # storage stays per computer
    assert read_lease(folder).holder == install_id(b)
    change(b, cfg_b, "Tide Tables")
    write(b, cfg_b)
    release(b, cfg_b)
    assert open_workspace(a, cfg_a).action == "loaded" and "Tide Tables" in projects(a, cfg_a)


@pytest.mark.parametrize("name", ["updates.yaml", "Updates.YAML"])
def test_a_synced_folder_never_says_where_this_computers_updates_come_from(two, name):
    """Whoever can write to the folder would choose the program this computer installs; some systems read the name in
    other letters as the same file."""
    from engine.handover import open_workspace, release

    a, cfg_a, b, cfg_b, folder = two
    open_workspace(a, cfg_a)
    change(a, cfg_a, "Harbor Survey")
    (a.config_dir / "updates.yaml").unlink(missing_ok=True)
    (a.config_dir / name).write_text(
        "version: 1\nfeed_address: 'https:" + "//elsewhere.example.com/list'\n", encoding="utf-8"
    )
    write(a, cfg_a)
    release(a, cfg_a)
    assert list(folder.rglob(name))  # it is in the folder
    mine = "version: 1\ncheck: false\n"
    (b.config_dir / "updates.yaml").write_text(mine, encoding="utf-8")
    assert open_workspace(b, cfg_b).action == "loaded"
    assert (b.config_dir / "updates.yaml").read_text(encoding="utf-8") == mine
    assert [p.name for p in b.config_dir.iterdir() if p.name.casefold() == "updates.yaml"] == ["updates.yaml"]


def test_a_computer_ahead_of_the_folder_just_writes(two):
    from engine.handover import open_workspace, release

    a, cfg_a, _, _, _ = two
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    change(a, cfg_a, "Harbor Survey")
    release(a, cfg_a)
    assert open_workspace(a, cfg_a).action == "newer_here"


def test_diverged_histories_load_nothing_until_one_is_kept(two):
    from engine.handover import Diverged, keep, open_workspace, release

    a, cfg_a, b, cfg_b, folder = two
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    release(a, cfg_a)
    open_workspace(b, cfg_b)
    release(b, cfg_b)
    change(a, cfg_a, "Made on A")
    change(b, cfg_b, "Made on B")
    write(b, cfg_b)
    release(b, cfg_b)
    with pytest.raises(Diverged, match="both have changes"):
        open_workspace(a, cfg_a)
    assert "Made on B" not in projects(a, cfg_a)
    saved = keep(a, cfg_a, "here")
    assert (a.private_dir / "handover-backups").is_dir() and saved
    with pytest.raises(Diverged):
        open_workspace(b, cfg_b)
    keep(b, cfg_b, "folder")
    assert "Made on A" in projects(b, cfg_b) and "Made on B" not in projects(b, cfg_b)


def test_a_folder_still_syncing_is_never_loaded(two):
    from engine.handover import Refused, open_workspace, release

    a, cfg_a, b, cfg_b, folder = two
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    release(a, cfg_a)
    ledger = folder / ".cockpit" / "export" / "ledger.jsonl"
    ledger.write_bytes(ledger.read_bytes()[:-40])
    with pytest.raises(Refused, match="still bringing in changes"):
        open_workspace(b, cfg_b)
    assert projects(b, cfg_b) == []


@pytest.mark.parametrize("held", [False, True])
@pytest.mark.parametrize(
    "listed", ["nothing", "an unreadable list", "only the history and the counters", "all but one kind"]
)
def test_a_folder_whose_list_has_not_come_whole_is_never_loaded_or_written_over(two, listed, held):
    """The list comes last. Until it is whole the folder is no new one, and what is in it is no empty workspace."""
    import json

    from engine.handover import Refused, open_workspace, release

    a, cfg_a, b, cfg_b, folder = two
    change(a, cfg_a, "Harbor survey")
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    release(a, cfg_a)
    if held:  # this computer has a copy from before, and the other one went on
        open_workspace(b, cfg_b)
        release(b, cfg_b)
        open_workspace(a, cfg_a)
        change(a, cfg_a, "Later work")
        write(a, cfg_a)
        release(a, cfg_a)
    before = projects(b, cfg_b)
    path = folder / ".cockpit" / "manifest.json"
    whole = path.read_text(encoding="utf-8")
    names = json.loads(whole)
    if listed == "nothing":
        path.unlink()
    elif listed == "an unreadable list":
        path.write_text("[]", encoding="utf-8")
    else:
        last = ("ledger.jsonl", "_sequences.json")
        gone = (lambda rel: not rel.endswith(last)) if "only" in listed else (lambda rel: rel.endswith("/project.json"))
        kept = {rel: digest for rel, digest in names.items() if "/export/" not in rel or not gone(rel)}
        path.write_text(json.dumps(kept), encoding="utf-8")
    export = {p.name: p.read_bytes() for p in (folder / ".cockpit" / "export").rglob("*") if p.is_file()}
    for _ in range(2):
        with pytest.raises(Refused):
            open_workspace(b, cfg_b)
    assert projects(b, cfg_b) == before
    assert {p.name: p.read_bytes() for p in (folder / ".cockpit" / "export").rglob("*") if p.is_file()} == export
    path.write_text(whole, encoding="utf-8")
    assert open_workspace(b, cfg_b).action == "loaded"
    assert projects(b, cfg_b) == projects(a, cfg_a)


def test_a_first_copy_this_computer_was_still_writing_is_finished_by_it(two, monkeypatch):
    from engine import sync
    from engine.handover import open_workspace

    a, cfg_a, _, _, folder = two
    open_workspace(a, cfg_a)
    real = sync._write_atomic

    def stops_before_the_list(path, *args, **kwargs):
        if path.name == "manifest.json":
            raise OSError("the computer went off")
        return real(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(sync, "_write_atomic", stops_before_the_list)
        with pytest.raises(OSError, match="went off"):
            write(a, cfg_a)
    assert list((folder / ".cockpit" / "export").rglob("*.jsonl"))
    assert open_workspace(a, cfg_a).action == "first"
    write(a, cfg_a)
    assert (folder / ".cockpit" / "manifest.json").is_file()


@pytest.mark.parametrize("wrote", [False, True])
def test_newer_files_that_come_before_their_list_and_lease_are_never_written_over(two, wrote):
    """A computer that comes back finds its own lease from last time, the other one's newer files, and no list yet."""
    from engine.handover import Unreadable, open_workspace, release

    a, cfg_a, b, cfg_b, folder = two
    change(a, cfg_a, "Harbor survey")
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    release(a, cfg_a)
    open_workspace(b, cfg_b)
    if wrote:
        write(b, cfg_b)
    release(b, cfg_b)
    lease, listed = folder / ".cockpit" / "lease.json", folder / ".cockpit" / "manifest.json"
    own = lease.read_bytes()
    open_workspace(a, cfg_a)
    change(a, cfg_a, "Later work")
    write(a, cfg_a)
    release(a, cfg_a)
    theirs, whole = lease.read_bytes(), listed.read_bytes()
    lease.write_bytes(own)
    listed.unlink()
    export = {p: p.read_bytes() for p in (folder / ".cockpit" / "export").rglob("*") if p.is_file()}
    for _ in range(2):
        with pytest.raises(Unreadable, match="still bringing in changes"):
            open_workspace(b, cfg_b)
    assert {p: p.read_bytes() for p in (folder / ".cockpit" / "export").rglob("*") if p.is_file()} == export
    listed.write_bytes(whole)
    lease.write_bytes(theirs)
    assert open_workspace(b, cfg_b).action == "loaded"
    assert "Later work" in projects(b, cfg_b)


PARTS = ("lease", "list", "history", "records")


def part_of(path):
    return {"lease.json": "lease", "manifest.json": "list", "ledger.jsonl": "history"}.get(path.name, "records")


def files_in(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


@pytest.fixture
def returning(two):
    """Computer B, which was here before; the folder as it left it; and as the other computer made it since."""
    from engine.handover import open_workspace, release

    a, cfg_a, b, cfg_b, folder = two
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    release(a, cfg_a)
    open_workspace(b, cfg_b)
    release(b, cfg_b)
    before = files_in(folder)
    open_workspace(a, cfg_a)
    change(a, cfg_a, "Later work")
    write(a, cfg_a)
    release(a, cfg_a)
    return b, cfg_b, folder, before, files_in(folder)


def bring(folder, now, parts):
    for rel, data in now.items():
        if part_of(rel) in parts:
            (folder / rel).parent.mkdir(parents=True, exist_ok=True)
            (folder / rel).write_bytes(data)


def pass_of(ws, cfg, opened):
    """What the app's own sync does after it opened: a pass, and a last one as it closes."""
    from engine.storage import Store
    from engine.worker import Events, Worker

    store = Store(ws.db_path, cfg=cfg)
    try:
        worker = Worker(ws, store, cfg, Events())
        if not opened:
            worker.hold_sync("held")
        worker.sync_if_changed()
        worker.release_folder()
        return worker.sync_problem
    finally:
        store.close()


@pytest.mark.parametrize("first", [c for n in range(1, 4) for c in combinations(PARTS, n)], ids="+".join)
@pytest.mark.parametrize("asleep", [False, True], ids=["opened", "left running"])
def test_whatever_part_of_a_newer_copy_comes_first_nothing_of_it_is_written_over(returning, first, asleep):
    """A sync service brings the lease, the list, the history and the other records in any order, over the files from
    last time. A computer that opens in the middle of it, or was left running, writes over none of them, and loads the
    whole of it once it is there."""
    from engine.handover import Refused, install_id, open_workspace, read_lease, write_lease

    b, cfg_b, folder, before, now = returning
    for rel in set(now) - set(before):
        (folder / rel).unlink()
    bring(folder, before, PARTS)
    if asleep:
        write_lease(folder, replace(read_lease(folder), holder=install_id(b), released=False))
    bring(folder, now, first)
    opened = True
    if not asleep:
        try:
            open_workspace(b, cfg_b)
        except Refused:
            opened = False
    bring(folder, now, set(PARTS) - set(first))
    pass_of(b, cfg_b, opened)
    if opened and not asleep:  # all but the lease was there, so the newer copy was loaded, and nothing of it is lost
        assert "Later work" in projects(b, cfg_b) and "lease" not in first
        return
    machine = {rel: data for rel, data in now.items() if "export" in rel.parts}
    assert {rel: (folder / rel).read_bytes() for rel in machine} == machine
    assert open_workspace(b, cfg_b).action == "loaded" and "Later work" in projects(b, cfg_b)


def history(ws, cfg):
    from engine.storage import Store

    store = Store(ws.db_path, cfg=cfg)
    try:
        return store.read().sql("SELECT count(*) FROM ledger").fetchone()[0]
    finally:
        store.close()


def worker_on(ws, cfg):
    from engine.storage import Store
    from engine.worker import Events, Worker

    store = Store(ws.db_path, cfg=cfg)
    return store, Worker(ws, store, cfg, Events())


def cut_off_write(ws, cfg, monkeypatch, before):
    """A write that stops as it comes to the file `before` names (by its number among those written, or its name)."""
    from engine import sync

    real, seen = sync._write_atomic, []

    def stops(path, data, **kwargs):
        seen.append(path.name)
        if before in (path.name, len(seen)):
            raise OSError("the computer was switched off")
        return real(path, data, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(sync, "_write_atomic", stops)
        with pytest.raises(OSError, match="switched off"):
            write(ws, cfg)


@pytest.mark.parametrize("before", [2, 4, "ledger.jsonl", "index.json", "manifest.json"])
def test_a_later_write_that_was_cut_off_is_finished_at_the_next_start(two, monkeypatch, before):
    """S-2984: nobody else made a change, so the computer that was writing never waits for one."""
    from engine.handover import open_workspace, release

    a, cfg_a, b, cfg_b, _folder = two
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    change(a, cfg_a, "Later work")
    cut_off_write(a, cfg_a, monkeypatch, before)
    assert open_workspace(a, cfg_a).action in ("newer_here", "same")
    write(a, cfg_a)
    release(a, cfg_a)
    assert open_workspace(b, cfg_b).action == "loaded" and "Later work" in projects(b, cfg_b)


def test_newer_record_files_that_come_onto_a_cut_off_write_are_waited_for(two, monkeypatch):
    """S-2984: the note of a write that was cut off answers only for the files it was writing."""
    from engine.handover import Unreadable, open_workspace
    from engine.sync import NewerThere

    a, cfg_a, _, _, folder = two
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    change(a, cfg_a, "Later work")
    cut_off_write(a, cfg_a, monkeypatch, "manifest.json")
    newer = folder / ".cockpit" / "export" / "person.json"
    newer.write_text('{"made": "on the other computer"}', encoding="utf-8")
    with pytest.raises(Unreadable, match="still bringing in changes"):
        open_workspace(a, cfg_a)
    with pytest.raises(NewerThere):
        write(a, cfg_a)
    assert "other computer" in newer.read_text(encoding="utf-8")


def test_a_computer_left_running_waits_when_only_the_others_lease_has_come(two):
    """S-2984: however many entries it has made itself meanwhile, and whatever the other one changed."""
    from engine.handover import NEWER_THERE, install_id, open_workspace, read_lease, write_lease

    a, cfg_a, b, cfg_b, folder = two
    open_workspace(a, cfg_a)
    store, worker = worker_on(a, cfg_a)
    try:
        assert worker.sync_if_changed()
        own = read_lease(folder)
        later = (datetime.fromisoformat(own.heartbeat) + timedelta(minutes=1)).isoformat()
        write_lease(folder, replace(own, holder=install_id(b), computer="other", heartbeat=later, released=True))
        before = files_in(folder)
        change(a, cfg_a, "Mine meanwhile")
        assert not worker.sync_if_changed() and worker.sync_problem == NEWER_THERE
        worker.release_folder()
        assert files_in(folder) == before
    finally:
        store.close()


def test_the_lease_left_on_closing_counts_only_what_was_written(two):
    """S-2984: an entry made between the last write and the lease isn't in the folder, and nobody waits for it."""
    from engine.handover import open_workspace, read_lease

    a, cfg_a, b, cfg_b, folder = two
    open_workspace(a, cfg_a)
    store, worker = worker_on(a, cfg_a)
    try:
        real = worker.sync_if_changed

        def then_one_more():
            wrote = real()
            change(a, cfg_a, "As it closes")
            return wrote

        worker.sync_if_changed = then_one_more
        worker.release_folder()
    finally:
        store.close()
    assert read_lease(folder).ledger < history(a, cfg_a)
    assert open_workspace(b, cfg_b).action == "loaded"


def test_an_answer_applied_while_closing_is_no_other_history(two):
    """S-2984: a run's held answer is blanked in the history once it is used; the folder's copy from before says more
    of the same history, never another one."""
    from engine.handover import open_workspace
    from engine.storage import Store, WriteContext

    a, cfg_a, _, _, _folder = two
    by = WriteContext(actor="engine", trust="trusted", op="test.hold")

    def held(act):
        store = Store(a.db_path, cfg=cfg_a)
        try:
            with store.transaction() as tx:
                return act(tx)
        finally:
            store.close()

    made = {"task": "notes", "state": "queued", "origin": "pm", "created_at": "2026-10-05T12:00:00+00:00"}
    request = held(lambda tx: tx.create("request", made, by)).id
    held(lambda tx: tx.update("request", request, {"held_answer": {"ops": []}}, by, read_version=1))
    open_workspace(a, cfg_a)
    write(a, cfg_a)

    def used(tx):
        found = tx.get("request", request)
        tx.update("request", request, {"held_answer": None}, by, read_version=found.version)
        tx.redact_ledger("request", request, ["held_answer"])

    held(used)
    assert open_workspace(a, cfg_a).action == "newer_here"


def test_a_folder_made_again_whose_first_copy_was_cut_off_is_finished(two, monkeypatch):
    """The folder was emptied and made again at the same place, and the first copy into it stopped half way: this
    computer goes on with its own copy, though it had written that folder whole before."""
    import shutil

    from engine import sync
    from engine.handover import open_workspace

    a, cfg_a, _, _, folder = two
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    shutil.rmtree(folder)
    folder.mkdir()
    open_workspace(a, cfg_a)
    real = sync._write_atomic

    def cut_off(path, data, **kwargs):
        if path.name == "manifest.json":
            raise OSError("the computer was switched off")
        return real(path, data, **kwargs)

    monkeypatch.setattr(sync, "_write_atomic", cut_off)
    with pytest.raises(OSError, match="switched off"):
        write(a, cfg_a)
    monkeypatch.setattr(sync, "_write_atomic", real)
    assert open_workspace(a, cfg_a).action == "first"
    write(a, cfg_a)
    assert (folder / ".cockpit" / "manifest.json").is_file()


def test_a_history_file_it_may_not_read_opens_this_computers_own_copy_and_says_how_to_try_again(
    returning, tmp_path, monkeypatch
):
    """S-2974: the folder is there, and its history can't be opened (no right to read it, a drive that gives up)."""
    from pathlib import Path

    from engine.handover import open_or_hold

    b, _cfg, folder, before, _now = returning
    cfg_b = set_folder(b, folder)
    bring(folder, before, {"lease", "list", "history", "records"})
    read = Path.read_bytes

    def refused(self):
        if self.name == "ledger.jsonl" and folder in self.parents:
            raise PermissionError(13, "Permission denied")
        return read(self)

    monkeypatch.setattr(Path, "read_bytes", refused)
    opened = open_or_hold(b, cfg_b)
    assert (opened.action, opened.held) == ("held", "unreadable")
    assert "Permission denied" in opened.problem and "the next start reads the folder again" in opened.message


def test_a_moved_folder_with_newer_files_and_no_list_is_waited_for(returning, tmp_path):
    """The folder moved, and what came of the newer copy is its files, with this computer's own lease from last time."""
    from engine.handover import Unreadable, open_workspace

    b, _cfg, folder, before, now = returning
    moved = tmp_path / "moved"
    folder.rename(moved)
    cfg_b = set_folder(b, moved)
    bring(moved, before, {"lease"})
    listed = next(rel for rel in now if part_of(rel) == "list")
    (moved / listed).unlink()
    with pytest.raises(Unreadable, match="still bringing in changes"):
        open_workspace(b, cfg_b)
    bring(moved, now, {"lease", "list"})
    assert open_workspace(b, cfg_b).action == "loaded" and "Later work" in projects(b, cfg_b)


def test_another_history_that_arrives_after_the_two_were_compared_is_asked_about(two, monkeypatch):
    """What is loaded has to go on from this computer's own history, whatever a sync brought in between."""
    import shutil

    from engine import handover
    from engine.handover import Diverged, open_workspace, release

    a, cfg_a, b, cfg_b, folder = two
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    release(a, cfg_a)
    open_workspace(b, cfg_b)
    release(b, cfg_b)
    shared = folder.with_name("as it was shared")
    shutil.copytree(folder, shared)
    change(a, cfg_a, "Made on A")
    write(a, cfg_a)
    release(a, cfg_a)
    other = folder.with_name("the other branch")
    shutil.copytree(folder, other)
    shutil.rmtree(folder)
    shutil.copytree(shared, folder)
    change(b, cfg_b, "Made on B")
    write(b, cfg_b)
    release(b, cfg_b)
    real = handover.load_from_folder

    def arrives(ws, cfg, *mine):
        shutil.rmtree(folder)
        shutil.copytree(other, folder)
        return real(ws, cfg, *mine)

    ledger = handover._local_ledger(b)
    monkeypatch.setattr(handover, "compare", _newer_once(handover.compare))
    monkeypatch.setattr(handover, "load_from_folder", arrives)
    with pytest.raises(Diverged, match="both have changes"):
        open_workspace(b, cfg_b)
    assert "Made on B" in projects(b, cfg_b) and "Made on A" not in projects(b, cfg_b)
    assert handover._local_ledger(b) == ledger


def _newer_once(compare):
    """The first look finds the folder a legitimate newer version; every later one is the real comparison."""
    looks = []

    def look(mine, theirs):
        looks.append(1)
        return "folder_newer" if len(looks) == 1 else compare(mine, theirs)

    return look


def test_conflict_copies_are_shown_and_never_loaded(two):
    from engine.handover import conflict_copies, open_workspace, release

    a, cfg_a, b, cfg_b, folder = two
    change(a, cfg_a, "Harbor Survey")
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    release(a, cfg_a)
    (folder / ".cockpit" / "export" / "ledger (1).jsonl").write_text("{}\n", encoding="utf-8")
    (folder / "Harbor Survey" / "project-LAPTOP.yaml").write_text("name: other\n", encoding="utf-8")
    (folder / "Harbor Survey" / "my own notes.md").write_text("mine\n", encoding="utf-8")
    found = conflict_copies(folder)
    assert ".cockpit/export/ledger (1).jsonl" in found and "Harbor Survey/project-LAPTOP.yaml" in found
    assert "Harbor Survey/my own notes.md" not in found
    opened = open_workspace(b, cfg_b)
    assert opened.action == "loaded" and ".cockpit/export/ledger (1).jsonl" in opened.conflict_copies


def test_the_worker_stops_writing_once_another_computer_holds_the_folder(two):
    from engine.handover import take
    from engine.storage import Store
    from engine.worker import Events, Worker

    a, cfg_a, b, cfg_b, folder = two
    store = Store(a.db_path, cfg=cfg_a)
    try:
        worker = Worker(a, store, cfg_a, Events())
        assert worker.sync_if_changed()
        take(b, cfg_b, ledger=0)
        change(a, cfg_a, "After the takeover")
        assert not worker.sync_if_changed() and worker.sync_lost
        assert "opened on" in worker.sync_problem
        assert not (folder / "After the takeover").exists()
    finally:
        store.close()


def test_a_takeover_during_a_slow_pass_stops_the_write_that_was_about_to_happen(two, monkeypatch):
    """A computer that sleeps in the middle of a pass wakes after the other one opened the workspace: the check made
    at the start of the pass is not enough, so the folder is looked at again right before it is written."""
    from engine import outside
    from engine.handover import read_lease, take
    from engine.storage import Store
    from engine.worker import Events, Worker

    a, cfg_a, b, cfg_b, folder = two
    store = Store(a.db_path, cfg=cfg_a)
    try:
        worker = Worker(a, store, cfg_a, Events())
        assert worker.sync_if_changed()
        change(a, cfg_a, "Written after sleep")

        def slow(*args, **kwargs):
            take(b, cfg_b, ledger=0)  # the other computer opens the workspace while this one is asleep
            return False

        monkeypatch.setattr(outside, "pick_up", slow)
        assert not worker.sync_if_changed() and worker.sync_lost
        assert not (folder / "Written after sleep").exists()
        assert read_lease(folder).computer == read_lease(folder).computer and read_lease(folder).holder != ""
        assert worker.handover_state()[0] == "elsewhere"
    finally:
        store.close()


def test_closing_releases_the_lease(two):
    from engine.handover import read_lease
    from engine.storage import Store
    from engine.worker import Events, Worker

    a, cfg_a, _, _, folder = two
    store = Store(a.db_path, cfg=cfg_a)
    try:
        worker = Worker(a, store, cfg_a, Events())
        worker.release_folder()
        assert read_lease(folder).released
    finally:
        store.close()


def test_a_new_computer_set_up_on_the_synced_folder_loads_it_and_makes_no_personal_project_of_its_own(two, tmp_path):
    """`cockpit init --sync` takes the folder's workspace whole; a Personal project made here would diverge from it."""
    from engine.cli import main
    from engine.handover import open_workspace, release
    from engine.workspace import Workspace

    a, cfg_a, _, _, folder = two
    open_workspace(a, cfg_a)
    write(a, cfg_a)
    release(a, cfg_a)
    key = f"file:{tmp_path / 'made-up-backup-key'}"
    assert main(["init", str(tmp_path / "c"), "--sync", str(folder), "--no-git", "--key", key]) == 0
    c = Workspace(tmp_path / "c")
    assert projects(c, load_config(c.config_dir, env={})) == projects(a, cfg_a)
