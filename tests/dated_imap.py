"""A stand-in IMAP server holding a fictional mailbox of dated messages, for the tests of how mail reads end: it answers
the searches the built-in mailbox makes (all, by position, by day), the size and text fetches, and can close the
session part-way through, as a mail service does when it throttles or restarts. Nothing here reaches a network."""

from __future__ import annotations

import imaplib
import re
from datetime import date, datetime, timedelta, timezone

HOST = "mail.example.com"
USER = "reader@example.com"
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def message(uid: int, at: datetime) -> bytes:
    """A plain fictional message, its Message-ID made from its UID, dated `at`."""
    return (
        f"Message-ID: <m{uid}@mail.example.com>\r\nFrom: Sender {uid} <sender{uid}@example.com>\r\n"
        f"To: {USER}\r\nSubject: Note {uid}\r\nDate: {at.strftime('%a, %d %b %Y %H:%M:%S +0000')}\r\n\r\n"
        f"Text of note {uid}.\r\n"
    ).encode()


def key_of(uid: int) -> str:
    return f"<m{uid}@mail.example.com>"


def _day(text: str) -> date:
    day, month, year = text.split("-")
    return date(int(year), _MONTHS.index(month) + 1, int(day))


def arrived(at: datetime) -> str:
    """When a message arrived, as a fetch answer's INTERNALDATE says it, in the zone the time is given in."""
    zone = at.strftime("%z") or "+0000"
    return f'INTERNALDATE "{at.day:02d}-{_MONTHS[at.month - 1]}-{at.year} {at.strftime("%H:%M:%S")} {zone}"'


def _named(uids: str) -> list[tuple[int, int]]:
    """The ranges a fetch names its messages with."""
    pairs = [part.split(":") for part in uids.split(",")]
    return [(int(pair[0]), int(pair[-1])) for pair in pairs]


class DatedServer(imaplib.IMAP4_SSL):
    """UID -> when the message arrived (its INTERNALDATE, which searches by day go by). `dated` gives a message a Date
    header its sender wrote that differs from when it arrived (a forwarded old message, a wrong clock). A header fetch
    is answered with the headers alone. `drop_at` closes the session (`imaplib.IMAP4.abort`) when that UID's text is
    asked for, once, and `hangs_up_on` holds the UIDs it closes it on every time. `hours_east` is the server's time
    zone: its days, in a search and in the times it gives, are the ones there. `times` has the bytes of each answer to
    a question about when messages arrived. `fetched` lists the UIDs whose text each session fetched, one list per
    session, `open_now` counts the sessions open at this moment and `most_open` the most there ever were."""

    mailbox: dict[int, datetime] = {}
    dated: dict[int, datetime] = {}
    drop_at: int | None = None
    hangs_up_on: frozenset[int] = frozenset()
    hours_east = 0
    times: list[int] = []
    fetched: list[list[int]] = []
    open_now = 0
    most_open = 0

    def __init__(self, host, port, ssl_context=None, timeout=None):
        self.fetched.append([])
        self.closed = False
        DatedServer.open_now += 1
        DatedServer.most_open = max(DatedServer.most_open, DatedServer.open_now)

    def login(self, user, password):
        pass

    def select(self, folder, readonly=False):
        return "OK", [str(len(self.mailbox)).encode()]

    def response(self, name):
        return name, [b"42" if name == "UIDVALIDITY" else str(max(self.mailbox, default=0) + 1).encode()]

    def _alive(self) -> None:
        if self.closed:
            raise imaplib.IMAP4.abort("socket error: EOF")

    def uid(self, command, *args):
        self._alive()
        if command == "SEARCH":
            return "OK", [b" ".join(str(u).encode() for u in self._search(" ".join(a for a in args if a)))]
        what = args[1]
        if what == "(INTERNALDATE)":
            lines = [
                f"{n + 1} (UID {u} {self._arrived(u)})".encode()
                for n, u in enumerate(sorted(self.mailbox))
                if any(low <= u <= high for low, high in _named(args[0]))
            ]
            self.times.append(sum(len(line) + len(b"* FETCH \r\n") for line in lines))
            return "OK", lines or [None]
        uid = int(args[0].split(",")[0])
        if "HEADER.FIELDS" in what:
            return "OK", self._headers([int(u) for u in args[0].split(",")])
        if what == "(RFC822.SIZE)":
            return "OK", [f"{uid} (UID {uid} RFC822.SIZE {len(self._text(uid))})".encode()]
        if uid == type(self).drop_at or uid in self.hangs_up_on:
            type(self).drop_at = None if uid == type(self).drop_at else type(self).drop_at
            self.closed = True
            raise imaplib.IMAP4.abort("command: UID => socket error: EOF")
        self.fetched[-1].append(uid)
        opening = f"{uid} (UID {uid} {self._arrived(uid)} BODY[] {{1}}"
        return "OK", [(opening.encode(), self._text(uid)), b")"]

    def _there(self, uid: int) -> datetime:
        return self.mailbox[uid].astimezone(timezone(timedelta(hours=self.hours_east)))

    def _arrived(self, uid: int) -> str:
        return arrived(self._there(uid))

    def _text(self, uid: int) -> bytes:
        return message(uid, self.dated.get(uid, self.mailbox[uid]))

    def _headers(self, uids: list[int]) -> list:
        """A header fetch's answer: each message's header alone, with no flags (none was opened)."""
        parts: list = []
        for uid in uids:
            head = self._text(uid).split(b"\r\n\r\n", 1)[0] + b"\r\n\r\n"
            opening = f"{uid} (UID {uid} FLAGS () {self._arrived(uid)} BODY[HEADER.FIELDS (...)] {{{len(head)}}}"
            parts += [(opening.encode(), head), b")"]
        return parts

    def _search(self, query: str) -> list[int]:
        uids = sorted(self.mailbox)
        if query == "ALL":
            return uids
        if re.fullmatch(r"UID \d+:(\d+|\*)(,\d+:(\d+|\*))*", query):
            # `*` is the folder's last message, and a range runs either way, so `n:*` always names that message.
            last = max(uids, default=0)
            ranges = [
                sorted(last if end == "*" else int(end) for end in part.split(":")) for part in query[4:].split(",")
            ]
            return [u for u in uids if any(low <= u <= high for low, high in ranges)]
        found = re.fullmatch(r"SINCE (\S+)(?: BEFORE (\S+))?", query)
        if found:
            since, before = _day(found.group(1)), _day(found.group(2)) if found.group(2) else date.max
            return [u for u in uids if since <= self._there(u).date() < before]
        raise AssertionError(f"a search this stand-in doesn't answer: {query}")

    def logout(self):
        DatedServer.open_now -= 1


def serve(
    monkeypatch, mailbox: dict[int, datetime], drop_at: int | None = None, dated: dict[int, datetime] | None = None
) -> None:
    DatedServer.mailbox, DatedServer.drop_at, DatedServer.fetched = mailbox, drop_at, []
    DatedServer.dated = dated or {}
    DatedServer.hangs_up_on, DatedServer.hours_east, DatedServer.times = frozenset(), 0, []
    DatedServer.open_now = DatedServer.most_open = 0
    monkeypatch.setattr(imaplib, "IMAP4_SSL", DatedServer)
    monkeypatch.setenv("MAIL_PASSWORD", "x")


def spaced(first_uid: int, start: datetime, count: int, every: timedelta) -> dict[int, datetime]:
    """`count` messages from `start`, one every `every`, numbered from `first_uid`."""
    return {first_uid + n: start + every * n for n in range(count)}
