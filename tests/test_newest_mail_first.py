"""New mail is read the newest first, in reads that follow each other at once until none waits, and never skips a
message (S-1561); a mailbox told to take none of the old mail still reads what comes after (S-1579); a read of older
mail that ran out of its own time carries on at once, where it stopped (S-1560); a server that drops or limits a
connection isn't one that refused the sign-in (S-1580); and one message in two mailboxes is worked once (S-1558).
Every server is a stand-in and time is passed in, never waited for."""

from __future__ import annotations

import imaplib
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
import yaml

from engine import acquisition, connectors, reading_lane, source_intake
from engine.connectors import ConnectorContext, ConnectorError, ReadTimeUp
from engine.connectors import mailbox as mb
from engine.connectors.mailbox import MailboxSettings, header_item, message_item, read_headers, read_mailbox, read_older
from engine.watch import due, last_run, more_waits, refresh
from tests import dated_imap
from tests.dated_imap import DatedServer, key_of, serve, spaced
from tests.test_boundary_day import handed_in, workspace

NOW = datetime(2030, 3, 4, 9, 0, tzinfo=UTC)
BEFORE = {100: NOW - timedelta(days=1)}
MANY = spaced(101, NOW - timedelta(hours=14), 130, timedelta(minutes=5))


def settings(**more) -> MailboxSettings:
    return MailboxSettings(host=dated_imap.HOST, user=dated_imap.USER, password="env:MAIL_PASSWORD", **more)


def read_all(tmp_path, state, chosen=None, context=None, between=lambda n: None) -> tuple[list[list[str]], dict]:
    """Read until nothing waits: the keys each read handed over, and the state after the last."""
    reads: list[list[str]] = []
    for n in range(50):
        poll = read_mailbox(chosen or settings(), state, context or ConnectorContext(tmp_path))
        state = poll.state
        reads.append([i.key for i in poll.items])
        between(n)
        if not state.get("waiting"):
            return reads, state
    raise AssertionError("the reads never came to an end")


# ---- S-1561: the newest first, and every message once ---------------------------------------------------------------


def test_130_new_messages_are_read_the_newest_first_and_each_is_handed_over_once(monkeypatch, tmp_path):
    serve(monkeypatch, {**BEFORE, **MANY})
    reads, state = read_all(tmp_path, {"validity": "42", "last_uid": 100})
    assert [len(r) for r in reads] == [50, 50, 30]
    assert reads[0] == [key_of(u) for u in range(181, 231)], "the newest are in the first read, oldest of them first"
    assert Counter(k for r in reads for k in r) == Counter({key_of(u): 1 for u in MANY}), "each once, none skipped"
    assert state["last_uid"] == 230 and "waiting" not in state


def test_mail_that_comes_between_the_reads_goes_first_and_nothing_waiting_is_lost(monkeypatch, tmp_path):
    box = {**BEFORE, **MANY}
    serve(monkeypatch, box)
    later = spaced(231, NOW, 70, timedelta(minutes=1))

    def arrives(n):
        if n == 0:
            box.update(later)

    reads, _ = read_all(tmp_path, {"validity": "42", "last_uid": 100}, between=arrives)
    assert reads[1] == [key_of(u) for u in range(251, 301)], "what came meanwhile is read before what waited"
    assert Counter(k for r in reads for k in r) == Counter({key_of(u): 1 for u in [*MANY, *later]})


