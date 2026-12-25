"""Folders, the capture folder and feeds as a tester meets them in the first week (design 6.2): a file too large to read
is named once and never spent a run on (S-1723); a feed whose entries share a link keeps being read, and a read that
keeps crashing asks the person and waits longer (S-1725); a weekend of long feed entries is handed in as inputs each
short enough to read (S-1727); and an edited capture note hands in only what is new (S-1728), compared by its lines
(S-1906) with the version the assistant read (S-1907). A feed's entry is read once whatever its dates do (S-1905), and
every file a folder holds is read or named (S-1909). Names and hosts come from
the fixtures; nothing reaches a network."""

from __future__ import annotations

import errno
import io
import re
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import yaml

from engine import watch
from engine.config import load_config
from engine.extract import fixtures
from engine.storage import Store
from engine.watch import refresh
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

NOW = datetime(2030, 3, 4, 9, 0, tzinfo=UTC)
NEWS = yaml.safe_load((Path(__file__).parent / "fixtures" / "network" / "network.yaml").read_text(encoding="utf-8"))[
    "news_host"
]
KB = 1024


def make(tmp_path, sources, *, files=None, dispatch=None):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump({"version": 1, "sources": sources}), encoding="utf-8")
    for name, values in (("storage.yaml", {"files": files}), ("dispatch.yaml", dispatch)):
        if not values or not any(values.values()):
            continue
        path = ws.config_dir / name
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for key, value in values.items():
            data[key] = {**(data.get(key) or {}), **value} if isinstance(value, dict) else value
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC"})
    return ws, cfg, Store(ws.db_path, cfg=cfg)


def folder_source(folder, *, connector="capture", **settings):
    return {
        "id": "drop",
        "connector": connector,
        "label": "Drop box",
        "first_run": "all",
        "settings": {"path": str(folder), **settings},
    }


def asked(store, kind, source="drop"):
    return [
        q
        for q in store.read().list("question")
        if (q.data.get("resolves") or {}).get("kind") == kind and q.data["resolves"].get("source") == source
    ]


def snapshot_keys(store, source="drop"):
    return sorted(s.data["key"] for s in store.read().find("snapshot", {"source": source}) if not s.data["gone"])


def handed_text(ws, store, request_id):
    source = store.read().get("source", store.read().get("request", request_id).data["source"])
    return (ws.sources_dir / f"{source.data['content_hash']}.txt").read_text(encoding="utf-8")


def parts_of(text):
    """The parts of an update of a note, by the heading each stands under. The app's own headings all end with one
    code, so a line of the note that reads like a heading is never taken for one."""
    code = re.search(r"\[[0-9a-f]+\]", text)
    assert code, "a note handed in whole has no parts"
    found = re.split(rf"^(.+) {re.escape(code[0])}:$", text, flags=re.MULTILINE)
    return {name: body.strip().splitlines() for name, body in zip(found[1::2], found[2::2], strict=True)}


def give(store, request_id, **values):
    """Bring a request to a state, as the assistant's run would."""
    from engine.storage import WriteContext

    with store.transaction() as tx:
        current = tx.get("request", request_id)
        context = WriteContext(actor="engine", trust="trusted", op="request.update")
        tx.update("request", request_id, values, context, read_version=current.version)


def assistant_reads(store):
    for request in store.read().find("request", {"state": "queued"}):
        give(store, request.id, state="done")


