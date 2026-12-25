"""A page of older mail is the newest messages by when the server received them, never by where they are in the folder
(S-1934): a message moved back into the folder gets the newest number however old it is, and taken for new mail it would
carry the end of the next page past every day in between, with nothing said. Every message is handed over once, in
the look further back, in a read that runs out of its time and in the listing of headers."""

from __future__ import annotations

import imaplib
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from engine import mail_headers, reading_lane, source_intake
from engine.connectors import ConnectorContext, Poll, ReadTimeUp
from engine.connectors import mailbox as mb
from engine.connectors.mailbox import MailboxSettings, count_older, read_headers, read_mailbox, read_older
from engine.watch import refresh
from tests import dated_imap
from tests.dated_imap import DatedServer, key_of, serve, spaced
from tests.test_boundary_day import handed_in, workspace

NOW = datetime(2030, 3, 4, 9, 0, tzinfo=UTC)
SINCE, BEFORE = date(2030, 1, 1), NOW.date()
#: Five messages a day over sixty days, numbered as they came; then three of the oldest days are moved back in.
AS_THEY_CAME = spaced(1, datetime(2030, 1, 3, 1, 0, tzinfo=UTC), 300, timedelta(hours=4, minutes=48))
MOVED = {301: 2, 302: 6, 303: 11}
FOLDER = {u: at for u, at in AS_THEY_CAME.items() if u not in MOVED.values()} | {
    new: AS_THEY_CAME[old] for new, old in MOVED.items()
}
BY_TIME = sorted(FOLDER, key=lambda u: FOLDER[u])


def settings(**more) -> MailboxSettings:
    return MailboxSettings(host=dated_imap.HOST, user=dated_imap.USER, password="env:MAIL_PASSWORD", **more)


def clock(monkeypatch, step: int) -> None:
    ticks = iter(range(0, 100_000_000, step))
    monkeypatch.setattr(mb, "time", SimpleNamespace(monotonic=lambda: next(ticks)))


def held(store) -> set[str]:
    return {s.data["key"] for s in store.read().find("snapshot", {"source": "box"})}


def headers(store) -> list[str]:
    return [h.data["key"] for h in store.read().find("mail_header", {"source": "box"})]


@pytest.fixture
def box(monkeypatch, tmp_path):
    """A workspace whose mailbox holds the sixty days, before its first read, with pages smaller than the folder."""
    serve(monkeypatch, dict(FOLDER))
    ws, cfg, store = workspace(tmp_path, first_headers_days=0)
    cfg.ai.budgets.first_go = False
    cfg.watch.full_read_page_items = 40
    yield ws, cfg, store
    store.close()


def test_the_first_read_takes_the_newest_mail_not_an_old_message_moved_back_in(box):
    ws, cfg, store = box
    refresh(ws, store, cfg, "box", now=NOW)
    newest = BY_TIME[-20:]
    assert held(store) == {key_of(u) for u in newest} and not set(newest) & set(MOVED)
    assert source_intake.back_to_of(store.read(), "box") == FOLDER[newest[0]].date(), "the look back starts there"


@pytest.mark.parametrize("slices", ["in pages", "out of its time"])
def test_every_message_is_handed_over_once_when_old_ones_are_among_the_newest_numbers(monkeypatch, box, slices):
    ws, cfg, store = box
    refresh(ws, store, cfg, "box", now=NOW)
    DatedServer.fetched.clear()
    cfg.watch.full_read_choices = [90]
    source_intake.answer_full_read(ws, store, cfg, "box", 90, NOW)
    if slices == "out of its time":
        clock(monkeypatch, step=10)
        cfg.steward.fetch_deadline_minutes = 2  # about a dozen messages a slice
    more, count = True, 0
    while more:
        _read, more = reading_lane.run_slices(ws, store, cfg, NOW)
        count += 1
        assert count < 100
    assert count > (20 if slices == "out of its time" else 5)
    assert source_intake.older_read_waiting(store.read(), "box") is None, "read to its end"
    assert held(store) == {key_of(u) for u in FOLDER}
    assert set(handed_in(store)) == {key_of(u) for u in FOLDER} and set(handed_in(store).values()) == {1}


