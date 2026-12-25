"""Reading files as text (design 6.2): the core's readers, plugins' readers first, attachments in what the assistant
reads, files nothing reads flagged once, and the readers' own check at startup as a line on Today."""

import base64
import io
import json
import random
import re
import zipfile
from datetime import UTC, datetime
from email.message import EmailMessage

import pytest
import yaml

from engine.config import load_config
from engine.extract import DOCUMENT, PDF, PRESENTATION, SPREADSHEET, Unsupported, fixtures, health, read_file
from engine.extract.core import COULDNT_READ, CUT_MARK, ExtractError
from engine.storage import Store
from tests.conftest import DEMO_B

NOW = datetime(2030, 3, 4, 9, 0, tzinfo=UTC)
BIG = {"max_chars": 5000, "max_bytes": 10**7}


def make(tmp_path, sources, **watch):
    from engine.workspace import init_workspace

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    (ws.config_dir / "watch.yaml").write_text(
        yaml.safe_dump({"version": 1, "sources": sources, **watch}), encoding="utf-8"
    )
    cfg = load_config(ws.config_dir, env={})
    return ws, cfg, Store(ws.db_path, cfg=cfg)


def attached(name, media_type, data):
    return {"name": name, "media_type": media_type, "data": base64.b64encode(data).decode()}


def mail_source(files):
    item = {
        "key": "m1",
        "title": "Plan attached",
        "text": "Here is the plan.",
        "message": {"sender": "A Sender <sender@example.com>", "received": "2030-03-04T08:30:00+00:00"},
        "files": files,
    }
    return {"id": "mail", "connector": "fake", "label": "Inbox", "first_run": "all", "settings": {"items": [item]}}


def handed_text(ws, store, request_id):
    request = store.read().get("request", request_id)
    source = store.read().get("source", request.data["source"])
    return (ws.sources_dir / f"{source.data['content_hash']}.txt").read_text(encoding="utf-8")


# ---- the readers -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", list(fixtures.CHECKS))
def test_each_reader_reads_its_tiny_file_in_full(kind):
    media_type, build, phrases = fixtures.CHECKS[kind]
    read = read_file(build(), "check", media_type, **BIG)
    assert read.kind == kind and not read.cut
    assert all(phrase in read.text for phrase in phrases)


@pytest.mark.parametrize("media_type", [DOCUMENT, SPREADSHEET, PRESENTATION, PDF])
def test_a_file_says_which_names_its_own_fields_give_beside_its_text_never_in_it(media_type):
    build = {
        DOCUMENT: fixtures.document,
        SPREADSHEET: fixtures.spreadsheet,
        PRESENTATION: fixtures.presentation,
        PDF: fixtures.pdf,
    }[media_type]
    assert read_file(build(), "check", media_type, **BIG).authors == ()
    read = read_file(build(by="  Quillon \n Marsh "), "check", media_type, **BIG)
    assert read.authors == ("Quillon Marsh",) and "Quillon" not in read.text
    if media_type != PDF:
        two = read_file(build(by="Quillon Marsh", saved_by="Ottilie Venn"), "check", media_type, **BIG)
        assert two.authors == ("Quillon Marsh", "Ottilie Venn")
    (long,) = read_file(build(by="x" * 5000), "check", media_type, **BIG).authors
    assert len(long) == 200


def test_a_file_whose_fields_cant_be_read_is_still_read(monkeypatch):
    from engine.extract import office

    monkeypatch.setattr(office, "_PROPERTIES", "word/document.xml")
    read = read_file(fixtures.document(by="Quillon Marsh"), "check", DOCUMENT, **BIG)
    assert read.text and read.authors == ()


def test_the_names_a_file_gives_come_through_the_reading_kept_apart_from_the_app():
    from engine.extract.bounded import read_bounded

    read = read_bounded(fixtures.document(by="Quillon Marsh"), "check", DOCUMENT, seconds=30, memory_mb=1000, **BIG)
    assert read.authors == ("Quillon Marsh",)


def test_a_document_keeps_its_order_and_a_spreadsheet_its_cells():
    document = read_file(fixtures.document(), "a.docx", DOCUMENT, **BIG).text.splitlines()
    assert document[:2] == [fixtures.TITLE, fixtures.BODY]
    assert document[2] == f"{fixtures.CELL} | 12" and document[3].startswith("Comment by ")
    sheet = read_file(fixtures.spreadsheet(), "a.xlsx", SPREADSHEET, **BIG).text
    assert sheet.startswith("Sheet: Costs") and f"A2: {fixtures.CELL} | B2: 12" in sheet
    assert f"Comment on B2 by {fixtures.AUTHOR}: {fixtures.COMMENT}" in sheet
    slides = read_file(fixtures.presentation(), "a.pptx", PRESENTATION, **BIG).text
    assert slides.startswith("Slide 1:") and slides.endswith(f"Speaker notes:\n{fixtures.NOTE}")
    assert "\n1\n" not in slides  # the slide number is not text


CORRUPT = {
    "not a zip": ("document", DOCUMENT, b"this is not a zip file"),
    "a cut zip": ("document", DOCUMENT, fixtures.document()[:60]),
    "a part that isn't xml": ("document", DOCUMENT, fixtures.zipped({"word/document.xml": "<w:document"})),
    "a zip of something else": ("document", DOCUMENT, fixtures.zipped({"readme.txt": "not a document"})),
    "a document read as a spreadsheet": ("spreadsheet", SPREADSHEET, fixtures.document()),
    "a presentation that isn't one": ("presentation", PRESENTATION, b"PK\x03\x04 broken"),
    "a broken pdf": ("pdf", PDF, b"%PDF-1.4 broken"),
    "a pdf with no text": ("pdf", PDF, fixtures.pdf("")),
    "text in no known encoding": ("text", "text/plain", b"\xff\xfe\x00 not utf-8 \x80"),
    "a document with nothing in it": (
        "document",
        DOCUMENT,
        fixtures.empty_document(),
    ),
}


EMPTY_DOCUMENT = CORRUPT["a document with nothing in it"][2]


@pytest.mark.parametrize("case", list(CORRUPT))
def test_a_file_that_cant_be_read_gives_a_reason_and_its_kind_never_an_empty_text(case):
    kind, media_type, data = CORRUPT[case]
    with pytest.raises(ExtractError) as failed:
        read_file(data, "broken", media_type, **BIG)
    assert failed.value.reason.strip() and failed.value.kind == kind


