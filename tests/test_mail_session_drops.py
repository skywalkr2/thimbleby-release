"""A mail service that closes the session part-way through a read (throttling, a restart, a laptop that slept) ends
the read as an outage: what it fetched is kept, the next read fetches the rest and an older read says the rest is still
to read (S-1546). A message the service closes the session on every time holds up no other: it is asked for last, and
set aside by name the second time (S-1935)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
import yaml

from engine.config import load_config
from engine.connectors import ConnectorContext, Poll
from engine.connectors import mailbox as mb
from engine.connectors.mailbox import MailboxSettings, read_headers, read_mailbox, read_older
from engine.storage import Store
from engine.watch import due, last_run, problem_text, refresh
from engine.workspace import init_workspace
from tests import dated_imap
from tests.conftest import DEMO_B
from tests.dated_imap import DatedServer, key_of, serve, spaced

NOW = datetime(2030, 3, 4, 9, 0, tzinfo=UTC)
THIRTY = spaced(101, NOW - timedelta(hours=6), 30, timedelta(minutes=10))


def settings(**more) -> MailboxSettings:
    return MailboxSettings(host=dated_imap.HOST, user=dated_imap.USER, password="env:MAIL_PASSWORD", **more)


def test_a_server_closing_the_session_part_way_ends_the_read_with_what_it_read_and_the_next_read_fetches_the_rest(
    monkeypatch, tmp_path
):
    serve(monkeypatch, {100: NOW - timedelta(days=1), **THIRTY}, drop_at=105)
    state = {"validity": "42", "last_uid": 100}
    dropped = read_mailbox(settings(), state, ConnectorContext(tmp_path))
    assert dropped.stopped is not None and dropped.stopped.kind == "outage", "a closed session is an outage"
    assert DatedServer.fetched[-1] == list(range(130, 105, -1)), "the newest first, up to the one it closed on"
    assert [i.key for i in dropped.items] == [key_of(u) for u in range(106, 131)], "what was read is handed over"

    again = read_mailbox(settings(), dropped.state, ConnectorContext(tmp_path))
    assert sorted(DatedServer.fetched[-1]) == [101, 102, 103, 104, 105], "only the rest, and nothing is skipped"
    assert {i.key for i in again.items} == {key_of(u) for u in range(101, 106)}
    assert again.stopped is None and dropped.unreadable == again.unreadable == [], "one drop sets no message aside"
    assert again.state == {"validity": "42", "last_uid": 130, "begun": True}, "and nothing of it is remembered"


def read_until_done(tmp_path, state, most=10, chosen=None) -> tuple[list, dict]:
    """Read again and again as the source's turns come, until a read ends with nothing left to read."""
    polls = []
    while not polls or polls[-1].stopped is not None or state.get("waiting"):
        polls.append(read_mailbox(chosen or settings(), state, ConnectorContext(tmp_path)))
        state = polls[-1].state
        assert len(polls) <= most, "the reads never came to an end"
    return polls, state


@pytest.mark.parametrize("bad", [{115}, {130}, {101}, {115, 114}, {130, 129, 101}], ids=str)
def test_messages_the_server_always_hangs_up_on_are_set_aside_by_name_and_every_other_is_read_once(
    monkeypatch, tmp_path, bad
):
    serve(monkeypatch, {100: NOW - timedelta(days=1), **THIRTY})
    DatedServer.hangs_up_on = frozenset(bad)
    polls, state = read_until_done(tmp_path, {"validity": "42", "last_uid": 100})
    handed = [i.key for p in polls for i in p.items]
    assert sorted(handed) == sorted(key_of(u) for u in THIRTY if u not in bad), "each of the others once"
    aside = [(u.key, u.reason) for p in polls for u in p.unreadable]
    assert sorted(aside) == [(f"message {u}", mb._UNREADABLE_WHY["closed"]) for u in sorted(bad)]
    assert polls[0].unreadable == [], "never after one try"
    assert state == {"validity": "42", "last_uid": 130, "begun": True}
    assert len(polls) <= 2 * len(bad), "two reads for each at most"