def test_the_listing_of_headers_holds_every_message_once_when_old_ones_are_among_the_newest_numbers(monkeypatch, box):
    ws, cfg, store = box
    monkeypatch.setattr(mb, "_HEADER_BATCH", 15)
    cfg.watch.first_headers_days = 90
    cfg.watch.first_headers_sample_items = 30
    refresh(ws, store, cfg, "box", now=NOW)
    clock(monkeypatch, step=10)
    cfg.steward.fetch_deadline_minutes = 0.25
    slices = 0
    while (waiting := mail_headers.sweep_waiting(store.read(), "box")) is not None:
        assert mail_headers.sweep_slice(ws, store, cfg, "box", datetime.fromisoformat(str(waiting["at"])))
        slices += 1
        assert slices < 100
    assert slices > 5
    listed = headers(store)
    assert len(listed) == len(set(listed)) and set(listed) | held(store) == {key_of(u) for u in FOLDER}


@pytest.mark.parametrize("minutes", [60, 0.25])
def test_messages_with_no_message_id_never_end_the_listing_of_headers_early(monkeypatch, box, minutes):
    ws, cfg, store = box
    nameless = set(BY_TIME[10:290:7])
    whole = DatedServer._text
    monkeypatch.setattr(
        DatedServer,
        "_text",
        lambda self, uid: whole(self, uid).split(b"\r\n", 1)[1] if uid in nameless else whole(self, uid),
    )
    monkeypatch.setattr(mb, "_HEADER_BATCH", 15)
    cfg.watch.first_headers_days = 90
    cfg.watch.first_headers_sample_items = 30
    refresh(ws, store, cfg, "box", now=NOW)
    clock(monkeypatch, step=10)
    cfg.steward.fetch_deadline_minutes = minutes
    slices = 0
    while (waiting := mail_headers.sweep_waiting(store.read(), "box")) is not None:
        assert mail_headers.sweep_slice(ws, store, cfg, "box", datetime.fromisoformat(str(waiting["at"])))
        slices += 1
        assert slices < 100
    listed = headers(store)
    assert len(listed) == len(set(listed))
    assert set(listed) | held(store) == {key_of(u) for u in FOLDER if u not in nameless}


def test_a_page_is_the_newest_by_time_and_a_read_out_of_time_carries_on_in_that_order(monkeypatch, tmp_path):
    serve(monkeypatch, dict(FOLDER))
    page = read_older(settings(), SINCE, BEFORE, 40, ConnectorContext(tmp_path))
    assert [i.key for i in page.items] == [key_of(u) for u in BY_TIME[-40:][::-1]]
    listed = read_headers(settings(), SINCE, BEFORE, 40, ConnectorContext(tmp_path))
    assert {i.key for i in listed} == {key_of(u) for u in BY_TIME[-40:]}

    clock(monkeypatch, step=10)
    DatedServer.fetched.clear()
    resume = None
    while True:
        context = ConnectorContext(tmp_path, fetch_deadline_seconds=500, resume=resume)
        found = read_older(settings(), SINCE, BEFORE, 1000, context)
        if found.stopped is None:
            break
        assert isinstance(found.stopped, ReadTimeUp)
        resume = found.stopped.resume
    fetched = [u for session in DatedServer.fetched for u in session]
    assert fetched == BY_TIME[::-1], "each text once, the newest first"


@pytest.mark.parametrize("hours_east", [9, -9])
def test_mail_near_midnight_is_not_lost_between_two_pages_when_the_server_is_in_another_time_zone(
    monkeypatch, tmp_path, hours_east
):
    folder = spaced(1, datetime(2030, 2, 20, 0, 0, tzinfo=UTC), 96, timedelta(hours=1))
    serve(monkeypatch, folder)
    DatedServer.hours_east = hours_east
    since, end, read = date(2030, 2, 20), date(2030, 2, 24), set()
    while True:  # as the core pages: the next page ends on the day of the oldest message of this one
        page = read_older(settings(), since, end, 30, ConnectorContext(tmp_path))
        read |= {i.key for i in page.items}
        oldest = min(datetime.fromisoformat(i.message.received).astimezone(UTC).date() for i in page.items)
        if len(page.items) < 30:
            break
        assert oldest + timedelta(days=1) < end
        end = oldest + timedelta(days=1)
    assert read == {key_of(u) for u in folder}