def test_reads_that_run_out_of_time_hand_over_every_message_once(monkeypatch, tmp_path):
    serve(monkeypatch, {**BEFORE, **MANY})
    ticks = iter(range(0, 10_000_000, 10))
    monkeypatch.setattr(mb, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    context = ConnectorContext(tmp_path, fetch_deadline_seconds=75)
    reads, _ = read_all(tmp_path, {"validity": "42", "last_uid": 100}, context=context)
    assert all(0 < len(r) < 50 for r in reads), "no read reached the most it may take"
    assert reads[0][-1] == key_of(230)
    assert Counter(k for r in reads for k in r) == Counter({key_of(u): 1 for u in MANY})


def test_a_message_deleted_while_it_waited_and_a_folder_numbered_again_end_the_waiting(monkeypatch, tmp_path):
    box = {**BEFORE, **MANY}
    serve(monkeypatch, box)
    first = read_mailbox(settings(), {"validity": "42", "last_uid": 100}, ConnectorContext(tmp_path))
    assert first.state["waiting"] == [[101, 180]]
    for uid in range(101, 181):
        del box[uid]
    assert read_mailbox(settings(), first.state, ConnectorContext(tmp_path)).state.get("waiting") is None
    again = read_mailbox(settings(), {**first.state, "validity": "41"}, ConnectorContext(tmp_path))
    assert again.state["last_uid"] == 230 and "waiting" not in again.state, "a first read, as for any new folder"


def test_a_source_with_mail_waiting_is_due_at_once_and_says_so_until_all_of_it_is_handed_in(monkeypatch, tmp_path):
    box = dict(BEFORE)
    serve(monkeypatch, box)
    ws, cfg, store = workspace(tmp_path, first_headers_days=0)
    try:
        refresh(ws, store, cfg, "box", now=NOW - timedelta(days=1))
        box.update(MANY)
        refresh(ws, store, cfg, "box", now=NOW)
        assert more_waits(last_run(store, "box")) and due(store, cfg, NOW) == ["box"], "not a whole interval later"
        assert acquisition.current(store, cfg, NOW).new_mail.more == ["Mailbox"]
        refresh(ws, store, cfg, "box", now=NOW)
        refresh(ws, store, cfg, "box", now=NOW)
        assert due(store, cfg, NOW) == [], "nothing waits: the next read is at its usual time"
        assert acquisition.current(store, cfg, NOW).new_mail.more == []
        assert {k: n for k, n in handed_in(store).items() if k != key_of(100)} == {key_of(u): 1 for u in MANY}
    finally:
        store.close()


def test_the_worker_comes_round_again_at_once_while_mail_waits_and_rests_after_a_failure(monkeypatch, tmp_path):
    from engine.worker import Events, Worker

    box = dict(BEFORE)
    serve(monkeypatch, box)
    ws, cfg, store = workspace(tmp_path, first_headers_days=0)
    try:
        refresh(ws, store, cfg, "box", now=NOW - timedelta(days=1))
        box.update(MANY)
        worker = Worker(ws, store, cfg, Events(), router_factory=lambda: None, now=lambda: NOW)
        passes = 0
        worker.run_due_watches()
        while worker._read_now.is_set():
            worker._read_now.clear()
            passes += 1
            assert passes < 10
            worker.run_due_watches()
        assert passes == 2 and not more_waits(last_run(store, "box")), "all of it, with no wait between"

        box.update(spaced(300, NOW, 60, timedelta(minutes=1)))
        later = NOW + timedelta(hours=1)
        refresh(ws, store, cfg, "box", now=later)
        DatedServer.drop_at = 309
        refresh(ws, store, cfg, "box", now=later)
        assert last_run(store, "box").data["outcome"] == "failed"
        assert due(store, cfg, later) == [], "a read that failed waits its usual time"
        refresh(ws, store, cfg, "box", now=later + timedelta(hours=1))
        assert handed_in(store)[key_of(300)] == 1, "what waited before the failure is read after it"
    finally:
        store.close()


# ---- S-1579: none of the old mail, all of the new -------------------------------------------------------------------


@pytest.mark.parametrize("held", [{}, BEFORE], ids=["an empty folder", "a folder with mail"])
def test_a_first_read_of_none_of_the_old_mail_still_reads_what_comes_after(monkeypatch, tmp_path, held):
    box = dict(held)
    serve(monkeypatch, box)
    none = settings(first_read=0)
    first = read_mailbox(none, {}, ConnectorContext(tmp_path))
    assert first.items == [] and first.state["last_uid"] == max(held, default=0)
    box.update({101: NOW, 102: NOW})
    after = read_mailbox(none, first.state, ConnectorContext(tmp_path))
    assert [i.key for i in after.items] == [key_of(101), key_of(102)]
    assert read_mailbox(none, after.state, ConnectorContext(tmp_path)).items == []


def test_a_mailbox_an_earlier_version_left_at_no_message_begins_again_and_then_reads_new_mail(monkeypatch, tmp_path):
    box = {**BEFORE, 101: NOW}
    serve(monkeypatch, box)
    begun = read_mailbox(settings(first_read=0), {"validity": "42", "last_uid": 0}, ConnectorContext(tmp_path))
    assert begun.items == [] and begun.state["last_uid"] == 101
    box[102] = NOW
    found = read_mailbox(settings(first_read=0), begun.state, ConnectorContext(tmp_path))
    assert [i.key for i in found.items] == [key_of(102)]


# ---- S-1580: a dropped or limited connection is no refusal ----------------------------------------------------------


@pytest.mark.parametrize(
    ("when", "error", "busy"),
    [
        ("login", imaplib.IMAP4.abort("socket error: EOF"), False),
        ("login", imaplib.IMAP4.error(b"[ALERT] Too many simultaneous connections. (Failure)"), True),
        ("login", imaplib.IMAP4.error(b"[LIMIT] Maximum number of connections from user+IP exceeded"), True),
        ("login", imaplib.IMAP4.abort("command: LOGIN => Too many connections"), True),
        ("greeting", imaplib.IMAP4.error("b'* BYE Too many connections'"), True),
        ("greeting", imaplib.IMAP4.abort("socket error: EOF"), False),
    ],
)
def test_a_connection_the_server_dropped_or_limits_is_an_outage_never_a_refused_sign_in(monkeypatch, when, error, busy):
    class Cut(DatedServer):
        def __init__(self, *args, **more):
            if when == "greeting":
                raise error
            super().__init__(*args, **more)

        def login(self, user, password):
            raise error

    monkeypatch.setattr(imaplib, "IMAP4_SSL", Cut)
    monkeypatch.setenv("MAIL_PASSWORD", "x")
    with pytest.raises(ConnectorError) as raised:
        mb._open(settings())
    assert raised.value.kind == "outage" and "refused" not in raised.value.detail
    if busy:
        assert raised.value.advice_key == "sources.advice.retry_later" and "busy" in raised.value.detail


def test_the_inbox_and_the_sent_folder_of_one_account_never_have_two_connections_open(monkeypatch, tmp_path):
    serve(monkeypatch, {**BEFORE, **MANY})
    ws, cfg, store = workspace(tmp_path, first_headers_days=0)
    listed = yaml.safe_load((ws.config_dir / "watch.yaml").read_text(encoding="utf-8"))
    box = listed["sources"][0]
    listed["sources"].append({**box, "id": "sent", "settings": {**box["settings"], "folder": "Sent"}})
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump(listed), encoding="utf-8")
    from engine.config import load_config
    from engine.worker import Events, Worker

    cfg = load_config(ws.config_dir, env={})
    try:
        Worker(ws, store, cfg, Events(), router_factory=lambda: None, now=lambda: NOW).run_due_watches()
        assert len(DatedServer.fetched) >= 2, "both folders were read"
        assert DatedServer.most_open == 1 and DatedServer.open_now == 0
    finally:
        store.close()