def test_new_mail_is_read_past_a_message_the_server_hung_up_on_before_that_message_is_tried_again(
    monkeypatch, tmp_path
):
    box = {100: NOW - timedelta(days=1), 101: NOW - timedelta(hours=2), 102: NOW - timedelta(hours=1)}
    serve(monkeypatch, box)
    DatedServer.hangs_up_on = frozenset({102})
    first = read_mailbox(settings(), {"validity": "42", "last_uid": 100}, ConnectorContext(tmp_path))
    assert first.items == [] and first.stopped is not None and first.unreadable == []
    box[103] = NOW
    second = read_mailbox(settings(), first.state, ConnectorContext(tmp_path))
    assert [i.key for i in second.items] == [key_of(101), key_of(103)]
    assert [u.key for u in second.unreadable] == ["message 102"] and second.stopped is None


def test_a_first_read_cut_short_before_its_first_message_is_begun_again(monkeypatch, tmp_path):
    serve(monkeypatch, dict(THIRTY), drop_at=130)
    cut = read_mailbox(settings(), {}, ConnectorContext(tmp_path))
    assert cut.items == [] and cut.stopped is not None and "last_uid" not in cut.state
    first = read_mailbox(settings(), cut.state, ConnectorContext(tmp_path))
    assert {i.key for i in first.items} == {key_of(u) for u in range(111, 131)} and first.capped
    assert first.state == {"validity": "42", "last_uid": 130, "begun": True}


@pytest.mark.parametrize("gone", [TimeoutError("timed out"), ConnectionResetError("reset by peer")])
def test_a_server_that_stops_answering_part_way_keeps_what_was_read_as_a_closed_session_does(
    monkeypatch, tmp_path, gone
):
    class Silent(DatedServer):
        def uid(self, command, *args):
            if command == "FETCH" and args[0] == "120" and "BODY" in args[1]:
                raise gone
            return super().uid(command, *args)

    serve(monkeypatch, {100: NOW - timedelta(days=1), **THIRTY})
    monkeypatch.setattr(mb.imaplib, "IMAP4_SSL", Silent)
    found = read_mailbox(settings(), {"validity": "42", "last_uid": 100}, ConnectorContext(tmp_path))
    assert {i.key for i in found.items} == {key_of(u) for u in range(121, 131)}
    assert found.stopped is not None and found.state["waiting"] == [[101, 120]]