def test_a_server_that_gives_no_times_is_read_in_the_order_of_its_folder(monkeypatch, tmp_path):
    class Untimed(DatedServer):
        def uid(self, command, *args):
            if command == "FETCH" and args[1] == "(INTERNALDATE)":
                raise imaplib.IMAP4.error("not supported")
            return super().uid(command, *args)

    folder = spaced(1, datetime(2030, 2, 20, 0, 0, tzinfo=UTC), 50, timedelta(hours=1))
    serve(monkeypatch, folder)
    monkeypatch.setattr(imaplib, "IMAP4_SSL", Untimed)
    clock(monkeypatch, step=10)
    since, before = date(2030, 2, 20), date(2030, 2, 22)
    first = read_older(settings(), since, before, 30, ConnectorContext(tmp_path, fetch_deadline_seconds=95))
    assert isinstance(first, Poll) and isinstance(first.stopped, ReadTimeUp)
    got = [i.key for i in first.items]
    rest = read_older(settings(), since, before, 30 - len(got), ConnectorContext(tmp_path, resume=first.stopped.resume))
    assert got + [i.key for i in rest.items] == [key_of(u) for u in range(48, 18, -1)], "those days, and only those"


def test_asking_when_messages_arrived_costs_about_a_page_of_answers_never_the_whole_folder(monkeypatch, tmp_path):
    folder = spaced(1, datetime(2029, 3, 5, 0, 0, tzinfo=UTC), 10_000, timedelta(minutes=52))
    serve(monkeypatch, folder)
    assert count_older(settings(), date(2029, 3, 5), BEFORE, 20_000, ConnectorContext(tmp_path)) > 9_900
    assert DatedServer.times == [], "counting asks nothing of the messages"
    places = _page(monkeypatch, 500)
    assert len(places) == 500 and len(DatedServer.times) <= 6 and sum(DatedServer.times) < 150_000
    DatedServer.times.clear()
    assert len(_page(monkeypatch, 20_000)) > 9_900
    assert len(DatedServer.times) <= 22 and sum(DatedServer.times) < 900_000


def _page(monkeypatch, limit):
    server = DatedServer("mail.example.com", 993)
    return mb._newest_by_time(server, limit, date(2029, 3, 5), BEFORE, BEFORE)


def test_a_first_read_of_a_folder_copied_in_the_wrong_order_still_takes_the_newest_mail(monkeypatch, tmp_path):
    at = datetime(2030, 2, 1, 12, 0, tzinfo=UTC)
    serve(monkeypatch, {100 - n: at + timedelta(days=n) for n in range(30)})  # the newest message has the lowest number
    first = read_mailbox(settings(first_read=5), {}, ConnectorContext(tmp_path, now=NOW))
    assert [i.key for i in first.items] == [key_of(u) for u in range(75, 70, -1)], "handed over the oldest first"
    assert first.state["last_uid"] == 100 and "waiting" not in first.state


def test_a_first_read_out_of_time_leaves_only_the_messages_it_chose_waiting(monkeypatch, tmp_path):
    serve(monkeypatch, dict(FOLDER))
    clock(monkeypatch, step=10)
    first = read_mailbox(settings(), {}, ConnectorContext(tmp_path, now=NOW, fetch_deadline_seconds=95))
    assert first.state["waiting"] and first.capped and first.state["last_uid"] == 303
    rest = read_mailbox(settings(), first.state, ConnectorContext(tmp_path))
    keys = [i.key for i in [*first.items, *rest.items]]
    assert sorted(keys) == sorted(key_of(u) for u in BY_TIME[-20:]) and "waiting" not in rest.state