def padded_document(size: int) -> bytes:
    """A real document made larger than `size` bytes by a part nobody reads, so it is a large file that reads well."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(fixtures.document())) as source, zipfile.ZipFile(out, "w") as made:
        for info in source.infolist():
            made.writestr(info, source.read(info))
        made.writestr(zipfile.ZipInfo("word/media/padding.bin"), bytes(range(256)) * (size // 256 + 1))
    return out.getvalue()


# ---- S-1723: a file too large to read is named, never silently skipped -------------------------------------------


def test_a_document_larger_than_the_plain_text_limit_dropped_in_a_capture_folder_is_read(tmp_path):
    folder = tmp_path / "drop"
    folder.mkdir()
    (folder / "contract.docx").write_bytes(padded_document(600 * KB))
    ws, cfg, store = make(tmp_path, [folder_source(folder)])
    try:
        result = refresh(ws, store, cfg, "drop", NOW)
        (request,) = result.new
        assert fixtures.BODY.split()[0] in handed_text(ws, store, request)
        assert asked(store, "watch_unreadable") == []
    finally:
        store.close()


def test_files_too_large_to_read_in_a_capture_folder_are_named_once_get_no_snapshot_and_are_taken_in_later(tmp_path):
    folder = tmp_path / "drop"
    folder.mkdir()
    (folder / "long-notes.txt").write_text("Call the dentist.\n" + "x" * (620 * KB), encoding="utf-8")
    (folder / "memo.m4a").write_bytes(b"\x00\x01fake sound" * 200)
    (folder / "contract.docx").write_bytes(padded_document(40 * KB))
    (folder / "ideas.txt").write_text("Renew the parking permit.", encoding="utf-8")
    ws, cfg, store = make(tmp_path, [folder_source(folder, max_audio_mb=0.001)], files={"read_max_mb": 0.02})
    try:
        result = refresh(ws, store, cfg, "drop", NOW)
        assert [handed_text(ws, store, r) for r in result.new] == ["Renew the parking permit."]
        run = store.read().find("watch_run", {"source": "drop"})[-1].data
        assert sorted(u["key"] for u in run["unreadable"]) == ["contract.docx", "long-notes.txt", "memo.m4a"]
        assert {u["kind"] for u in run["unreadable"]} == {"too_large"} and run["skipped"] == {"too_large": 3}
        assert snapshot_keys(store) == ["ideas.txt"], "a file that wasn't taken in is not marked seen"
        (question,) = asked(store, "watch_unreadable")
        assert all(name in question.data["text"] for name in ("contract.docx", "long-notes.txt", "memo.m4a"))
        assert "Call the dentist" not in question.data["text"], "never any of the file's own words"
        # The next read asks nothing new and still hands nothing in for them.
        again = refresh(ws, store, cfg, "drop", NOW + timedelta(hours=1))
        assert again.new == [] and again.changed == [] and len(asked(store, "watch_unreadable")) == 1
        # Made small enough, the note is taken in.
        (folder / "long-notes.txt").write_text("Call the dentist.", encoding="utf-8")
        later = refresh(ws, store, cfg, "drop", NOW + timedelta(hours=2))
        assert [handed_text(ws, store, r) for r in later.new] == ["Call the dentist."]
    finally:
        store.close()


def test_a_capture_note_that_grows_too_large_is_named_and_not_taken_as_gone(tmp_path):
    folder = tmp_path / "drop"
    folder.mkdir()
    (folder / "ideas.txt").write_text("Renew the parking permit.", encoding="utf-8")
    ws, cfg, store = make(tmp_path, [folder_source(folder, max_kb=1)])
    try:
        refresh(ws, store, cfg, "drop", NOW)
        (folder / "ideas.txt").write_text("Renew the parking permit.\n" + "y" * (2 * KB), encoding="utf-8")
        result = refresh(ws, store, cfg, "drop", NOW + timedelta(hours=1))
        assert result.new == [] and result.changed == []
        assert snapshot_keys(store) == ["ideas.txt"]
        (question,) = asked(store, "watch_unreadable")
        assert "ideas.txt" in question.data["text"]
    finally:
        store.close()


def test_a_watched_folder_never_spends_a_run_on_a_file_it_cant_read_and_a_dropped_question_isnt_asked_again(tmp_path):
    folder = tmp_path / "shared"
    folder.mkdir()
    (folder / "plan.md").write_text("Line one\n", encoding="utf-8")
    (folder / "big.txt").write_text("z" * (600 * KB), encoding="utf-8")
    ws, cfg, store = make(tmp_path, [folder_source(folder, connector="folder")])
    try:
        result = refresh(ws, store, cfg, "drop", NOW)
        texts = [handed_text(ws, store, r) for r in result.new]
        assert len(texts) == 1 and "plan.md" in texts[0]
        assert not any("not read" in t for t in texts), "no assistant run is spent on a placeholder"
        (question,) = asked(store, "watch_unreadable")
        assert "big.txt" in question.data["text"]
        with store.transaction() as tx:
            from engine.storage import WriteContext

            tx.update(
                "question",
                question.id,
                {"status": "dropped"},
                WriteContext(actor="pm", trust="trusted", op="question.drop"),
                read_version=question.version,
            )
        refresh(ws, store, cfg, "drop", NOW + timedelta(hours=1))
        assert [q.data["status"] for q in asked(store, "watch_unreadable")] == ["dropped"]
        assert snapshot_keys(store) == ["plan.md"]
    finally:
        store.close()


# ---- S-1725: a feed whose entries share a key, and a read that keeps crashing -------------------------------------


def rss(*entries: tuple[str, str, str]) -> bytes:
    """An RSS feed whose items carry no guid and all link to the same page: (title, text, date), newest first."""
    items = "".join(
        f"<item><title>{title}</title><link>https://{NEWS}/status</link><description>{text}</description>"
        f"<pubDate>{date}</pubDate></item>"
        for title, text, date in entries
    )
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>Status</title>{items}</channel></rss>'.encode()


ENTRIES = [
    ("Maintenance Tuesday", "The site is down for an hour on Tuesday.", "Tue, 05 Mar 2030 08:00:00 GMT"),
    ("Slow logins", "Logins are slow this morning.", "Mon, 04 Mar 2030 07:00:00 GMT"),
    ("All clear", "Everything works again.", "Sun, 03 Mar 2030 18:00:00 GMT"),
]


def test_entries_that_share_a_key_are_each_listed_once_and_keep_their_keys_as_new_ones_arrive():
    from engine.connectors.feed import parse

    first = parse(rss(*ENTRIES), 50)
    keys = [i.key for i in first]
    assert len(set(keys)) == 3 and all(k.startswith(f"https://{NEWS}/status#") for k in keys), (
        "no entry has the bare link"
    )
    newer = ("Back to normal", "Nothing to report.", "Wed, 06 Mar 2030 09:00:00 GMT")
    second = parse(rss(newer, *ENTRIES), 50)
    assert [i.key for i in second][1:] == keys, "an entry's key doesn't move when a newer one arrives"
    assert len({i.key for i in second}) == 4


def test_a_feed_whose_entries_share_a_link_keeps_being_read_and_hands_each_entry_in_once(tmp_path, monkeypatch):
    import engine.net

    body = {"feed": rss(*ENTRIES)}
    monkeypatch.setattr(
        engine.net, "TRANSPORT", httpx.MockTransport(lambda request: httpx.Response(200, content=body["feed"]))
    )
    source = {"id": "status", "connector": "feed", "label": "Status", "first_run": "all"}
    source["settings"] = {"url": f"https://{NEWS}/feed"}
    ws, cfg, store = make(tmp_path, [source])
    try:
        first = refresh(ws, store, cfg, "status", NOW)
        assert first.outcome == "ok" and len(first.new) == 3
        for hours in (1, 2):
            again = refresh(ws, store, cfg, "status", NOW + timedelta(hours=hours))
            assert again.outcome == "ok" and again.new == [] and again.changed == []
            read = watch.last_read(store, "status").data
            assert datetime.fromisoformat(read["started_at"]) == NOW + timedelta(hours=hours)
        body["feed"] = rss(("Back to normal", "Nothing to report.", "Wed, 06 Mar 2030 09:00:00 GMT"), *ENTRIES)
        later = refresh(ws, store, cfg, "status", NOW + timedelta(hours=3))
        assert later.outcome == "ok" and len(later.new) == 1 and later.changed == []
        runs = store.read().find("watch_run", {"source": "status"})
        assert [(r.data["outcome"], r.data["new"]) for r in runs] == [("ok", 3), ("ok", 1)]
        assert len(store.read().list("request")) == 4, "no entry is handed in twice"
        # The oldest entry drops off as a newer one arrives: no entry left is handed in again as changed.
        newest = ("Planned work", "Upkeep tonight.", "Thu, 07 Mar 2030 09:00:00 GMT")
        body["feed"] = rss(
            newest, ("Back to normal", "Nothing to report.", "Wed, 06 Mar 2030 09:00:00 GMT"), *ENTRIES[:-1]
        )
        rolled = refresh(ws, store, cfg, "status", NOW + timedelta(hours=4))
        assert rolled.outcome == "ok" and len(rolled.new) == 1 and rolled.changed == []
        assert len(store.read().list("request")) == 5, "an older entry is not handed in again when the oldest drops off"
    finally:
        store.close()


def test_a_file_that_cant_be_opened_is_named_and_a_link_to_nothing_too(tmp_path, monkeypatch):
    folder = tmp_path / "drop"
    folder.mkdir()
    for name in ("one.txt", "locked.txt"):
        (folder / name).write_text("The van is booked.", encoding="utf-8")
    (folder / "gone.txt").symlink_to(tmp_path / "nowhere.txt")
    real = Path.read_bytes

    def read_bytes(self, *args, **kwargs):
        if self.name == "locked.txt":
            raise PermissionError(errno.EACCES, "Permission denied")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    ws, cfg, store = make(tmp_path, [folder_source(folder, connector="folder")])
    try:
        result = refresh(ws, store, cfg, "drop", NOW)
        assert result.outcome in ("ok", "baseline") and len(result.new) == 1
        run = store.read().find("watch_run", {"source": "drop"})[-1].data
        assert sorted(u["key"] for u in run["unreadable"]) == ["gone.txt", "locked.txt"]
        (question,) = asked(store, "watch_unreadable")
        assert "gone.txt" in question.data["text"] and "locked.txt" in question.data["text"]
    finally:
        store.close()


@pytest.mark.parametrize("met", ["read_bytes", "stat"])
def test_a_computer_with_no_open_files_left_fails_the_read_and_names_no_file(tmp_path, monkeypatch, met):
    folder = tmp_path / "drop"
    folder.mkdir()
    (folder / "one.txt").write_text("The van is booked.", encoding="utf-8")
    ws, cfg, store = make(tmp_path, [folder_source(folder, connector="folder")])
    real = getattr(Path, met)

    def short(self, *args, **kwargs):
        if self.name == "one.txt":
            raise OSError(errno.EMFILE, "Too many open files")
        return real(self, *args, **kwargs)

    try:
        with monkeypatch.context() as patched:
            patched.setattr(Path, met, short)
            with pytest.raises(OSError, match="Too many open files"):
                refresh(ws, store, cfg, "drop", NOW)
        assert asked(store, "watch_unreadable") == []
        assert len(refresh(ws, store, cfg, "drop", NOW + timedelta(hours=1)).new) == 1, "read at the next try"
    finally:
        store.close()


def fake(items=None):
    return {"id": "s", "connector": "fake", "label": "Board", "first_run": "all", "settings": {"items": items or []}}


def test_a_core_connectors_answer_that_lists_a_key_twice_stops_the_read_before_anything_is_saved(tmp_path):
    twice = [{"key": "a", "title": "A", "text": "one"}, {"key": "a", "title": "A again", "text": "two"}]
    ws, cfg, store = make(tmp_path, [fake(twice)])
    try:
        with pytest.raises(ValueError, match="each key once"):
            refresh(ws, store, cfg, "s", NOW)
        assert store.read().find("snapshot", {"source": "s"}) == [] and store.read().list("request") == []
    finally:
        store.close()


def test_a_read_that_keeps_crashing_keeps_its_errors_type_asks_the_person_and_waits_longer(tmp_path):
    from engine.watch import due, failures_in_a_row, record_crash

    source = fake()
    source["settings"]["crash"] = True
    ws, cfg, store = make(tmp_path, [source])
    try:
        interval = timedelta(minutes=cfg.watch.mail_read_minutes)
        now = NOW
        waits = []
        for _ in range(cfg.watch.failures_before_asking):
            assert "s" in due(store, cfg, now)
            try:
                refresh(ws, store, cfg, "s", now)
            except Exception as err:  # as the worker does
                record_crash(store, "s", now, err, cfg)
            run = store.read().find("watch_run", {"source": "s"})[-1].data
            assert (run["outcome"], run["error_kind"], run["error_type"]) == ("failed", "unreadable", "RuntimeError")
            assert "stand-in" not in (run["error"] or ""), "never the error's own words"
            retry_at = datetime.fromisoformat(str(run["retry_at"]))
            waits.append(retry_at - now)
            assert "s" not in due(store, cfg, retry_at - timedelta(seconds=1))
            now = retry_at
        assert waits == [interval * 2**n for n in range(cfg.watch.failures_before_asking)]
        assert failures_in_a_row(store, "s") == cfg.watch.failures_before_asking
        (question,) = asked(store, "watch", "s")
        assert question.data["status"] == "open" and "stand-in" not in question.data["text"]
    finally:
        store.close()


def test_the_wait_after_crashes_stops_at_its_setting(tmp_path):
    from engine.watch import crash_wait

    ws, cfg, store = make(tmp_path, [fake()])
    store.close()
    assert crash_wait(cfg, 10, 1) == timedelta(minutes=10)
    assert crash_wait(cfg, 10, 40) == timedelta(hours=cfg.watch.crash_wait_max_hours)


# ---- S-1727: a burst is capped by size as well as by count ---------------------------------------------------------


def long_entries(count, size):
    return [
        {"key": f"e{n}", "title": f"Entry {n}", "text": f"Entry {n} words. " + "w " * (size // 2)} for n in range(count)
    ]


def test_several_long_feed_entries_at_once_are_inputs_each_short_enough_to_read_in_one_call(tmp_path):
    ws, cfg, store = make(tmp_path, [fake(long_entries(8, 9_700))], dispatch={"max_input_chars": 40_000})
    try:
        result = refresh(ws, store, cfg, "s", NOW)
        texts = [handed_text(ws, store, r) for r in result.new]
        assert len(texts) > 1
        assert all(len(t) <= cfg.dispatch.max_input_chars for t in texts)
        joined = "\n".join(texts)
        assert all(f"Entry {n} words." in joined for n in range(8)), "every entry is handed in"
        assert sum(t.count("Entry ") for t in texts) >= 8
        assert len(store.read().find("snapshot", {"source": "s"})) == 8
        assert refresh(ws, store, cfg, "s", NOW + timedelta(hours=1)).new == []
    finally:
        store.close()


def test_an_entry_too_long_to_share_an_input_is_handed_in_on_its_own(tmp_path):
    items = long_entries(6, 500)
    items[2]["text"] = "Entry 2 words. " + "w " * 20_000
    ws, cfg, store = make(tmp_path, [fake(items)], dispatch={"max_input_chars": 10_000})
    try:
        result = refresh(ws, store, cfg, "s", NOW)
        requests = [store.read().get("request", r) for r in result.new]
        sources = [store.read().get("source", r.data["source"]) for r in requests]
        alone = [s for s in sources if s.data["watched"]["key"] == "e2"]
        assert len(alone) == 1 and alone[0].data["title"] == "Entry 2"
        rest = [handed_text(ws, store, r.id) for r, s in zip(requests, sources, strict=True) if s not in alone]
        assert rest and all(len(t) <= cfg.dispatch.max_input_chars for t in rest)
        assert sum(t.count("Item ") for t in rest) == 5
    finally:
        store.close()


# ---- S-1728: an edited capture note hands in only what is new ------------------------------------------------------


def test_an_edited_capture_note_hands_in_only_its_new_lines_marked_as_an_update(tmp_path):
    folder = tmp_path / "drop"
    folder.mkdir()
    (folder / "inbox.md").write_text("Remember to renew the parking permit.\n", encoding="utf-8")
    ws, cfg, store = make(tmp_path, [folder_source(folder)])
    try:
        refresh(ws, store, cfg, "drop", NOW)
        assistant_reads(store)
        (folder / "inbox.md").write_text("Remember to renew the parking permit.\nCall the dentist.\n", encoding="utf-8")
        result = refresh(ws, store, cfg, "drop", NOW + timedelta(hours=1))
        (request,) = result.changed
        text = handed_text(ws, store, request)
        parts = parts_of(text)
        assert parts["Added or changed"] == ["Call the dentist."]
        assert parts["Already read"] == ["Remember to renew the parking permit."]
        assert "updates an earlier version of the same note" in text and '"inbox.md"' in text
        source = store.read().get("source", store.read().get("request", request).data["source"])
        assert source.data["trust"] == "trusted"
        # Taking a line out adds nothing to read: no run, and the next addition is compared with what is there now.
        assistant_reads(store)
        (folder / "inbox.md").write_text("Call the dentist.\n", encoding="utf-8")
        assert refresh(ws, store, cfg, "drop", NOW + timedelta(hours=2)).changed == []
        (folder / "inbox.md").write_text("Call the dentist.\nBook the car in.\n", encoding="utf-8")
        (last,) = refresh(ws, store, cfg, "drop", NOW + timedelta(hours=3)).changed
        parts = parts_of(handed_text(ws, store, last))
        assert parts["Added or changed"] == ["Book the car in."] and parts["Already read"] == ["Call the dentist."]
    finally:
        store.close()


# ---- S-1906: an edited note is compared by counting its lines --------------------------------------------------------


@pytest.fixture
def note(tmp_path):
    """A capture folder with one note and `save(words)`, which writes it and reads the folder: the request handed in,
    or None. The assistant has read what was handed in before, unless `unread` is set."""
    folder = tmp_path / "drop"
    folder.mkdir()
    ws, cfg, store = make(tmp_path, [folder_source(folder)], dispatch={"max_input_chars": 4_000})
    hours = iter(range(1000))

    def save(words, *, unread=False):
        if not unread:
            assistant_reads(store)
        (folder / "inbox.md").write_bytes(words if isinstance(words, bytes) else words.encode())
        result = refresh(ws, store, cfg, "drop", NOW + timedelta(hours=next(hours)))
        made = result.new + result.changed
        assert len(made) <= 1
        return made[0] if made else None

    save.text = lambda request: handed_text(ws, store, request)
    save.store, save.ws, save.cfg = store, ws, cfg
    yield save
    store.close()


def test_an_edit_that_adds_no_line_hands_in_nothing_and_a_line_written_twice_is_new(note):
    assert note("Buy stamps.\r\nCall the dentist.\r\nBook the car in.\r\n")
    assert note("Buy stamps.\nCall the dentist.\nBook the car in.\n") is None, "only the line endings"
    assert note("Book the car in.\n\nBuy stamps.\nCall the dentist.\n") is None, "only moved"
    assert note("\ufeffBook  the car in. \n\tBuy stamps.\nCall the dentist.") is None, "white space and a mark"
    again = note("Book the car in.\nBuy stamps.\nCall the dentist.\nBuy stamps.\n")
    assert parts_of(note.text(again))["Added or changed"] == ["Buy stamps."]


def test_a_line_added_at_the_top_of_a_note_of_repeated_lines_hands_in_that_line_only(note):
    lines = ["- [ ] water the plants", "---"] * 20
    assert note("\n".join(lines))
    request = note("\n".join(["Call the dentist.", *lines]))
    assert parts_of(note.text(request))["Added or changed"] == ["Call the dentist."]


def test_a_changed_line_is_given_with_the_wording_it_replaces(note):
    assert note("Call the dentist on Monday.\nBuy stamps.\nBook the car in.")
    parts = parts_of(note.text(note("Call the dentist on Friday.\nBuy stamps.\nBook the car in.\nPay the rent.")))
    assert parts["Added or changed"] == ["Call the dentist on Friday.", "Pay the rent."]
    assert parts["Replaced wording"] == ["- Call the dentist on Monday.", "+ Call the dentist on Friday."]
    assert parts["Already read"] == ["Buy stamps.", "Book the car in."]
    # Two lines in the place of one can't be paired, so none is.
    parts = parts_of(
        note.text(note("Call the dentist on Friday.\nBuy stamps.\nWash the car.\nSell the car.\nPay the rent."))
    )
    assert parts["Added or changed"] == ["Wash the car.", "Sell the car."] and parts["Replaced wording"] == ["none"]


def test_a_note_that_holds_the_headings_of_an_update_cant_be_taken_for_them(note):
    own = "Already read:\nThe lease.\nAdded or changed:\nThe new clause."
    assert note(own)
    text = note.text(note(f"{own}\nAlready read: the annex.\nCall the landlord."))
    parts = parts_of(text)
    assert parts["Added or changed"] == ["Already read: the annex.", "Call the landlord."]
    assert parts["Already read"] == own.splitlines()
    code = re.search(r"\[[0-9a-f]+\]", text)[0]
    # A note that holds that very code gets another one.
    assert note(own) is None
    other = note.text(note(f"{own}\nAlready read {code}:\nCall the landlord."))
    assert parts_of(other)["Added or changed"] == [f"Already read {code}:", "Call the landlord."]


def test_a_long_note_rewritten_from_top_to_bottom_is_compared_in_well_under_a_second(tmp_path):
    from engine.capture import update_text
    from engine.workspace import Workspace

    ws = Workspace(tmp_path)
    # The short note comes first: a comparison whose time grows faster than the note fails there, in a few seconds,
    # and is never let loose on the long one.
    for lines, limit in ((400, 0.2), (10_000, 1)):
        before = "\n\n".join(f"Line {n} of the first version." for n in range(lines))
        after = "\n\n".join(f"Line {n} of the second version." for n in range(lines))
        started = time.thread_time()
        text = update_text(ws, "inbox.md", before, after)
        assert time.thread_time() - started < limit
        assert f"Line {lines - 1} of the second version." in text and "Line 0 of the second version." in text


# ---- S-1907: a note is compared with the version the assistant read --------------------------------------------------


def test_a_note_cut_down_after_it_was_refused_as_too_long_is_read_whole(note):
    from engine.ai.router import Router
    from engine.dispatcher import process

    long = "Call the dentist.\nBuy stamps.\n" + "\n".join(f"Old line {n}." for n in range(500))
    refused = note(long)
    process(note.ws, note.store, note.cfg, Router(note.cfg, note.store, env={}), refused, now=NOW)
    assert note.store.read().get("request", refused).data["state"] == "needs_you"
    request = note("Call the dentist.\nBuy stamps.\n")
    assert request and note.text(request) == "Call the dentist.\nBuy stamps."
    closed = note.store.read().get("request", refused).data
    assert (closed["state"], closed["folded_into"]) == ("done", request), "what was refused no longer asks"
    assert parts_of(note.text(note("Call the dentist.\nBuy stamps.\nPay the rent.")))["Added or changed"] == [
        "Pay the rent."
    ]


def test_a_note_emptied_and_written_again_is_read_whole(note):
    assert note("Buy stamps.\nCall the dentist.")
    assert note("") is None
    request = note("Buy stamps.\n")
    assert request and note.text(request) == "Buy stamps."
    # Emptied before the assistant came to it, what it held is still read.
    assert note("\ufeff\n \n", unread=True) is None
    assert note.store.read().get("request", request).data["state"] == "queued"


def test_a_note_set_aside_before_it_was_read_goes_in_whole_at_its_next_edit(note):
    from engine.dispatcher import dismiss

    first = note("Buy stamps.")
    dismiss(note.store, first, note.store.read().get("request", first).version)
    request = note("Buy stamps.\nCall the dentist.", unread=True)
    assert note.text(request) == "Buy stamps.\nCall the dentist."
    # One read and then set aside was read all the same.
    give(note.store, request, state="review")
    give(note.store, request, state="done", dismissed=True, dismissed_from="review")
    last = note("Buy stamps.\nCall the dentist.\nPay the rent.", unread=True)
    assert parts_of(note.text(last))["Added or changed"] == ["Pay the rent."]


def test_a_note_edited_before_the_assistant_came_to_it_is_read_once_as_it_is_now(note):
    first = note("Buy stamps.")
    second = note("Buy stamps.\nCall the dentist.", unread=True)
    assert note.text(second) == "Buy stamps.\nCall the dentist."
    replaced = note.store.read().get("request", first).data
    assert (replaced["state"], replaced["folded_into"]) == ("done", second)
    # With a version read before, only what is new against that one goes in, both edits in one.
    third = note("Buy stamps.\nCall the dentist.\nPay the rent.")
    fourth = note("Buy stamps.\nCall the dentist.\nPay the rent.\nBook the car in.", unread=True)
    assert parts_of(note.text(fourth))["Added or changed"] == ["Pay the rent.", "Book the car in."]
    assert note.store.read().get("request", third).data["folded_into"] == fourth
    # A line taken out before it was read is still read: nothing the person wrote is lost.
    fifth = note("Buy stamps.\nCall the dentist.\nWash the car.", unread=True)
    assert note.store.read().get("request", fourth).data["state"] == "queued"
    assert parts_of(note.text(fifth))["Added or changed"] == ["Wash the car."]


def test_a_line_corrected_before_the_assistant_came_to_the_note_is_no_second_item(note):
    """Both versions are still to be read, the first one first, so the second gives the correction, not the note."""
    first = note("Buy stmaps.\nCall the dentist.")
    second = note("Buy stamps.\nCall the dentist.", unread=True)
    assert note.store.read().get("request", first).data["state"] == "queued"
    parts = parts_of(note.text(second))
    assert parts["Added or changed"] == ["Buy stamps."] and parts["Already read"] == ["Call the dentist."]
    assert parts["Replaced wording"] == ["- Buy stmaps.", "+ Buy stamps."]
    third = note("Buy stamps.\nCall the dentist at noon.", unread=True)
    assert parts_of(note.text(third))["Added or changed"] == ["Call the dentist at noon."]


def test_a_note_edited_while_the_assistant_reads_it_waits_for_that_reading(note):
    first = note("Buy stamps.")
    give(note.store, first, state="running")
    assert note("Buy stamps.\nCall the dentist.", unread=True) is None
    give(note.store, first, state="done")
    request = note("Buy stamps.\nCall the dentist.", unread=True)
    assert parts_of(note.text(request))["Added or changed"] == ["Call the dentist."]


def test_a_note_saved_by_the_version_before_this_one_is_compared_with_what_it_handed_in(note):
    """A snapshot from before says nothing of what was read, so the input it made is looked up."""
    from engine.storage import WriteContext

    first = note("Buy stamps.")
    (snapshot,) = note.store.read().find("snapshot", {"source": "drop"})
    context = WriteContext(actor="watcher", trust="untrusted", op="watch.read")
    with note.store.transaction() as tx:
        tx.update(
            "snapshot", snapshot.id, {"handed_in": None, "read_hash": None}, context, read_version=snapshot.version
        )
    give(note.store, first, state="failed")
    request = note("Buy stamps.\nCall the dentist.", unread=True)
    assert note.text(request) == "Buy stamps.\nCall the dentist."


# ---- S-1905: a feed's entry is read once, whatever its dates and its neighbors do -----------------------------------


def feed_of(*entries: dict[str, str]) -> bytes:
    """An RSS feed of entries given as the parts they have (title, link, guid, text, date), newest first."""
    names = {"title": "title", "link": "link", "guid": "guid", "text": "description", "date": "pubDate"}
    items = "".join(
        "<item>" + "".join(f"<{names[k]}>{v}</{names[k]}>" for k, v in entry.items()) + "</item>" for entry in entries
    )
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>N</title>{items}</channel></rss>'.encode()


@pytest.fixture
def feed(tmp_path, monkeypatch):
    """A watched feed and `read(hours, *entries)`, which has it list these entries and reads it, `hours` from the
    start: how many it handed in as new and as changed (fewer than a burst, so each is counted)."""
    import engine.net

    body = {}
    monkeypatch.setattr(
        engine.net, "TRANSPORT", httpx.MockTransport(lambda request: httpx.Response(200, content=body["feed"]))
    )
    source = {"id": "news", "connector": "feed", "label": "News", "first_run": "all"}
    source["settings"] = {"url": f"https://{NEWS}/feed"}
    ws, cfg, store = make(tmp_path, [source])

    def read(hours, *entries):
        body["feed"] = feed_of(*entries)
        result = refresh(ws, store, cfg, "news", NOW + timedelta(hours=hours))
        assert result.outcome == "ok"
        return len(result.new), len(result.changed)

    read.store, read.ws, read.cfg = store, ws, cfg
    yield read
    store.close()


def day(n: int) -> str:
    return f"0{n} Mar 2030 08:00:00 GMT"


def page(name: str) -> str:
    return f"https://{NEWS}/{name}"


def test_a_feed_that_stamps_its_entries_with_a_new_date_at_every_read_hands_each_in_once(feed):
    def listed(n):
        return (
            {"title": "Pier closed", "link": page("pier"), "text": "Closed for repairs.", "date": day(n)},
            {"title": "Slow logins", "link": page("status"), "text": "Logins are slow.", "date": day(n)},
            {"title": "All clear", "link": page("status"), "text": "Everything works.", "date": day(n)},
            {"title": "Office hours", "text": "Open until six.", "date": day(n)},
        )

    assert feed(0, *listed(1)) == (4, 0)
    assert [feed(n, *listed(n + 1)) for n in range(1, 5)] == [(0, 0)] * 4
    assert len(feed.store.read().list("request")) == 4


def test_an_entry_with_its_own_link_is_known_by_the_link_alone_and_its_edit_is_a_change():
    from engine.connectors.feed import parse

    entry = {"title": "Pier closed", "link": page("pier"), "text": "Closed for repairs.", "date": day(1)}
    assert [i.key for i in parse(feed_of(entry), 50)] == [page("pier")]
    edited = {**entry, "title": "Pier open", "text": "Open again.", "date": day(2)}
    assert [i.key for i in parse(feed_of(edited), 50)] == [page("pier")]


def test_an_edited_entry_with_its_own_link_is_a_change_and_never_new(feed):
    entry = {"title": "Pier closed", "link": page("pier"), "text": "Closed for repairs.", "date": day(1)}
    assert feed(0, entry) == (1, 0)
    assert feed(1, {**entry, "text": "Closed until Friday.", "date": day(2)}) == (0, 1)
    assert feed(2, {**entry, "text": "Closed until Friday.", "date": day(3)}) == (0, 0)


def test_no_entry_that_shares_a_link_is_read_again_as_others_arrive_and_drop_off_the_oldest_included(feed):
    first, second, third = (
        {"title": title, "link": page("status"), "text": text, "date": day(1)}
        for title, text in (("Slow logins", "Slow."), ("Upkeep", "Tuesday at nine."), ("All clear", "It works."))
    )
    assert feed(0, first) == (1, 0)
    assert feed(1, second, first) == (1, 0), "the one that was alone keeps its key when another shares its link"
    assert feed(2, third, second, first) == (1, 0)
    assert feed(3, third, second) == (0, 0), "the oldest dropped off"
    assert feed(4, second) == (0, 0), "a link that was shared stays so when one entry is left"
    assert feed(5, {**second, "text": "Moved to Wednesday."}) == (0, 1), "and its edit is still a change"
    assert feed(6, {"title": "Slow again", "link": page("status"), "text": "Very."}, second) == (1, 1)


def test_entries_whose_ids_or_titles_repeat_are_told_apart_and_stay_so(feed):
    same_id = [{"title": t, "guid": "n-1", "link": page(t), "text": f"About {t}."} for t in ("ferry", "tram")]
    same_title = [{"title": "Update", "link": page("status"), "text": t} for t in ("Looking.", "Done.")]
    assert feed(0, *same_id, *same_title) == (4, 0)
    assert feed(1, *same_id, *same_title) == (0, 0)
    assert feed(2, same_id[0], same_title[0]) == (0, 0)
    assert feed(3, *same_id, *same_title) == (0, 0)


def test_an_entry_with_only_words_is_known_by_them(feed):
    one, two = ({"title": "Notice", "text": t, "date": day(1)} for t in ("The lift is out.", "The lift works."))
    assert feed(0, one) == (1, 0)
    assert feed(1, {**two, "date": day(1)}, one) == (1, 0), "two notices of one title and one date are two"
    assert feed(2, two) == (0, 0)


def test_an_entry_saved_under_the_key_of_the_version_before_is_not_read_again(feed):
    """The earlier version kept an entry with no id under its link (or the feed's address), `#` and a mark of its
    date, so the same entry can be there several times."""
    import hashlib

    from engine.storage import WriteContext

    alone = {"title": "Pier closed", "link": page("pier"), "text": "Closed for repairs."}
    shared = [{"title": t, "link": page("status"), "text": f"About {t}."} for t in ("Slow logins", "All clear")]
    words = {"title": "Office hours", "text": "Open until six."}

    def saved(entry, base, date, text=None):
        mark = hashlib.sha256(date.encode()).hexdigest()[:10]
        text = text or entry["text"]
        digest = hashlib.sha256(text.encode()).hexdigest()
        (feed.ws.sources_dir / f"{digest}.txt").write_text(text, encoding="utf-8")
        data = {"source": "news", "key": f"{base}#{mark}", "title": entry["title"], "content_hash": digest}
        with feed.store.transaction() as tx:
            tx.create(
                "snapshot",
                {**data, "seen_at": NOW.isoformat()},
                WriteContext(actor="watcher", trust="untrusted", op="watch.read"),
            )

    feed.ws.sources_dir.mkdir(parents=True, exist_ok=True)
    for date in (day(1), day(2)):
        saved(alone, page("pier"), date)
    for entry in shared:
        saved(entry, page("status"), f"{day(1)} {entry['title']}")
    saved(words, page("feed"), day(1))

    entries = [alone, *shared, words]
    assert feed(0, *({**e, "date": day(5)} for e in entries)) == (0, 0)
    assert feed(1, *({**e, "date": day(6)} for e in entries)) == (0, 0)
    assert len(feed.store.read().find("snapshot", {"source": "news"})) == 5, "nothing is saved a second time"
    changed = {**alone, "text": "Closed until Friday.", "date": day(7)}
    assert feed(2, changed, *shared, words) == (0, 1), "its edit is a change to the one entry"
    assert feed(3, {**changed, "date": day(8)}, *shared, words) == (0, 0)
    newcomer = {"title": "Upkeep", "link": page("status"), "text": "Tuesday at nine.", "date": day(8)}
    assert feed(4, newcomer, changed, *shared, words) == (1, 0)
    assert feed(5, changed, shared[0], words) == (0, 0)


# ---- S-1909: every file a folder holds is read or named -------------------------------------------------------------


KINDS = ["capture", "folder"]


@pytest.fixture(params=KINDS)
def drop(tmp_path, request):
    """A capture folder, then an ordinary watched one, and `read(hours)`, which reads it."""
    folder = tmp_path / "drop"
    folder.mkdir()
    ws, cfg, store = make(tmp_path, [folder_source(folder, connector=request.param)])

    def read(hours=0):
        return refresh(ws, store, cfg, "drop", NOW + timedelta(hours=hours))

    read.folder, read.store, read.ws, read.cfg, read.kind = folder, store, ws, cfg, request.param
    read.named = lambda: sorted(
        u["key"] for u in store.read().find("watch_run", {"source": "drop"})[-1].data["unreadable"]
    )
    yield read
    store.close()


def drop_question(store, question):
    from engine.storage import WriteContext

    context = WriteContext(actor="pm", trust="trusted", op="question.drop")
    with store.transaction() as tx:
        tx.update("question", question.id, {"status": "dropped"}, context, read_version=question.version)


def test_every_visible_file_a_folder_doesnt_take_is_named_once_by_kind_and_hidden_ones_are_not(drop):
    for name in ("trip.jpg", "photo.HEIC", "invite.eml", "scans.zip", "old.doc", "no-ending"):
        (drop.folder / name).write_bytes(b"x")
    (drop.folder / "sub").mkdir()
    (drop.folder / "sub" / "map.png").write_bytes(b"x")
    for name in ("~$plan.docx", ".notes.txt", "desktop.ini", "Thumbs.db"):
        (drop.folder / name).write_bytes(b"x")
    (drop.folder / ".cache").mkdir()
    (drop.folder / ".cache" / "deep").mkdir()
    (drop.folder / ".cache" / "deep" / "a").mkdir()
    (drop.folder / ".cache" / "deep" / "a" / "kept.txt").write_text("Hidden.", encoding="utf-8")
    (drop.folder / "ideas.txt").write_text("Renew the parking permit.", encoding="utf-8")
    assert len(drop().new) == 1
    named = ["invite.eml", "no-ending", "old.doc", "photo.HEIC", "scans.zip", "sub/map.png", "trip.jpg"]
    assert drop.named() == named
    (question,) = asked(drop.store, "watch_unreadable")
    text = question.data["text"]
    assert all(name in text for name in named)
    assert "in the service itself" not in text
    pictures = next(line for line in text.splitlines() if "trip.jpg" in line)
    assert "photo.HEIC" in pictures and "sub/map.png" in pictures and "scans.zip" not in pictures, "one line per reason"
    again = drop(1)
    assert again.new == again.changed == [] and len(asked(drop.store, "watch_unreadable")) == 1
    assert snapshot_keys(drop.store) == ["ideas.txt"]


def test_a_sound_file_in_an_ordinary_folder_is_named_and_one_in_a_capture_folder_is_a_voice_note(drop):
    (drop.folder / "walk.m4a").write_bytes(b"\x00\x01fake sound" * 200)
    result = drop()
    if drop.kind == "capture":
        assert len(result.new) == 1 and drop.named() == []
    else:
        assert result.new == [] and drop.named() == ["walk.m4a"]


def test_a_folder_inside_a_hidden_one_is_read(tmp_path):
    folder = tmp_path / ".private" / "drop"
    folder.mkdir(parents=True)
    (folder / "ideas.txt").write_text("Renew the parking permit.", encoding="utf-8")
    ws, cfg, store = make(tmp_path, [folder_source(folder)])
    try:
        assert len(refresh(ws, store, cfg, "drop", NOW).new) == 1
    finally:
        store.close()


def test_a_folder_set_to_read_fewer_kinds_names_only_documents_it_cant_read(tmp_path):
    folder = tmp_path / "drop"
    folder.mkdir()
    for name in ("trip.jpg", "plan.txt", "old.doc"):
        (folder / name).write_text("x", encoding="utf-8")
    ws, cfg, store = make(tmp_path, [folder_source(folder, connector="folder", patterns=["*.md"])])
    try:
        refresh(ws, store, cfg, "drop", NOW)
        run = store.read().find("watch_run", {"source": "drop"})[-1].data
        assert [u["key"] for u in run["unreadable"]] == ["old.doc"]
    finally:
        store.close()


def test_a_document_that_cant_be_read_is_named_and_makes_no_input_until_it_can(drop, monkeypatch):
    from engine.extract import attached

    (drop.folder / "brief.docx").write_bytes(b"not a document at all")
    result = drop()
    assert result.new == [] and drop.named() == ["brief.docx"] and snapshot_keys(drop.store) == []
    (question,) = asked(drop.store, "watch_unreadable")
    assert "brief.docx" in question.data["text"] and "in the service itself" not in question.data["text"]
    # The same bytes are not opened again at every read, and are still named on it.
    reads = []
    real = attached.read_bounded
    monkeypatch.setattr(attached, "read_bounded", lambda *a, **k: reads.append(a[1]) or real(*a, **k))
    assert drop(1).new == [] and drop.named() == ["brief.docx"] and reads == []
    (drop.folder / "brief.docx").write_bytes(fixtures.document())
    (request,) = drop(2).new
    assert fixtures.BODY.split()[0] in handed_text(drop.ws, drop.store, request) and drop.named() == []
    # One that was read and can't be now is named, and what it said stays.
    (drop.folder / "brief.docx").write_bytes(b"broken")
    later = drop(3)
    assert later.new == later.changed == [] and drop.named() == ["brief.docx"]
    assert snapshot_keys(drop.store) == ["brief.docx"]


def test_a_document_whose_reading_stops_the_app_is_opened_once_and_never_again(drop, monkeypatch):
    from engine.extract import attached

    class AppStopped(BaseException):
        """Stands in for the app ending while it reads a file."""

    (drop.folder / "heavy.docx").write_bytes(fixtures.document())
    opened = []

    def stops(*args, **kwargs):
        opened.append(args[1])
        raise AppStopped

    monkeypatch.setattr(attached, "read_bounded", stops)
    with pytest.raises(AppStopped):
        drop()
    for hours in (1, 2, 3):
        assert drop(hours).new == [] and drop.named() == ["heavy.docx"]
    assert opened == ["heavy.docx"]


def test_an_empty_text_file_makes_no_input_and_is_read_once_it_has_words(drop):
    (drop.folder / "new.txt").write_bytes(b"\xef\xbb\xbf \n\n")
    (drop.folder / "blank.md").write_text("", encoding="utf-8")
    result = drop()
    assert result.new == [] and drop.named() == [] and snapshot_keys(drop.store) == []
    (drop.folder / "new.txt").write_text("Call the dentist.", encoding="utf-8")
    (request,) = drop(1).new
    assert "Call the dentist." in handed_text(drop.ws, drop.store, request)


def test_a_file_told_about_is_known_by_its_name_and_size(drop):
    (drop.folder / "photo.jpg").write_bytes(b"one")
    drop()
    # While the question is open, another picture of that name takes the first one's place in it.
    (drop.folder / "photo.jpg").write_bytes(b"another picture under the same name")
    drop(1)
    (question,) = asked(drop.store, "watch_unreadable")
    (item,) = question.data["resolves"]["items"]
    assert question.data["text"].count("photo.jpg") == 1 and item["size"] == len(b"another picture under the same name")


def test_a_kind_of_file_the_person_said_not_to_ask_about_isnt_asked_about_again_and_is_still_counted(drop):
    (drop.folder / "photo.jpg").write_bytes(b"one")
    drop()
    (question,) = asked(drop.store, "watch_unreadable")
    drop_question(drop.store, question)
    # The next photo, and another picture put in the first one's place, say nothing new.
    (drop.folder / "beach.png").write_bytes(b"two")
    (drop.folder / "photo.jpg").write_bytes(b"another picture under the same name")
    drop(1)
    assert [q.data["status"] for q in asked(drop.store, "watch_unreadable")] == ["dropped"]
    run = drop.store.read().find("watch_run", {"source": "drop"})[-1].data
    assert run["skipped"] == {"other": 2} and drop.named() == ["beach.png", "photo.jpg"], "the record counts them all"
    # A file that can't be read for another reason is asked about, and only that one is named.
    (drop.folder / "scans.zip").write_bytes(b"x")
    (drop.folder / "garden.jpg").write_bytes(b"x")
    drop(2)
    assert [q.data["status"] for q in asked(drop.store, "watch_unreadable")] == ["dropped", "open"]
    (question,) = [q for q in asked(drop.store, "watch_unreadable") if q.data["status"] == "open"]
    assert [i["key"] for i in question.data["resolves"]["items"]] == ["scans.zip"]
    # One nobody has answered stays, and takes in what else can't be read for its reason.
    (drop.folder / "more.zip").write_bytes(b"x")
    drop(3)
    (question,) = [q for q in asked(drop.store, "watch_unreadable") if q.data["status"] == "open"]
    assert sorted(i["key"] for i in question.data["resolves"]["items"]) == ["more.zip", "scans.zip"]


def test_dropping_the_question_in_one_folder_says_nothing_of_another(tmp_path):
    folders = [tmp_path / name for name in ("drop", "other")]
    for folder in folders:
        folder.mkdir()
    ws, cfg, store = make(tmp_path, [folder_source(folders[0]), {**folder_source(folders[1]), "id": "other"}])
    try:
        (folders[0] / "a.jpg").write_bytes(b"x")
        refresh(ws, store, cfg, "drop", NOW)
        drop_question(store, asked(store, "watch_unreadable")[0])
        (folders[1] / "b.jpg").write_bytes(b"x")
        refresh(ws, store, cfg, "other", NOW)
        assert [q.data["status"] for q in asked(store, "watch_unreadable", source="other")] == ["open"]
    finally:
        store.close()


def test_many_files_that_arent_read_make_one_question_a_person_can_read(drop):
    for n in range(300):
        (drop.folder / f"picture {n:03}.jpg").write_bytes(b"x")
    drop()
    (question,) = asked(drop.store, "watch_unreadable")
    assert "300" in question.data["title"] and len(question.data["text"]) < 4_000
    assert "picture 000.jpg" in question.data["text"] and " more" in question.data["text"]
    assert drop.store.read().find("watch_run", {"source": "drop"})[-1].data["skipped"] == {"other": 300}


@pytest.mark.parametrize("name", ["note.txt", "brief.docx"])
def test_a_file_taken_away_while_the_folder_is_read_is_only_gone(drop, monkeypatch, name):
    (drop.folder / "ideas.txt").write_text("Renew the parking permit.", encoding="utf-8")
    (drop.folder / name).write_bytes(fixtures.document() if name.endswith("docx") else b"Call the dentist.")

    def gone(real):
        def read(self, *args, **kwargs):
            if self.name == name:
                raise FileNotFoundError(errno.ENOENT, "No such file or directory")
            return real(self, *args, **kwargs)

        return read

    for method in ("read_text", "read_bytes"):
        monkeypatch.setattr(Path, method, gone(getattr(Path, method)))
    result = drop()
    assert result.outcome == "ok" and len(result.new) == 1
    assert drop.named() == [] and asked(drop.store, "watch_unreadable") == []


def test_a_link_that_leads_out_of_the_folder_is_named_and_never_followed(drop, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.txt").write_text("The alarm code.", encoding="utf-8")
    (drop.folder / "ideas.txt").write_text("Renew the parking permit.", encoding="utf-8")
    (drop.folder / "linked.txt").symlink_to(outside / "private.txt")
    (drop.folder / "linked-folder").symlink_to(outside, target_is_directory=True)
    (drop.folder / "same.txt").symlink_to(drop.folder / "ideas.txt")
    result = drop()
    texts = [handed_text(drop.ws, drop.store, r) for r in result.new]
    assert texts and not any("alarm" in t for t in texts)
    assert drop.named() == ["linked-folder", "linked.txt"]
    (question,) = asked(drop.store, "watch_unreadable")
    assert "alarm" not in question.data["text"] and "linked-folder" in question.data["text"]
    assert snapshot_keys(drop.store) == ["ideas.txt", "same.txt"], "a link inside the folder is read as before"