def workspace(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    (ws.config_dir / "watch.yaml").write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "sorting": "rules",
                "first_headers_days": 0,
                "sources": [
                    {
                        "id": "box",
                        "connector": "mailbox",
                        "label": "Mailbox",
                        "first_run": "baseline",
                        "settings": {"host": dated_imap.HOST, "user": dated_imap.USER, "password": "env:MAIL_PASSWORD"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    cfg = load_config(ws.config_dir, env={})
    return ws, cfg, Store(ws.db_path, cfg=cfg)


def held_keys(store) -> set[str]:
    return {s.data["key"] for s in store.read().find("snapshot", {"source": "box"})}


def test_a_dropped_read_through_the_watcher_is_an_outage_and_no_mail_of_it_is_skipped(monkeypatch, tmp_path):
    serve(monkeypatch, {100: NOW - timedelta(days=1)})
    ws, cfg, store = workspace(tmp_path)
    refresh(ws, store, cfg, "box", now=NOW)
    serve(monkeypatch, {100: NOW - timedelta(days=1), **THIRTY}, drop_at=105)

    refresh(ws, store, cfg, "box", now=NOW + timedelta(minutes=10))
    run = last_run(store, "box").data
    assert (run["outcome"], run["error_kind"]) == ("failed", "outage"), "the read says it stopped"
    assert not run.get("unreadable"), "no message is named as one that couldn't be read"
    assert held_keys(store) >= {key_of(u) for u in range(106, 131)}, "what was read before the stop is kept"
    assert due(store, cfg, NOW + timedelta(minutes=11)) == [], "it isn't read again before its turn"
    assert problem_text(store, "box"), "and the source says so"

    refresh(ws, store, cfg, "box", now=NOW + timedelta(minutes=20))
    assert {key_of(u) for u in THIRTY} <= held_keys(store), "every message of the dropped read is read on the next one"
    assert last_run(store, "box").data["outcome"] == "ok" and problem_text(store, "box") is None


def test_a_source_tells_of_the_message_the_server_always_hangs_up_on_and_goes_on_with_its_mail(monkeypatch, tmp_path):
    box = {100: NOW - timedelta(days=1)}
    serve(monkeypatch, box)
    ws, cfg, store = workspace(tmp_path)
    refresh(ws, store, cfg, "box", now=NOW)
    box[101] = NOW  # the only new message, so each of the two reads gives nothing before the server hangs up
    DatedServer.hangs_up_on = frozenset({101})
    refresh(ws, store, cfg, "box", now=NOW + timedelta(minutes=10))
    run = last_run(store, "box").data
    assert (run["outcome"], run["error_kind"]) == ("failed", "outage") and not run.get("unreadable")
    refresh(ws, store, cfg, "box", now=NOW + timedelta(minutes=20))
    run = last_run(store, "box").data
    assert run["outcome"] == "ok" and [u["key"] for u in run["unreadable"]] == ["message 101"]
    asked = [q.data for q in store.read().list("question")]
    told = [q for q in asked if (q.get("resolves") or {}).get("kind") == "watch_unreadable"]
    assert len(told) == 1 and "message 101" in told[0]["text"], "the person is told which message, and why"
    box[102] = NOW + timedelta(minutes=25)
    refresh(ws, store, cfg, "box", now=NOW + timedelta(minutes=30))
    assert key_of(102) in held_keys(store) and last_run(store, "box").data["outcome"] == "ok"


def test_read_older_keeps_what_it_fetched_and_reports_the_unread_slice_as_unfinished(monkeypatch, tmp_path):
    older = spaced(1, datetime(2030, 2, 20, 8, 0, tzinfo=UTC), 30, timedelta(hours=3))
    newest_first = sorted(older, reverse=True)
    serve(monkeypatch, older, drop_at=newest_first[4])
    found = read_older(settings(), date(2030, 2, 1), NOW.date(), 100, ConnectorContext(tmp_path))
    assert isinstance(found, Poll)
    assert {i.key for i in found.items} == {key_of(u) for u in newest_first[:4]}, "what was fetched is kept"
    assert found.stopped is not None and found.stopped.kind == "outage", "the unread slice is reported unfinished"
    assert found.unreadable == []


def test_a_header_read_whose_session_closes_keeps_what_it_read_and_says_it_stopped(monkeypatch, tmp_path):
    from engine.connectors import mailbox as mb

    monkeypatch.setattr(mb, "_HEADER_BATCH", 2)
    older = spaced(1, datetime(2030, 2, 20, 8, 0, tzinfo=UTC), 6, timedelta(hours=3))

    class Closing(DatedServer):
        asked = 0

        def uid(self, command, *args):
            if command == "FETCH" and "HEADER.FIELDS" in args[1]:
                type(self).asked += 1
                if type(self).asked == 2:
                    self.closed = True
                    raise mb.imaplib.IMAP4.abort("socket error: EOF")
            return super().uid(command, *args)

    serve(monkeypatch, older)
    monkeypatch.setattr(mb.imaplib, "IMAP4_SSL", Closing)
    found = read_headers(settings(), date(2030, 2, 1), NOW.date(), 10, ConnectorContext(tmp_path))
    assert isinstance(found, Poll) and found.stopped is not None and found.stopped.kind == "outage"
    assert [i.key for i in found.items] == [key_of(5), key_of(6)], "the newest batch, read before it closed, stays"


@pytest.mark.parametrize("fault", [MemoryError(), OSError(28, "No space left on device")], ids=["memory", "disk"])
def test_a_mail_met_while_this_computer_is_short_of_room_is_read_later_and_never_set_aside(
    monkeypatch, tmp_path, fault
):
    serve(monkeypatch, {100: NOW - timedelta(days=1), **THIRTY})
    state = {"validity": "42", "last_uid": 100}
    real = mb.message_item

    def short(raw, *args, **kwargs):
        if key_of(115).encode() in raw:
            raise fault
        return real(raw, *args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(mb, "message_item", short)
        with pytest.raises((MemoryError, mb.ConnectorError)):
            read_mailbox(settings(), state, ConnectorContext(tmp_path))
    polls, _ = read_until_done(tmp_path, state)
    assert sorted(i.key for p in polls for i in p.items) == sorted(key_of(u) for u in THIRTY), "each once"
    assert [u for p in polls for u in p.unreadable] == []