# ---- S-1560: a slice out of its own time is not an outage -----------------------------------------------------------


OLDER = spaced(1, datetime(2030, 2, 20, 8, 0, tzinfo=UTC), 12, timedelta(minutes=30))


def _clock(monkeypatch, step=10):
    ticks = iter(range(0, 10_000_000, step))
    monkeypatch.setattr(mb, "time", SimpleNamespace(monotonic=lambda: next(ticks)))


def test_an_older_read_out_of_its_time_says_where_it_got_to_and_the_next_fetches_nothing_again(monkeypatch, tmp_path):
    serve(monkeypatch, dict(OLDER))
    _clock(monkeypatch)
    since, before = date(2030, 2, 1), NOW.date()
    resume, reads = None, 0
    while True:
        context = ConnectorContext(tmp_path, fetch_deadline_seconds=45, resume=resume)
        found = read_older(settings(), since, before, 100, context)
        reads += 1
        if not isinstance(found, connectors.Poll) or found.stopped is None:
            break
        assert isinstance(found.stopped, ReadTimeUp)
        resume = found.stopped.resume
        assert reads < 20
    fetched = [u for session in DatedServer.fetched for u in session]
    assert reads > 1 and fetched == sorted(OLDER, reverse=True), "each body once, the newest first"


def test_a_header_read_out_of_its_time_carries_on_from_where_it_got_to(monkeypatch, tmp_path):
    serve(monkeypatch, dict(OLDER))
    _clock(monkeypatch)
    monkeypatch.setattr(mb, "_HEADER_BATCH", 5)
    since, before = date(2030, 2, 1), NOW.date()
    first = read_headers(settings(), since, before, 100, ConnectorContext(tmp_path, fetch_deadline_seconds=1))
    assert isinstance(first.stopped, ReadTimeUp) and [i.key for i in first.items] == [key_of(u) for u in range(8, 13)]
    rest = read_headers(settings(), since, before, 100, ConnectorContext(tmp_path, resume=first.stopped.resume))
    assert {i.key for i in (rest if isinstance(rest, list) else rest.items)} == {key_of(u) for u in range(1, 8)}