def test_the_text_is_cut_at_the_size_with_a_mark():
    body = "A line of the plan that repeats. " * 40
    for media_type, data in ((DOCUMENT, fixtures.document(body=body)), ("text/plain", (body * 5).encode())):
        read = read_file(data, "long", media_type, max_chars=300, max_bytes=10**7)
        assert read.cut and read.text.endswith(CUT_MARK) and len(read.text) <= 300 + len(CUT_MARK) + 1
    short = read_file(fixtures.document(), "short", DOCUMENT, **BIG)
    assert not short.cut and CUT_MARK not in short.text


def test_a_file_over_the_limit_is_not_read():
    with pytest.raises(ExtractError, match="larger than"):
        read_file(fixtures.document(), "big.docx", DOCUMENT, max_chars=5000, max_bytes=100)


def test_markup_that_declares_entities_is_refused():
    packed = fixtures.zipped({"word/document.xml": '<!DOCTYPE d [<!ENTITY a "aaaa">]><d><body/></d>'})
    with pytest.raises(ExtractError, match="isn't safe"):
        read_file(packed, "x.docx", DOCUMENT, **BIG)


def test_the_name_decides_when_the_type_is_missing_or_generic():
    for declared in ("", "application/octet-stream", None):
        assert read_file(fixtures.document(), "plan.DOCX", declared, **BIG).kind == "document"
    assert read_file(fixtures.pdf(), "plan.pdf", "Application/PDF; name=plan.pdf", **BIG).kind == "pdf"
    with pytest.raises(Unsupported) as unsupported:
        read_file(b"\x00\x01", "archive.bin", "application/zip", **BIG)
    assert unsupported.value.media_type == "application/zip"


# ---- plugins' readers come first -------------------------------------------------------------------------------------

PLUGIN = """
from engine.plugin_api import ExtractError, Settings

class Config(Settings):
    pass

def read(data, name):
    if name.startswith("skip"):
        return None
    if data.startswith(b"LOCKED"):
        raise ExtractError("the file is locked")
    if data.startswith(b"CRASH"):
        raise RuntimeError("broken")
    return "plugin read " + name

def register(registrar):
    registrar.extractor("p21/documents", label="Special documents", media_types=["%s"], extract=read)
"""


