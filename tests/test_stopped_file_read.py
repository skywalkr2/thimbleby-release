"""A file that stops the app or runs past its limits never stops the mail it came with (S-1700): a message whose files
were being read when the app stopped is handed in at the next read with its files named as not read, and the saved
position moves past it; each file is read in a helper process that is stopped at a time or a memory limit. Read
through the core mailbox connector against a stand-in server, so nothing reaches a network. Names and addresses are
made up here."""

from __future__ import annotations

import imaplib
import os
from datetime import UTC, datetime
from email.message import EmailMessage

import pytest
import yaml

from engine.config import load_config
from engine.extract import DOCUMENT, SPREADSHEET, bounded, fixtures
from engine.extract import attached as attached_module
from engine.extract.core import ExtractError
from engine.storage import Store
from engine.watch import last_read, refresh
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

NOW = datetime(2030, 3, 4, 9, 0, tzinfo=UTC)
ME = "pat.example@example.com"
BOX = "mail.example.com"
XLSX = SPREADSHEET


def message(n: int, files: list[tuple[str, str, bytes]] = ()) -> bytes:
    mail = EmailMessage()
    mail["Message-ID"] = f"<m{n}@mail.example.com>"
    mail["From"] = "Sender Two <sender.two@example.com>"
    mail["To"] = ME
    mail["Date"] = "Mon, 04 Mar 2030 08:30:00 +0000"
    mail["Subject"] = f"Message {n}"
    mail.set_content(f"The words of message {n}.")
    for name, media_type, data in files:
        main, sub = media_type.split("/", 1)
        mail.add_attachment(data, maintype=main, subtype=sub, filename=name)
    return bytes(mail)


class Server:
    """A stand-in IMAP server with one folder, answering a search from a UID as a real one does."""

    messages: dict[int, bytes] = {}

    def __init__(self, host, port, ssl_context=None, timeout=None):
        pass

    def login(self, user, password):
        pass

    def select(self, folder, readonly=False):
        return "OK", [str(len(Server.messages)).encode()]

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"']

    def response(self, name):
        return name, [b"7"]

    def uid(self, command, *args):
        if command == "SEARCH":
            low = int(args[1].split()[1].split(":")[0]) if args[1].startswith("UID") else 1
            return "OK", [b" ".join(str(u).encode() for u in Server.messages if u >= low)]
        uid = int(args[0].split(",")[0])
        if args[1] == "(RFC822.SIZE)":
            return "OK", [f"{uid} (UID {uid} RFC822.SIZE {len(Server.messages[uid])})".encode()]
        return "OK", [(b"1 (BODY[] {10}", Server.messages[uid]), b")"]

    def logout(self):
        pass


@pytest.fixture(autouse=True)
def _server(monkeypatch):
    monkeypatch.setattr(imaplib, "IMAP4_SSL", Server)
    monkeypatch.setenv("MAIL_PASSWORD", "app-password")
    Server.messages = {}