def test_a_slice_out_of_its_time_is_due_at_once_with_no_try_counted_and_the_day_is_read_to_its_end(
    monkeypatch, tmp_path
):
    # A whole day's mail that takes more than one slice's time: the read must not start the day over each time.
    serve(monkeypatch, {**OLDER, **BEFORE, 101: NOW})
    ws, cfg, store = workspace(tmp_path, first_headers_days=0)
    try:
        cfg.ai.budgets.first_go = False
        cfg.watch.sources[0].settings["first_read"] = 1
        refresh(ws, store, cfg, "box", now=NOW)
        DatedServer.fetched.clear()
        source_intake.queue_look_further_back(ws, store, cfg, "box", 14, NOW)
        _clock(monkeypatch, step=20)
        cfg.steward.fetch_deadline_minutes = 1
        slices = 0
        more = True
        while more:
            _read, more = reading_lane.run_slices(ws, store, cfg, NOW)
            slices += 1
            waiting = source_intake.older_read_waiting(store.read(), "box")
            assert waiting is None or (waiting["kind"], waiting["tries"], waiting["gave_up"]) == ("reading", 0, False)
            assert slices < 30
        assert slices > 2 and source_intake.older_read_waiting(store.read(), "box") is None, "read to its end"
        held = {s.data["key"] for s in store.read().find("snapshot", {"source": "box"})}
        assert {key_of(u) for u in OLDER} <= held
        fetched = Counter(u for session in DatedServer.fetched for u in session)
        assert all(fetched[u] == 1 for u in OLDER), "no body of it was fetched twice"
    finally:
        store.close()


# ---- S-1558: one message in two mailboxes ---------------------------------------------------------------------------


def _raw(uid: int, extra: str = "") -> bytes:
    return dated_imap.message(uid, NOW).replace(b"\r\nSubject", f"\r\n{extra}Subject".encode(), 1)


def test_a_message_and_its_header_name_themselves_and_the_messages_they_follow():
    thread = "References: <a@example.com>\r\n <b@example.com>\r\nIn-Reply-To: <b@example.com>\r\n"
    for item in (message_item(_raw(7, thread)), header_item(_raw(7, thread), seen=True)):
        assert item.message.message_id == key_of(7)
        assert item.message.references == ("<a@example.com>", "<b@example.com>")
    long = "References: " + " ".join(f"<r{n}@example.com>" for n in range(500)) + "\r\n"
    kept = message_item(_raw(7, long)).message.references
    assert len(kept) == 50 and kept[0] == "<r0@example.com>" and kept[-1] == "<r499@example.com>"


@pytest.mark.parametrize("saved_before", [False, True], ids=["now", "saved before Message-IDs were kept"])
def test_one_message_in_two_mailboxes_is_handed_in_once(monkeypatch, tmp_path, saved_before):
    box = dict(BEFORE)
    serve(monkeypatch, box)
    ws, _, store = workspace(tmp_path, first_headers_days=0)
    listed = yaml.safe_load((ws.config_dir / "watch.yaml").read_text(encoding="utf-8"))
    first = listed["sources"][0]
    listed["sources"].append({**first, "id": "other", "settings": {**first["settings"], "user": "team@example.com"}})
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump(listed), encoding="utf-8")
    from engine.config import load_config

    cfg = load_config(ws.config_dir, env={})
    try:
        for source in ("box", "other"):
            refresh(ws, store, cfg, source, now=NOW - timedelta(days=1))
        box[101] = NOW
        if saved_before:
            real = mb.message_item
            unnamed = lambda *a, **k: _without_id(real(*a, **k))  # noqa: E731
            monkeypatch.setattr(mb, "message_item", unnamed)
        refresh(ws, store, cfg, "box", now=NOW)
        if saved_before:
            monkeypatch.setattr(mb, "message_item", real)
        refresh(ws, store, cfg, "other", now=NOW)
        given = [
            (s.data.get("watched") or {}).get("source")
            for s in store.read().list("source")
            if (s.data.get("watched") or {}).get("key") == key_of(101)
        ]
        assert given == ["box"], "one message, one request"
    finally:
        store.close()


def _without_id(item):
    from dataclasses import replace

    return replace(item, message=replace(item.message, message_id=None, references=()))