@pytest.fixture
def plugin(tmp_path):
    folder = tmp_path / "p21"
    folder.mkdir()
    (folder / "fixture.py").write_text(PLUGIN % DOCUMENT, encoding="utf-8")
    manifest = {
        "name": "p21",
        "version": "0.1.0",
        "plugin_api": ">=0.3,<0.4",
        "description": "Extractor fixture",
        "entry": "fixture:register",
        "config_schema": "fixture:Config",
        "provides": {"extractors": ["p21/documents"]},
    }
    (folder / "plugin.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
    return folder


def test_a_plugin_reader_is_used_before_the_cores_and_declining_falls_back_to_it(plugin, tmp_path):
    from engine.files import add_file
    from engine.plugin_api.testing import plugin_workspace

    with plugin_workspace(plugin, root=tmp_path) as ws:
        assert "p21/documents" in ws.registered()["extractors"]

        def stored(name):
            return add_file(ws.store, ws.cfg, fixtures.document(), name=name, media_type=DOCUMENT).id

        assert ws.view().file_text(stored("a.docx")) == "plugin read a.docx"  # the core could have read it too
        declined = ws.view().file_text(stored("skip.docx"))
        assert fixtures.BODY in declined and "plugin read" not in declined
        host = ws.store.plugins
        assert host.read_with_plugins(DOCUMENT, b"x", "skip.docx") is None
        assert host.read_with_plugins(PDF, b"x", "x.pdf") is None  # not a type it registered
        read = read_file(fixtures.document(), "b.docx", DOCUMENT, **BIG, plugin=host.read_with_plugins)
        assert (read.kind, read.text) == ("Special documents", "plugin read b.docx")


def test_a_plugin_reader_that_cant_read_a_file_says_why_and_one_that_crashes_is_contained(plugin, tmp_path):
    from engine.files import add_file
    from engine.plugin_api import StoreError
    from engine.plugin_api.testing import plugin_workspace

    with plugin_workspace(plugin, root=tmp_path) as ws:
        locked = add_file(ws.store, ws.cfg, b"LOCKED", name="l.docx", media_type=DOCUMENT).id
        with pytest.raises(StoreError, match="l.docx can't be read: the file is locked"):
            ws.view().file_text(locked)
        with pytest.raises(ExtractError) as failed:
            ws.store.plugins.read_with_plugins(DOCUMENT, b"LOCKED", "l.docx")
        assert failed.value.kind == "Special documents"
        crashed = add_file(ws.store, ws.cfg, b"CRASH" + fixtures.document(), name="c.docx", media_type=DOCUMENT).id
        assert fixtures.BODY in ws.view().file_text(crashed)  # the crash is contained and the core reads the file
        assert "extractor p21/documents failed: broken" in ws.store.plugins.status["p21"].notes[-1]
        assert ws.store.plugins.active("p21")


def test_a_file_the_core_reads_is_read_for_a_plugin_packet(tmp_path):
    from engine.files import add_file

    ws, cfg, store = make(tmp_path, [])
    try:
        record = add_file(store, cfg, fixtures.spreadsheet(), name="costs.xlsx", media_type=SPREADSHEET)
        from engine.plugin_api import ReadView

        view = store.plugins._with_files(ReadView(store.read(), "p21"))
        assert fixtures.CELL in view.file_text(record.id)
        with pytest.raises(Exception, match="there is no file"):
            view.file_text("F-404")
    finally:
        store.close()


# ---- what arrives with an item ---------------------------------------------------------------------------------------


def test_a_mails_attachments_are_files_for_the_core_to_read():
    from engine.connectors.mailbox import message_item

    mail = EmailMessage()
    mail["Message-ID"] = "<one@example.com>"
    mail["From"] = "A Sender <sender@example.com>"
    mail["Subject"] = "Plan attached"
    mail.set_content("Here is the plan.")
    mail.add_attachment(
        fixtures.document(), maintype="application", subtype=DOCUMENT.split("/")[1], filename="plan.docx"
    )
    mail.add_attachment(b"%PDF", maintype="application", subtype="pdf", filename="plan.pdf")
    item = message_item(mail.as_bytes())
    assert [(f.name, f.media_type) for f in item.files] == [("plan.docx", DOCUMENT), ("plan.pdf", PDF)]
    assert item.files[0].data == fixtures.document() and "Attached" not in item.text


def test_a_mail_attachments_text_is_in_the_packet_as_outside_content(tmp_path):
    from engine import packet
    from engine.watch import refresh

    ws, cfg, store = make(tmp_path, [mail_source([attached("plan.docx", DOCUMENT, fixtures.document())])])
    try:
        result = refresh(ws, store, cfg, "mail", NOW)
        text = handed_text(ws, store, result.new[0])
        assert f"Attached file: plan.docx\n{fixtures.TITLE}" in text and "End of attached file: plan.docx" in text
        built = packet.build(ws, store, cfg, result.new[0], NOW.date())
        outside = built.task.request.split("<untrusted", 1)[1].split("</untrusted>", 1)[0]
        assert fixtures.BODY in outside and fixtures.COMMENT in outside
        assert fixtures.BODY not in built.task.stable
        assert health.problems(ws) == []
    finally:
        store.close()


def set_files(ws, **values):
    """Change the files limits in the workspace's settings and read them again."""
    path = ws.config_dir / "storage.yaml"
    storage = yaml.safe_load(path.read_text(encoding="utf-8"))
    storage["files"].update(values)
    path.write_text(yaml.safe_dump(storage), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    return cfg, Store(ws.db_path, cfg=cfg)


def test_the_text_of_an_attachment_is_cut_to_the_configured_size_with_a_mark(tmp_path):
    from engine.watch import refresh

    body = "The long plan goes on. " * 400
    ws, cfg, store = make(tmp_path, [mail_source([attached("long.docx", DOCUMENT, fixtures.document(body=body))])])
    store.close()
    cfg, store = set_files(ws, read_max_chars=1000)
    try:
        result = refresh(ws, store, cfg, "mail", NOW)
        text = handed_text(ws, store, result.new[0])
        assert text.count(CUT_MARK) == 1 and len(text) < 1000 + 300  # the item's own words and the mark come on top
        assert "End of attached file: long.docx" in text
    finally:
        store.close()


def test_a_change_in_an_attachment_is_a_change_in_the_item(tmp_path):
    from engine.watch import refresh

    ws, cfg, store = make(tmp_path, [mail_source([attached("plan.docx", DOCUMENT, fixtures.document())])])
    try:
        refresh(ws, store, cfg, "mail", NOW)
        store.close()
        source = mail_source([attached("plan.docx", DOCUMENT, fixtures.document(body="The new plan is in."))])
        (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump({"version": 1, "sources": [source]}), encoding="utf-8")
        cfg = load_config(ws.config_dir, env={})
        store = Store(ws.db_path, cfg=cfg)
        again = refresh(ws, store, cfg, "mail", NOW.replace(hour=10))
        assert len(again.changed) == 1 and "+The new plan is in." in handed_text(ws, store, again.changed[0])
    finally:
        store.close()


def test_a_watched_document_in_a_folder_is_read_by_the_core(tmp_path):
    from engine.watch import refresh

    folder = tmp_path / "shared"
    folder.mkdir()
    ws, cfg, store = make(
        tmp_path,
        [
            {
                "id": "shared",
                "connector": "folder",
                "label": "Shared",
                "first_run": "all",
                "settings": {"path": str(folder), "patterns": ["*.docx", "*.pdf", "*.md"]},
            }
        ],
    )
    try:
        (folder / "plan.docx").write_bytes(fixtures.document())
        (folder / "plan.pdf").write_bytes(fixtures.pdf())
        (folder / "note.md").write_text("A plain note", encoding="utf-8")
        result = refresh(ws, store, cfg, "shared", NOW)
        texts = [handed_text(ws, store, r) for r in result.new]
        assert len(texts) == 3
        assert any(fixtures.BODY in t for t in texts) and any(f"Page 1:\n{fixtures.TITLE}" in t for t in texts)
        assert any("A plain note" in t and "Attached file" not in t for t in texts)
    finally:
        store.close()


# ---- what nothing reads, and what fails -----------------------------------------------------------------------------


def questions(store):
    return [
        q for q in store.read().list("question") if (q.data.get("resolves") or {}).get("kind") == "unread_file_kind"
    ]


def test_a_type_nothing_reads_is_named_in_its_item_and_never_asked_about(tmp_path):
    """The person's path: "Files like … can't be read yet" sat among the questions with nothing to answer."""
    from engine.watch import refresh

    first = [attached("a.zip", "application/zip", b"PK"), attached("b.zip", "application/zip", b"PK")]
    ws, cfg, store = make(tmp_path, [mail_source(first)])
    try:
        assert cfg.workspace.user.person, "the demo workspace names the person"
        result = refresh(ws, store, cfg, "mail", NOW)
        assert "Attached file: a.zip (not read: files of this kind can't be read yet)" in handed_text(
            ws, store, result.new[0]
        )
        assert questions(store) == []
        store.close()
        more = {
            "key": "m2",
            "title": "Another",
            "text": "More.",
            "files": [attached("c.zip", "application/zip", b"PK")],
        }
        source = mail_source(first)
        source["settings"]["items"].append(more)
        (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump({"version": 1, "sources": [source]}), encoding="utf-8")
        cfg = load_config(ws.config_dir, env={})
        store = Store(ws.db_path, cfg=cfg)
        refresh(ws, store, cfg, "mail", NOW.replace(hour=10))
        assert questions(store) == []
        assert health.problems(ws) == []  # an unsupported type isn't a reader that stopped working
    finally:
        store.close()


def reading_lines(ws, store, cfg):
    from engine.today_queue import queue

    return [line for line in queue(ws, store, cfg, NOW) if line.kind == "extractor"]


def unread_mail(*names, data=None, sender="Orla Finch <orla@finch.example.com>"):
    """A made-up mail with a file for each name, none of which has any words in it."""
    source = mail_source([attached(n, DOCUMENT, data or EMPTY_DOCUMENT + n.encode()) for n in names])
    source["settings"]["items"][0]["message"] = {"sender": sender}
    return source


def test_a_file_with_no_text_is_named_with_its_reason_and_its_reader_is_not_blamed(tmp_path):
    """The person's path: one scanned receipt came by mail, and Today said reading that kind of file wasn't working."""
    from engine.watch import refresh

    ws, cfg, store = make(tmp_path, [unread_mail("receipt.docx")])
    try:
        before = len(store.read().list("question"))
        result = refresh(ws, store, cfg, "mail", NOW)
        assert "Attached file: receipt.docx (not read: the document has no text in it)" in handed_text(
            ws, store, result.new[0]
        )
        assert len(store.read().list("question")) == before
        assert health.problems(ws) == []
        (line,) = reading_lines(ws, store, cfg)
        (kept,) = store.read().list("file")
        assert (line.subject, line.text, line.file) == ("receipt.docx", "the document has no text in it", kept.id)
        assert line.group == "risk" and line.file_kind == "document"
        # A file of that kind that reads well says nothing about this one, which still can't be read.
        health.note_read(ws, "document", None)
        assert len(reading_lines(ws, store, cfg)) == 1
    finally:
        store.close()


def test_a_file_put_away_stays_away_when_its_mail_is_read_again_and_comes_back_with_undo(tmp_path):
    from fastapi.testclient import TestClient

    from api.app import create_app
    from engine.watch import refresh

    source = unread_mail("receipt.docx")
    ws, cfg, store = make(tmp_path, [source])
    refresh(ws, store, cfg, "mail", NOW)
    store.close()
    app = create_app(ws, cfg, "t", start_worker=False)
    api = cfg.server.base_path.rstrip("/") + "/api"
    with TestClient(app, headers={"Authorization": "Bearer t"}) as c:

        def lines():
            return [line for line in c.get(f"{api}/today/queue").json() if line["kind"] == "extractor"]

        (line,) = lines()
        assert c.post(f"{api}/files/unread/put-away", json={"files": line["unread"]}).status_code == 200
        assert lines() == []
        source["settings"]["items"][0]["text"] = "See the plan, as I said."
        (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump({"version": 1, "sources": [source]}), encoding="utf-8")
        again = refresh(ws, app.state.store, load_config(ws.config_dir, env={}), "mail", NOW.replace(hour=10))
        assert again.changed and lines() == []
        assert c.post(f"{api}/files/unread/put-back", json={"files": line["unread"]}).status_code == 200
        assert [found["subject"] for found in lines()] == ["receipt.docx"]


def test_many_unread_files_are_three_lines_and_one_that_says_how_many_more(tmp_path):
    from engine.watch import refresh

    names = [f"receipt-{n}.docx" for n in range(12)]
    ws, cfg, store = make(tmp_path, [unread_mail(*names)])
    try:
        refresh(ws, store, cfg, "mail", NOW)
        *named, more = reading_lines(ws, store, cfg)
        assert len(named) == 3 and all(line.subject in names and len(line.unread) == 1 for line in named)
        assert more.subject is None and more.count == 9 and len(more.unread) == 9
        health.put_away(ws, more.unread)
        assert len(reading_lines(ws, store, cfg)) == 3
    finally:
        store.close()


def test_a_file_that_was_forgotten_or_removed_has_no_line_and_leaves_no_name(tmp_path):
    from engine.files import forget_file
    from engine.watch import refresh

    ws, cfg, store = make(tmp_path, [unread_mail("receipt.docx")])
    try:
        refresh(ws, store, cfg, "mail", NOW)
        (kept,) = store.read().list("file")
        assert "receipt" not in (ws.private_dir / health.STATE_FILE).read_text(encoding="utf-8")
        forget_file(ws, store, cfg, kept.id, read_version=kept.version, summary="Forget it")
        assert reading_lines(ws, store, cfg) == []
    finally:
        store.close()


def test_a_part_of_the_app_that_is_missing_is_a_fault_of_the_reader(tmp_path, monkeypatch):
    from engine import extract
    from engine.watch import refresh

    def missing(data, limit, bounds):
        raise ImportError("no such part")

    ws, cfg, store = make(tmp_path, [mail_source([attached("plan.docx", DOCUMENT, fixtures.document())])])
    readers = tuple(
        extract.Reader(r.kind, r.media_types, missing) if r.kind == "document" else r for r in extract.READERS
    )
    try:
        with monkeypatch.context() as patched:
            patched.setattr(extract, "READERS", readers)
            patched.setattr("engine.extract.attached.read_bounded", _read_in_this_process)
            refresh(ws, store, cfg, "mail", NOW)
        (line,) = reading_lines(ws, store, cfg)
        assert (line.file_kind, line.subject, line.text) == ("document", None, extract.NOT_INSTALLED)
        health.note_read(ws, "document", None)  # one that reads well ends it
        assert reading_lines(ws, store, cfg) == []
    finally:
        store.close()


def _read_in_this_process(data, name, media_type, *, seconds, memory_mb, **how):
    return read_file(data, name, media_type, **how)


def test_what_an_earlier_version_said_of_a_whole_kind_because_of_one_file_is_gone(tmp_path):
    ws, _, store = make(tmp_path, [])
    store.close()
    old = {"problems": {"pdf": {"reason": "no text", "since": NOW.isoformat(), "from": "file"}}, "unsupported": []}
    ws.private_dir.mkdir(parents=True, exist_ok=True)
    (ws.private_dir / health.STATE_FILE).write_text(json.dumps(old), encoding="utf-8")
    assert health.problems(ws) == []


def test_a_file_inside_a_saved_mail_is_named_until_it_is_put_away_or_a_person_is_forgotten(tmp_path):
    """Its mail was handed in, so there is no copy of its own to open; the name goes with any forgetting."""
    from engine.handed_file import read_whole

    ws, cfg, store = make(tmp_path, [])
    mail = EmailMessage()
    mail["From"] = "Orla Finch <orla@finch.example.com>"
    mail["Subject"] = "The receipt"
    mail.set_content("Here it is.")
    mail.add_attachment(EMPTY_DOCUMENT, maintype="application", subtype=DOCUMENT.split("/")[1], filename="receipt.docx")
    try:
        read_whole(ws, store, cfg, mail.as_bytes(), "the-receipt.eml", "message/rfc822")
        (line,) = reading_lines(ws, store, cfg)
        assert (line.subject, line.file) == ("receipt.docx", None)
        health.forget_names(ws)
        assert reading_lines(ws, store, cfg) == []
    finally:
        store.close()


def test_a_file_over_the_size_limit_is_named_as_not_read_without_blaming_a_reader(tmp_path):
    from engine.watch import refresh

    ws, cfg, store = make(tmp_path, [mail_source([attached("big.docx", DOCUMENT, fixtures.document())])])
    store.close()
    cfg, store = set_files(ws, read_max_mb=0.00001)
    try:
        result = refresh(ws, store, cfg, "mail", NOW)
        assert "Attached file: big.docx (not read: it is larger than" in handed_text(ws, store, result.new[0])
        assert health.problems(ws) == []
    finally:
        store.close()


# ---- the readers check themselves at startup ------------------------------------------------------------------------


def test_a_failing_reader_is_a_line_on_today_and_the_line_goes_when_it_works(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from api.app import create_app

    ws, cfg, store = make(tmp_path, [])
    store.close()
    app = create_app(ws, cfg, "t", start_worker=False)
    c = TestClient(app)
    c.headers["Authorization"] = "Bearer t"
    api = cfg.server.base_path.rstrip("/") + "/api"

    def reading_lines():
        return [line for line in c.get(f"{api}/today/queue").json() if line["kind"] == "extractor"]

    app.state.worker.check_readers()
    assert reading_lines() == []  # every reader reads its own tiny file
    media_type, _build, phrases = fixtures.CHECKS["pdf"]
    monkeypatch.setitem(fixtures.CHECKS, "pdf", (media_type, lambda: b"%PDF-1.4 not a file", phrases))
    app.state.worker.check_readers()
    (line,) = reading_lines()
    assert line["file_kind"] == "pdf" and line["group"] == "risk"
    assert line["text"].startswith("its own check file didn't read:")
    monkeypatch.setitem(fixtures.CHECKS, "pdf", (media_type, fixtures.pdf, phrases))
    app.state.worker.check_readers()
    assert reading_lines() == []


def test_the_worker_checks_the_readers_when_it_starts(tmp_path, monkeypatch):
    from api.app import create_app

    ws, cfg, store = make(tmp_path, [])
    store.close()
    app = create_app(ws, cfg, "t", start_worker=False)
    called = []
    monkeypatch.setattr(app.state.worker, "_loop", lambda: None)
    monkeypatch.setattr(app.state.worker, "_backup_loop", lambda: None)
    monkeypatch.setattr(app.state.worker, "_sync_loop", lambda: None)
    monkeypatch.setattr(app.state.worker, "_jobs_loop", lambda: None)
    monkeypatch.setattr(app.state.worker, "check_readers", lambda: called.append(True))
    app.state.worker.start()
    app.state.worker.stop()
    assert called == [True]


# ---- crossed-out text keeps its meaning (S-0015) ------------------------------------------------------------

# ---- crossed-out text keeps its meaning (S-0015) ------------------------------------------------------------


def test_struck_text_and_tracked_deletions_in_a_document_are_read_as_crossed_out_never_as_current():
    w = f'xmlns:w="{fixtures.WORD}"'
    body = (
        "<w:p><w:r><w:t xml:space='preserve'>Proofs ship on </w:t></w:r>"
        "<w:r><w:rPr><w:strike/></w:rPr><w:t>the fifth</w:t></w:r>"
        "<w:r><w:t xml:space='preserve'> the twelfth.</w:t></w:r></w:p>"
        "<w:p><w:r><w:t xml:space='preserve'>Send to </w:t></w:r>"
        "<w:del w:id='1' w:author='A'><w:r><w:delText>the printer</w:delText></w:r></w:del>"
        "<w:ins w:id='2' w:author='A'><w:r><w:t>the editor</w:t></w:r></w:ins></w:p>"
        "<w:p><w:r><w:rPr><w:strike w:val='0'/></w:rPr><w:t>Kept as written.</w:t></w:r></w:p>"
    )
    data = fixtures.zipped({"word/document.xml": f"<w:document {w}><w:body>{body}</w:body></w:document>"})
    lines = read_file(data, "a.docx", DOCUMENT, **BIG).text.splitlines()
    assert lines == [
        "Proofs ship on [crossed out: the fifth] the twelfth.",
        "Send to [crossed out: the printer]the editor",
        "Kept as written.",
    ]


def test_struck_text_in_markup_is_read_as_crossed_out_and_other_text_is_untouched():
    from engine.html_text import to_text

    page = (
        "<p>Meet <s>Monday</s> <del>at noon</del> on <span style='color:red; text-decoration: line-through'>"
        "Tuesday <b>morning</b></span> in the <strike>big</strike> small room.</p>"
    )
    assert to_text(page) == (
        "Meet [crossed out: Monday] [crossed out: at noon] on [crossed out: Tuesday morning] in the "
        "[crossed out: big] small room."
    )
    assert to_text("<p>No <b>strike</b> here. <span>plain</span></p>") == "No strike here. plain"


# ---- a file that came by mail is kept as a file ------------------------------------------------------------------


def kept_files(store):
    return list(store.read().list("file"))


def test_a_mail_attachment_is_kept_as_an_untrusted_file_at_the_sources_level_recording_the_sender(tmp_path):
    from engine.watch import data_level_of, refresh
    from tests.conftest import fixture_records

    sender = fixture_records(DEMO_B, "person")[1]
    source = mail_source([attached("plan.docx", DOCUMENT, fixtures.document())])
    # From the sender's own known address: a name alone, from an address they don't use, is asked about instead.
    address = sender["how_to_reach"]["email"]
    source["settings"]["items"][0]["message"]["sender"] = f"{sender['full_name']} <{address}>"
    ws, cfg, store = make(tmp_path, [source])
    try:
        refresh(ws, store, cfg, "mail", NOW)
        (kept,) = kept_files(store)
        assert kept.data["name"] == "plan.docx" and kept.data["origin"] == "tool" and kept.data["trust"] == "untrusted"
        assert kept.data["from_person"] == sender["id"]
        assert kept.data["sensitivity"] == data_level_of(cfg, next(s for s in cfg.watch.sources if s.id == "mail"))
        # Reading the same mail again keeps nothing twice.
        refresh(ws, store, cfg, "mail", NOW)
        assert len(kept_files(store)) == 1
    finally:
        store.close()


def test_a_sender_nobody_knows_records_no_person_and_a_file_the_limits_refuse_is_named_not_lost(tmp_path):
    from engine.watch import refresh

    files = [attached("plan.docx", DOCUMENT, fixtures.document()), attached("a.zip", "application/zip", b"PK")]
    ws, cfg, store = make(tmp_path, [mail_source(files)])
    try:
        result = refresh(ws, store, cfg, "mail", NOW)
        (kept,) = kept_files(store)
        assert kept.data["name"] == "plan.docx" and kept.data["from_person"] is None
        assert "Not kept as a file: a.zip (" in handed_text(ws, store, result.new[0])
    finally:
        store.close()


def test_a_small_spreadsheet_that_unzips_into_millions_of_cells_is_read_in_little_memory():
    import tracemalloc

    data = fixtures.inflated_spreadsheet(rows=3_000, empty_cells=150, strings=50_000)
    assert len(data) < 400_000  # a small attachment, as any sender could send
    tracemalloc.start()
    try:
        text = read_file(data, "big.xlsx", SPREADSHEET, **BIG).text
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert text.startswith("Sheet: Big") and "end" in text
    assert peak < 40 * 1024 * 1024, peak


def test_a_spreadsheet_of_many_sheets_of_empty_rows_stops_at_the_files_bound_and_says_it_was_cut(monkeypatch):
    from engine.extract import office

    monkeypatch.setattr(office, "MAX_FILE_ELEMENTS", 50_000)
    data = fixtures.sheets_of_empty_rows(sheets=6, rows=20_000)
    found = read_file(data, "rows.xlsx", SPREADSHEET, **BIG)
    assert found.cut
    assert "Sheet: s2" in found.text and "Sheet: s3" not in found.text


def test_a_spreadsheet_whose_parts_unzip_past_the_files_bound_stops_there(monkeypatch):
    from engine.extract import office

    monkeypatch.setattr(office, "MAX_FILE_BYTES", 4 * 1024 * 1024)
    data = fixtures.sheets_of_empty_rows(sheets=6, rows=1_000, filler=1_000)
    found = read_file(data, "rows.xlsx", SPREADSHEET, **BIG)
    assert found.cut
    assert "Sheet: s5" in found.text and "Sheet: s6" not in found.text


def test_a_document_part_with_too_many_elements_is_refused_not_read():
    with pytest.raises(ExtractError, match="too large"):
        read_file(fixtures.crowded_document(1_100_000), "big.docx", DOCUMENT, **BIG)


# ---- the office reader's bounds (code review 2) ---------------------------------------------------------------

_OOXML = "http" + "://schemas.openxmlformats.org/"
_SHEET_NS = f'xmlns="{_OOXML}spreadsheetml/2006/main"'
_REL_NS = _OOXML + "officeDocument/2006/relationships"


def _office_zip(parts, method=None):
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, body in parts.items():
            data = body if isinstance(body, bytes) else ('<?xml version="1.0" encoding="UTF-8"?>' + body).encode()
            archive.writestr(
                zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0)), data, method or zipfile.ZIP_DEFLATED
            )
    return buffer.getvalue()


def _workbook(sheet_xml, shared_xml=None, **extra):
    parts = {
        "xl/workbook.xml": (
            f'<workbook {_SHEET_NS} xmlns:r="{_REL_NS}"><sheets><sheet name="S" sheetId="1" r:id="rId1"/></sheets>'
            "</workbook>"
        ),
        "xl/_rels/workbook.xml.rels": (
            f'<Relationships xmlns="{_OOXML}package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{_REL_NS}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'
        ),
        "xl/worksheets/sheet1.xml": sheet_xml,
    }
    if shared_xml is not None:
        parts["xl/sharedStrings.xml"] = shared_xml
    return _office_zip(parts, **extra)


def _timed(data, name, kind, limit=5000):
    import time

    start = time.monotonic()
    try:
        return read_file(data, name, kind, max_chars=limit, max_bytes=10**8), time.monotonic() - start
    finally:
        pass


def test_a_row_of_many_cells_sharing_one_long_string_is_cut_in_little_memory():
    import tracemalloc

    long_text = "x" * 4_000_000
    cells = "".join(f'<c r="A{i}" t="s"><v>0</v></c>' for i in range(1, 400))
    data = _workbook(
        f'<worksheet {_SHEET_NS}><sheetData><row r="1">{cells}</row></sheetData></worksheet>',
        f"<sst {_SHEET_NS}><si><t>{long_text}</t></si></sst>",
    )
    tracemalloc.start()
    try:
        found, seconds = _timed(data, "a.xlsx", SPREADSHEET)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert found.cut and CUT_MARK in found.text
    assert peak < 150 * 1024 * 1024, peak
    assert seconds < 10


def test_a_shared_string_of_spaces_used_by_many_cells_is_stripped_once_and_reads_quickly():
    blank = " " * 7_000_000
    cells = "".join(f'<c r="A{i}" t="s"><v>0</v></c>' for i in range(1, 6001))
    data = _workbook(
        f'<worksheet {_SHEET_NS}><sheetData><row r="1">{cells}</row>'
        '<row r="2"><c r="A2" t="s"><v>1</v></c></row></sheetData></worksheet>',
        f'<sst {_SHEET_NS}><si><t xml:space="preserve">{blank}</t></si><si><t>after</t></si></sst>',
    )
    found, seconds = _timed(data, "a.xlsx", SPREADSHEET)
    assert "A2: after" in found.text
    assert seconds < 3  # 6,000 cells over a 7 MB string took minutes before the string was stripped once


def test_a_declared_document_type_is_refused_in_any_encoding():
    for encoding in ("utf-8", "utf-16"):
        body = f'<?xml version="1.0" encoding="{encoding}"?><!DOCTYPE d [<!ENTITY a "aaaa">]><d><body>&a;</body></d>'
        packed = _office_zip({"word/document.xml": body.encode(encoding)})
        with pytest.raises(ExtractError, match="isn't safe"):
            read_file(packed, "x.docx", DOCUMENT, **BIG)


def test_comments_nested_in_comments_are_not_walked_again_for_every_level():
    depth = 20_000
    nested = "<w:comment w:id='1' w:author='A'>" * depth + "<w:p/>" + "</w:comment>" * depth
    ns = _OOXML + "wordprocessingml/2006/main"
    packed = _office_zip(
        {
            "word/document.xml": (
                f'<w:document xmlns:w="{ns}"><w:body><w:p><w:r><w:t>hello</w:t></w:r></w:p></w:body></w:document>'
            ),
            "word/comments.xml": f'<w:comments xmlns:w="{ns}">{nested}</w:comments>',
        }
    )
    assert len(packed) < 5_000
    try:
        found, seconds = _timed(packed, "x.docx", DOCUMENT)
    except ExtractError as err:
        assert "too large" in str(err)  # refused for its depth, and quickly
        return
    assert "hello" in found.text
    assert seconds < 5


def test_a_table_cell_chain_nested_past_the_depth_bound_is_refused_quickly():
    import time

    ns = _OOXML + "wordprocessingml/2006/main"
    depth = 10_000
    chain = "<w:tbl><w:tr><w:tc>" * depth + "<w:p/>" + "</w:tc></w:tr></w:tbl>" * depth
    packed = _office_zip({"word/document.xml": f'<w:document xmlns:w="{ns}"><w:body>{chain}</w:body></w:document>'})
    start = time.monotonic()
    with pytest.raises(ExtractError, match="too large"):
        read_file(packed, "x.docx", DOCUMENT, **BIG)
    assert time.monotonic() - start < 3


def test_a_part_stored_with_another_zip_method_is_refused_before_it_is_opened():
    import zipfile

    sheet = (
        f'<worksheet {_SHEET_NS}><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>x</t></is></c></row>'
        "</sheetData></worksheet>"
    )
    data = _workbook(sheet, method=zipfile.ZIP_BZIP2)
    with pytest.raises(ExtractError, match="damaged"):
        read_file(data, "x.xlsx", SPREADSHEET, **BIG)


def test_an_export_with_more_shared_strings_than_the_budget_is_read_and_cut_not_refused(monkeypatch):
    from engine.extract import office

    monkeypatch.setattr(office, "MAX_FILE_ELEMENTS", 3_000)
    rows = 2_000
    strings = "".join(f"<si><t>word{n}</t></si>" for n in range(rows * 2))
    body = "".join(
        f'<row r="{n}"><c r="A{n}" t="s"><v>{2 * n - 2}</v></c><c r="B{n}" t="s"><v>{2 * n - 1}</v></c></row>'
        for n in range(1, rows + 1)
    )
    data = _workbook(
        f"<worksheet {_SHEET_NS}><sheetData>{body}</sheetData></worksheet>", f"<sst {_SHEET_NS}>{strings}</sst>"
    )
    found = read_file(data, "export.xlsx", SPREADSHEET, **BIG)
    assert found.cut and "A1: word0" in found.text


# ---- hostile office files read in a child, timed and measured (S-1698) ----------------------------------------------

_WORD_NS = _OOXML + "wordprocessingml/2006/main"

#: Reads one file in a fresh process and prints how long it took, the process's peak memory and what came back, so a
#: reader that stalls ends at the test's time limit instead of holding up the suite.
_MEASURE = """
import json, sys, time
from engine.extract import read_file
from engine.extract.core import ExtractError
if sys.platform == "win32":
    import tracemalloc
    tracemalloc.start()
data = sys.stdin.buffer.read()
start = time.monotonic()
try:
    said = read_file(data, sys.argv[1], sys.argv[2], max_chars=5000, max_bytes=10**8).text
except ExtractError as err:
    said = "not read: " + err.reason
seconds = time.monotonic() - start
if sys.platform == "win32":
    peak = tracemalloc.get_traced_memory()[1]
else:
    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)
print(json.dumps({"seconds": seconds, "peak": peak, "said": said[:200]}))
"""


def measured_read(data, name, media_type, timeout=30):
    """How long one file took to read in a child process, its peak memory in bytes, and the start of what it said."""
    import json
    import subprocess
    import sys
    from pathlib import Path

    try:
        done = subprocess.run(
            [sys.executable, "-c", _MEASURE, name, media_type],
            input=data,
            capture_output=True,
            timeout=timeout,
            cwd=Path(__file__).resolve().parents[1],
            check=True,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f"{name} was still being read after {timeout} s")
    return json.loads(done.stdout)


def long_namespace_document(uri_chars=460_000, elements=72_000):
    """A document whose root declares a namespace hundreds of thousands of characters long, then holds many small
    elements in it: tiny zipped, since the name is one character repeated."""
    uri = "urn:" + "a" * uri_chars
    body = "<w:p/>" * elements
    return _office_zip(
        {
            "word/document.xml": f'<w:document xmlns:w="{uri}"><w:body>{body}<w:p><w:r><w:t>end</w:t></w:r></w:p>'
            "</w:body></w:document>"
        }
    )


def long_namespace_sheet(uri_chars=460_000, rows=72_000):
    uri = "urn:" + "a" * uri_chars
    return _workbook(f'<x:worksheet xmlns:x="{uri}"><x:sheetData>' + "<x:row/>" * rows + "</x:sheetData></x:worksheet>")


def _nested_paragraphs(levels, text_chars):
    """Paragraphs that each sit inside a run of the one above, `levels` deep (inside the depth bound), with a long text
    at the bottom: a reader that takes every paragraph below a cell collects that text once per level."""
    return "<w:p><w:r>" * levels + f"<w:t>{'x' * text_chars}</w:t>" + "</w:r></w:p>" * levels


def nested_cell_document(levels=120, text_chars=15_000_000):
    cell = _nested_paragraphs(levels, text_chars)
    return _office_zip(
        {
            "word/document.xml": (
                f'<w:document xmlns:w="{_WORD_NS}"><w:body><w:tbl><w:tr><w:tc>{cell}</w:tc></w:tr></w:tbl>'
                "<w:p><w:r><w:t>end</w:t></w:r></w:p></w:body></w:document>"
            )
        }
    )


def nested_comment_document(levels=120, text_chars=15_000_000):
    said = _nested_paragraphs(levels, text_chars)
    return _office_zip(
        {
            "word/document.xml": (
                f'<w:document xmlns:w="{_WORD_NS}"><w:body><w:p><w:r><w:t>end</w:t></w:r></w:p></w:body></w:document>'
            ),
            "word/comments.xml": (
                f'<w:comments xmlns:w="{_WORD_NS}"><w:comment w:id="1" w:author="A">{said}</w:comment></w:comments>'
            ),
        }
    )


HOSTILE_OFFICE = {
    "a long namespace on a document's root": (long_namespace_document, "x.docx", DOCUMENT, 2_000),
    "a long namespace on a sheet's root": (long_namespace_sheet, "x.xlsx", SPREADSHEET, 3_000),
    "a cell whose paragraphs sit inside runs": (nested_cell_document, "x.docx", DOCUMENT, 20_000),
    "a comment whose paragraphs sit inside runs": (nested_comment_document, "x.docx", DOCUMENT, 20_000),
}


@pytest.mark.parametrize("case", list(HOSTILE_OFFICE))
def test_a_small_office_file_built_to_stall_reads_in_under_a_second_and_200_mb(case):
    build, name, media_type, most_bytes = HOSTILE_OFFICE[case]
    data = build()
    assert len(data) < most_bytes, len(data)  # as small as the files the audit sent
    found = measured_read(data, name, media_type)
    assert found["seconds"] < 1, found
    # What the read itself takes, over reading an ordinary file in the same way: the app's own imports differ by system.
    ordinary_type, ordinary, _ = fixtures.CHECKS["document"]
    baseline = measured_read(ordinary(), "ordinary.docx", ordinary_type)["peak"]
    assert found["peak"] - baseline < 150 * 1024 * 1024, (found, baseline)
    if "paragraphs" in case:
        assert "x" * 100 in found["said"]  # the text under the paragraphs is read once, not dropped


def test_ordinary_office_files_read_as_before_after_the_namespace_check():
    for kind in ("document", "spreadsheet", "presentation"):
        media_type, build, phrases = fixtures.CHECKS[kind]
        read = read_file(build(), "check", media_type, **BIG)
        assert all(phrase in read.text for phrase in phrases)
    # A cell's text keeps every paragraph of the cell, in order, and a cell with a table inside it keeps the inner
    # table's text too.
    inner = "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>inner</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
    cell = "<w:p><w:r><w:t>first</w:t></w:r></w:p>" + inner + "<w:p><w:r><w:t>second</w:t></w:r></w:p>"
    packed = _office_zip(
        {
            "word/document.xml": (
                f'<w:document xmlns:w="{_WORD_NS}"><w:body><w:tbl><w:tr><w:tc>{cell}</w:tc>'
                "<w:tc><w:p><w:r><w:t>12</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>"
            )
        }
    )
    assert read_file(packed, "t.docx", DOCUMENT, **BIG).text == "first inner second | 12"


def test_a_spreadsheet_whose_shared_text_is_past_the_part_limit_is_read_and_cut_when_its_text_fills_first(monkeypatch):
    """An ordinary large export whose shared text part is larger than the part limit is read and cut as soon as the text
    is full; the screen before it stops quietly at the limit and refuses nothing it hasn't read."""
    from engine.extract import office

    # The limits scaled down together: the shared text stops being kept long before the part limit, as in a real export.
    monkeypatch.setattr(office, "MAX_PART_BYTES", 200_000)
    monkeypatch.setattr(office, "MAX_SHARED_CHARS", 20_000)
    rows = 6000
    shared = f'<sst {_SHEET_NS} count="{rows}">' + "".join(
        f"<si><t>Row {i} of a long export</t></si>" for i in range(rows)
    )
    assert len(shared) > 200_000
    sheet = (
        f"<worksheet {_SHEET_NS}><sheetData>"
        + "".join(f'<row r="{i + 1}"><c r="A{i + 1}" t="s"><v>{i}</v></c></row>' for i in range(rows))
        + "</sheetData></worksheet>"
    )
    read = read_file(_workbook(sheet, shared + "</sst>"), "export.xlsx", SPREADSHEET, max_chars=1000, max_bytes=10**8)
    assert "Row 0 of a long export" in read.text and read.cut


# ---- a broken file is the file's fault, never the app's --------------------------------------------------------------


def _damaged_copies(whole: bytes, seed: int, count: int):
    """Copies of a file with a little of it changed: bytes written over, flipped, blanked, put in, taken out or cut
    off, half of them inside one part after unzipping, where the archive itself stays whole."""
    rng = random.Random(seed)

    def damage(data: bytes) -> bytes:
        out = bytearray(data)
        at = rng.randrange(len(out))
        how = rng.randrange(6)
        if how == 0:
            for _ in range(rng.randint(1, 8)):
                out[rng.randrange(len(out))] = rng.randrange(256)
        elif how == 1:
            out[at] ^= 1 << rng.randrange(8)
        elif how == 2:
            size = rng.randint(1, 200)
            out[at : at + size] = bytes(size)
        elif how == 3:
            out[at:at] = rng.randbytes(rng.randint(1, 100))
        elif how == 4:
            del out[at : at + rng.randint(1, 100)]
        else:
            del out[max(1, at) :]
        return bytes(out)

    odd = [b"", b"-1", b"9" * 5000, b"x", b"/", b"../..", "²".encode()]
    with zipfile.ZipFile(io.BytesIO(whole)) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    for number in range(count):
        if number % 2 == 0:
            yield damage(whole)
            continue
        hit = rng.choice(list(parts))
        changed = (
            damage(parts[hit])
            if number % 4 == 1
            else re.sub(
                rb'"[^"]*"',
                lambda found: b'"' + rng.choice(odd) + b'"' if rng.random() < 0.3 else found[0],
                parts[hit],
            )
        )
        yield fixtures.zipped({name: changed if name == hit else data for name, data in parts.items()})


@pytest.mark.parametrize(
    ("media_type", "build"),
    [(DOCUMENT, fixtures.document), (SPREADSHEET, fixtures.spreadsheet), (PRESENTATION, fixtures.presentation)],
)
def test_a_damaged_office_file_is_never_blamed_on_the_app(media_type, build):
    refused = 0
    for data in _damaged_copies(build(by="Quillon Marsh"), seed=1928, count=600):
        try:
            read_file(data, "check", media_type, **BIG)
        except ExtractError as err:
            assert err.reason != COULDNT_READ and err.place is None, err.place
            refused += 1
    assert refused > 200  # most copies were broken enough to be refused, so the check above had something to say


def test_a_document_that_names_an_encoding_nobody_knows_is_damaged():
    packed = fixtures.zipped({"word/document.xml": '<?xml version="1.0" encoding="no-such"?><document/>'})
    with pytest.raises(ExtractError, match="a part of the file is damaged"):
        read_file(packed, "x.docx", DOCUMENT, **BIG)