def workspace(tmp_path, **files):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    mailbox = {
        "id": "mail",
        "connector": "mailbox",
        "label": "Inbox",
        "first_run": "all",
        "settings": {"host": BOX, "user": ME, "password": "env:MAIL_PASSWORD", "folder": "INBOX"},
    }
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump({"version": 1, "sources": [mailbox]}), encoding="utf-8")
    if files:
        storage = yaml.safe_load((ws.config_dir / "storage.yaml").read_text(encoding="utf-8"))
        storage.setdefault("files", {}).update(files)
        (ws.config_dir / "storage.yaml").write_text(yaml.safe_dump(storage), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC"})
    return ws, cfg, Store(ws.db_path, cfg=cfg)


def position(store) -> int:
    return last_read(store, "mail").data["state"]["last_uid"]


def handed_in_words(ws, store, result) -> list[str]:
    view = store.read()
    sources = [view.get("source", view.get("request", r).data["source"]) for r in result.new]
    return [(ws.sources_dir / f"{s.data['content_hash']}.txt").read_text(encoding="utf-8") for s in sources]


class AppStopped(BaseException):
    """Stands in for the app ending while it reads a file: nothing after the read runs, as when the process is
    killed or runs out of memory."""


def test_a_message_whose_file_read_was_stopped_part_way_is_handed_in_next_time_with_its_files_not_read(
    tmp_path, monkeypatch
):
    ws, cfg, store = workspace(tmp_path)
    try:
        Server.messages = {1: message(1)}
        refresh(ws, store, cfg, "mail", NOW)
        assert position(store) == 1

        Server.messages[2] = message(2, [("plan.docx", DOCUMENT, fixtures.document())])

        def stops_the_app(*args, **kwargs):
            raise AppStopped

        with monkeypatch.context() as patched:
            patched.setattr(attached_module, "read_bounded", stops_the_app)
            with pytest.raises(AppStopped):
                refresh(ws, store, cfg, "mail", NOW)
        assert position(store) == 1  # nothing about the message was saved, so it is fetched again

        reads = []
        real = attached_module.read_bounded
        monkeypatch.setattr(attached_module, "read_bounded", lambda *a, **k: reads.append(a[1]) or real(*a, **k))
        result = refresh(ws, store, cfg, "mail", NOW)
        assert reads == []  # the file that stopped the app is not read again
        (words,) = handed_in_words(ws, store, result)
        assert "The words of message 2." in words
        assert f"Attached file: plan.docx (not read: {attached_module.STOPPED_BEFORE})" in words
        assert position(store) == 2  # the saved position moves past it

        # The mark went with that read: the next message with the same file has it read as usual.
        Server.messages[3] = message(3, [("plan.docx", DOCUMENT, fixtures.document())])
        result = refresh(ws, store, cfg, "mail", NOW)
        (words,) = handed_in_words(ws, store, result)
        assert reads == ["plan.docx"] and fixtures.TITLE in words and position(store) == 3
        assert not list((ws.private_dir / attached_module.READING).iterdir())
    finally:
        store.close()


def _gone(pid: int) -> bool:
    return bounded.process_size(pid) is None


def test_a_file_read_past_its_time_or_memory_limit_ends_in_a_helper_process_and_the_message_is_still_handed_in(
    tmp_path,
):
    limits = {"max_chars": 5000, "max_bytes": 10**8}
    # A small sheet of many empty rows takes about two seconds to read: past a limit of a fifth of a second.
    slow = fixtures.sheets_of_empty_rows(sheets=6, rows=200_000)
    with pytest.raises(ExtractError, match="longer than 0.2 seconds"):
        bounded.read_bounded(slow, "rows.xlsx", XLSX, seconds=0.2, memory_mb=1024, **limits)
    # A small document of 900,000 empty paragraphs takes over 100 MB to read: past a limit of 64 MB.
    crowded = fixtures.crowded_document(900_000)
    assert len(crowded) < 20_000
    bounded.read_bounded(fixtures.document(), "a.docx", DOCUMENT, seconds=30, memory_mb=1024, **limits)
    helper = bounded.reader_pid()
    assert helper is not None and helper != os.getpid()  # read in a process of its own
    with pytest.raises(ExtractError, match="more than 64 MB"):
        bounded.read_bounded(crowded, "many.docx", DOCUMENT, seconds=30, memory_mb=64, **limits)
    assert _gone(helper)  # the helper that ran past the limit was stopped
    # The next file starts a new helper and reads as before.
    read = bounded.read_bounded(fixtures.document(), "a.docx", DOCUMENT, seconds=30, memory_mb=1024, **limits)
    assert fixtures.TITLE in read.text and bounded.reader_pid() != helper

    # Through a mail read: the message is handed in, its file named with the reason, and the position moves past it.
    ws, cfg, store = workspace(tmp_path, read_seconds=0.2)
    try:
        Server.messages = {1: message(1, [("rows.xlsx", XLSX, slow)])}
        result = refresh(ws, store, cfg, "mail", NOW)
        (words,) = handed_in_words(ws, store, result)
        assert "The words of message 1." in words
        assert "Attached file: rows.xlsx (not read: it took longer than 0.2 seconds to read" in words
        assert position(store) == 1
    finally:
        store.close()


def _helper_that_ends_at_once(conn):
    """Stands in for a helper process that can't start on this computer."""
    os._exit(3)


def test_a_helper_that_cant_start_leaves_files_read_in_the_apps_process_and_stops_being_tried(monkeypatch):
    reader = bounded._Reader()
    monkeypatch.setattr(bounded, "_reader", reader)
    monkeypatch.setattr(bounded, "_helper_main", _helper_that_ends_at_once)
    limits = {"max_chars": 5000, "max_bytes": 10**8, "seconds": 30, "memory_mb": 1024}
    for _ in range(bounded.STOP_AFTER_FAILURES + 1):
        read = bounded.read_bounded(fixtures.document(), "a.docx", DOCUMENT, **limits)
        assert fixtures.TITLE in read.text  # still read, in this process
    assert reader.failed_starts == bounded.STOP_AFTER_FAILURES  # no further start was tried
    assert bounded.reader_pid() is None


def test_a_file_the_person_hands_in_is_read_within_the_time_limit(tmp_path):
    """A file handed in by the person, or attached in a conversation, is read in the helper process with the same time
    limit as a mail's attachment, so a file built to stall never slows the app."""
    from engine.handed_file import read_text

    ws, cfg, store = workspace(tmp_path, read_seconds=0.2)
    try:
        slow = fixtures.sheets_of_empty_rows(sheets=6, rows=200_000)
        with pytest.raises(ExtractError, match="longer than 0.2 seconds"):
            read_text(ws, store, cfg, slow, "rows.xlsx", XLSX)
    finally:
        store.close()
