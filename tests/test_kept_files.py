"""Opening a kept file from the installed app's window (Files): only a file this workspace keeps, saved under the
private folder first. A document or media kind is handed to the computer's program; any other kind is only shown in its
folder, never started."""

import re
import subprocess

import pytest

from engine import kept_files
from engine.files import add_file
from engine.storage import Store, WriteContext
from tests.test_appwindow import make

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
LISTS = {
    "extensions": ["pdf", "png", "txt"],
    "types": ["application/pdf", "image/png", "text/plain"],
}


@pytest.fixture
def env(workspace):
    cfg = workspace.config(env={})
    store = Store(workspace.db_path, cfg=cfg)
    yield workspace, cfg, store
    store.close()


def run(env, name, media_type, **lists):
    ws, cfg, store = env
    kept = add_file(store, cfg, PNG, name=name, media_type=media_type, preserve_generic=True)
    started, shown = [], []
    result = kept_files.open_kept(store, ws.private_dir, kept.id, started.append, shown.append, **(lists or LISTS))
    return kept, result, started, shown


def test_a_document_is_saved_under_the_private_folder_and_handed_to_the_computer(env):
    ws, _, _ = env
    kept, result, started, shown = run(env, "../../evil/cover.png", "image/png")
    assert result == kept_files.OPENED and shown == []
    (path,) = started
    assert path.read_bytes() == PNG
    assert path.parent == ws.private_dir / kept_files.FOLDER / kept.id and path.name == "cover.png"


@pytest.mark.parametrize(
    ("name", "media_type"),
    [
        ("run.command", "image/png"),
        ("Tool.app", "application/pdf"),
        ("invoice.pdf.command", "application/pdf"),
        ("report.sh", "application/pdf"),  # the type claims a pdf; the name decides
        ("setup.exe", "text/plain"),
        ("noending", "image/png"),
        ("cover.png", "application/octet-stream"),  # the ending is listed but the stored type is not
    ],
)
def test_any_other_kind_is_shown_in_its_folder_and_never_started(env, name, media_type):
    _, result, started, shown = run(env, name, media_type)
    assert result == kept_files.SHOWN and started == [] and len(shown) == 1


def test_the_result_says_which_happened(env):
    assert run(env, "x.command", "image/png")[1] == kept_files.SHOWN


def test_the_default_settings_list_documents_and_never_scripts(env):
    _, cfg, _ = env
    files = cfg.storage.files
    for ending in ("pdf", "docx", "mp4", "mov", "md"):
        assert ending in files.open_extensions
    for ending in (
        "command",
        "sh",
        "app",
        "exe",
        "bat",
        "ps1",
        "jar",
        "scpt",
        "pkg",
        "dmg",
        "terminal",
        "webloc",
        "url",
    ):
        assert ending not in files.open_extensions


@pytest.mark.parametrize("asked", ["FILE-99999", "../../etc/passwd", "file:///etc/passwd", "ACT-1", "", None, 7])
def test_anything_but_a_kept_file_is_refused_and_nothing_is_saved_or_started(env, asked):
    ws, _, store = env
    started, shown = [], []
    assert kept_files.open_kept(store, ws.private_dir, asked, started.append, shown.append, **LISTS) is None
    assert started == [] and shown == [] and not (ws.private_dir / kept_files.FOLDER).exists()


def test_the_window_bridge_hands_the_id_to_the_apps_opener_and_says_what_happened(env):
    shell, _, _ = make()
    from engine.appwindow import PageApi

    api = PageApi(shell)
    assert api.open_file("FILE-1") == ""  # no workspace open yet
    asked = []
    shell.open_kept = lambda file_id: asked.append(file_id) or kept_files.SHOWN
    assert api.open_file("FILE-1") == "shown" and asked == ["FILE-1"]


def test_the_windows_opener_reads_the_workspace_store_not_the_start_up_status(env, monkeypatch):
    from engine.desktop import kept_opener

    ws, cfg, store = env
    kept = add_file(store, cfg, PNG, name="cover.png", media_type="image/png", preserve_generic=True)
    started = []
    monkeypatch.setattr(kept_files, "start_program", started.append)
    monkeypatch.setattr(kept_files.open_kept, "__defaults__", (started.append, kept_files.show_in_folder))
    assert kept_opener(ws, cfg, lambda: store)(kept.id) == kept_files.OPENED
    assert started and started[0].read_bytes() == PNG
    assert kept_opener(ws, cfg, lambda: store)("file-missing") is None
    assert kept_opener(ws, cfg, lambda: None)(kept.id) is None  # the app is being replaced


# ---- a file that came by mail keeps the mark that it came from the internet (S-1488) ----


def by_mail(env, name="report.pdf"):
    """An attachment as the mail reading keeps it: untrusted, written by the reader, from no one in particular."""
    from types import SimpleNamespace

    from engine.extract.attached import _keep

    _, cfg, store = env
    assert _keep(store, cfg, SimpleNamespace(data=PNG, media_type="application/pdf"), name, None, "internal")[1] is None
    return next(f for f in store.read().list("file") if f.data["name"] == name)


def test_a_file_that_came_by_mail_is_marked_before_it_is_opened_or_shown_and_one_the_person_added_is_not(env):
    ws, cfg, store = env
    done: list = []
    asked = {**LISTS, "mark": lambda p: done.append(("mark", p.name, p.is_file())) or True}

    def open_(file_id):
        return kept_files.open_kept(
            store,
            ws.private_dir,
            file_id,
            lambda p: done.append(("start", p.name)),
            lambda p: done.append(("show", p.name)),
            **asked,
        )

    assert open_(by_mail(env).id) == kept_files.OPENED
    assert open_(by_mail(env, "setup.exe").id) == kept_files.SHOWN
    assert done == [
        ("mark", "report.pdf", True),
        ("start", "report.pdf"),
        ("mark", "setup.exe", True),
        ("show", "setup.exe"),
    ]
    done.clear()
    own = add_file(store, cfg, PNG, name="mine.pdf", media_type="application/pdf", preserve_generic=True)
    # A copy an add-on made for the person to work on is their own act, though a program wrote it.
    copy = add_file(
        store, cfg, PNG, name="chapter.pdf", media_type="application/pdf", preserve_generic=True, origin="tool"
    )
    for mine in (own, copy):
        assert open_(mine.id) == kept_files.OPENED
    assert [d[0] for d in done] == ["start", "start"]


def test_the_mark_is_the_systems_own_on_windows_and_on_the_mac(tmp_path):
    path = tmp_path / "report.pdf"
    path.write_bytes(PNG)
    assert kept_files.mark_from_internet(path, "win32") is True
    # Elsewhere the stream's name is an ordinary file's, which is what this test can read.
    assert (tmp_path / "report.pdf:Zone.Identifier").read_text(encoding="utf-8").splitlines() == [
        "[ZoneTransfer]",
        "ZoneId=3",
    ]
    ran = []

    def run(command, **_):
        ran.append(command)
        return subprocess.CompletedProcess(command, 0)

    assert kept_files.mark_from_internet(path, "darwin", run) is True
    (command,) = ran
    assert command[:3] == ["/usr/bin/xattr", "-w", "com.apple.quarantine"] and command[-1] == str(path)
    assert re.fullmatch(r"0081;[0-9a-f]{8};\w+;", command[3])
    assert kept_files.mark_from_internet(path, "linux", run) is True and len(ran) == 1


def test_a_mark_that_cannot_be_written_is_said_and_never_raised(tmp_path):
    def refused(command, **_):
        return subprocess.CompletedProcess(command, 1)

    def missing(*_a, **_k):
        raise FileNotFoundError

    assert kept_files.mark_from_internet(tmp_path / "a.pdf", "darwin", refused) is False
    assert kept_files.mark_from_internet(tmp_path / "a.pdf", "darwin", missing) is False
    assert kept_files.mark_from_internet(tmp_path / "gone" / "a.pdf", "win32") is False


def test_a_file_that_cannot_be_marked_still_opens_and_the_person_is_told_once(env):
    ws, _, store = env
    started, told = [], []
    for file_id in (by_mail(env).id, by_mail(env, "second.pdf").id, by_mail(env).id):
        result = kept_files.open_kept(
            store,
            ws.private_dir,
            file_id,
            started.append,
            mark=lambda _p: False,
            unmarked=lambda: told.append(1),
            **LISTS,
        )
        assert result == kept_files.OPENED
    assert len(started) == 3 and told == [1]


def test_the_window_has_the_page_say_that_a_file_could_not_be_marked():
    shell, window, _ = make()

    def work():
        shell.show_app("http://127.0.0.1:1/")
        shell.say_unmarked()
        return 0

    assert shell.run(work) == 0
    assert any("thimbleby:open-unmarked" in str(call) for call in window.calls)


# ---- the opened copy is the person's once they save in it (S-2288) ----


def opener(env, file_id):
    """Open a file as the window does; returns what happened, the path handed over and how often the person was told
    that it is their own edited copy."""
    ws, _, store = env
    started, told = [], []
    result = kept_files.open_kept(
        store, ws.private_dir, file_id, started.append, edited=lambda: told.append(1), **LISTS
    )
    assert result == kept_files.OPENED
    return started[0], len(told)


def added(env, name="plan.pdf", data=PNG):
    _, cfg, store = env
    return add_file(store, cfg, data, name=name, media_type="application/pdf", preserve_generic=True)


def test_opening_a_file_again_opens_the_persons_edits_and_says_so(env):
    kept = added(env)
    path, told = opener(env, kept.id)
    assert told == 0
    path.write_bytes(b"an hour of work")

    again, told = opener(env, kept.id)
    assert again == path and path.read_bytes() == b"an hour of work" and told == 1

    path.unlink()  # they threw their copy away: the kept file is opened again
    fresh, told = opener(env, kept.id)
    assert fresh.read_bytes() == PNG and told == 0


def test_an_untouched_copy_a_program_holds_open_is_handed_over_without_a_write(env, monkeypatch):
    kept = added(env)
    path, _ = opener(env, kept.id)

    def held(*_a, **_k):
        raise PermissionError(13, "in use")

    monkeypatch.setattr(kept_files, "_put", held)
    assert opener(env, kept.id) == (path, 0)


def test_edits_saved_before_a_rename_are_found_under_the_new_name(env):
    _, _, store = env
    kept = added(env)
    path, _ = opener(env, kept.id)
    path.write_bytes(b"edited")
    with store.transaction() as tx:
        person = WriteContext(actor="pm", trust="trusted", op="record.update")
        tx.update("file", kept.id, {"name": "final.pdf"}, person, read_version=kept.version)
    assert opener(env, kept.id) == (path, 1)
    assert path.read_bytes() == b"edited"


def test_a_copy_is_never_left_half_written(env, monkeypatch):
    ws, _, _ = env
    kept = added(env)

    def full(*_a, **_k):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patched:
        patched.setattr("pathlib.Path.replace", full)
        with pytest.raises(OSError):
            opener(env, kept.id)
    assert list((ws.private_dir / kept_files.FOLDER / kept.id).iterdir()) == []
    assert opener(env, kept.id)[1] == 0, "a write that stopped is never taken for the person's edits"


def test_a_start_clears_the_copies_that_equal_the_kept_file_and_never_an_edited_one(env):
    from api.app import create_app

    ws, cfg, store = env
    same, edited, busy = added(env, "same.pdf"), added(env, "edited.pdf"), added(env, "busy.pdf")
    paths = {f.id: opener(env, f.id)[0] for f in (same, edited, busy)}
    paths[edited.id].write_bytes(b"edited")
    own = paths[same.id].with_name("My own notes.pdf")
    own.write_bytes(b"saved beside it by the person")
    (paths[busy.id].parent / "~$busy.pdf").write_bytes(b"lock")  # how an office program says it has the file open
    store.close()

    create_app(ws, cfg, "test-token", start_worker=False)

    assert not paths[same.id].exists() and own.is_file()
    assert paths[edited.id].read_bytes() == b"edited"
    assert paths[busy.id].is_file()


def test_the_window_has_the_page_say_that_the_edited_copy_was_opened():
    shell, window, _ = make()

    def work():
        shell.show_app("http://127.0.0.1:1/")
        shell.say_edited()
        return 0

    assert shell.run(work) == 0
    assert any("thimbleby:open-edited" in str(call) for call in window.calls)
