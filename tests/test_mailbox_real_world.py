"""The built-in mailbox against mail as real servers and senders give it, where it differs from the plain stand-ins
(the connectors-mail review, S-1753 to S-1755, S-1757, S-1760, S-1762, S-1763): mail is placed by when it arrived, not
by the date its sender wrote; a message with a huge address line is set aside at once; a message forwarded as an
attachment is read with its cover note; a refused batch of headers stops the listing to carry on later; Gmail's sent
and archive folders are found by the server's flags in any language; crafted text is read in a moment; and an HTML
mail whose head, style or title never closes is still read. Every server is a stand-in; nothing reaches a network.
Addresses are on example.com, and names come from the fixtures."""

from __future__ import annotations

import email.policy
import time
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from email.message import EmailMessage
from types import SimpleNamespace

import pytest

from engine import mail_services, source_intake
from engine.channels import ChannelFailed, ChannelSent
from engine.connectors import ConnectorContext, MessageDetails, Poll, SourceItem
from engine.connectors import mailbox as mb
from engine.connectors.mailbox import (
    MailboxSettings,
    _fetch,
    _without_comments,
    message_item,
    read_headers,
    sender_verified,
    sent_folder,
)
from engine.extract import read_file
from engine.html_text import to_text
from engine.related_mail import references_in
from engine.watch import _another_message, refresh
from tests import dated_imap
from tests.dated_imap import DatedServer, key_of, serve, spaced
from tests.test_boundary_day import workspace

NOW = datetime(2030, 3, 4, 9, 0, tzinfo=UTC)
CONNECT_DAY = NOW.date()
# Five messages a day on each of the week before the connect day, then the connect day's mail before 09:00, so the
# newest 20 (the first read's cap) all arrived that day. UIDs rise with arrival, as a server gives them.
EARLIER = {
    101 + 5 * day + n: datetime(2030, 2, 25, 8, 0, tzinfo=UTC) + timedelta(days=day, hours=2 * n)
    for day in range(7)
    for n in range(5)
}
TODAY = spaced(201, datetime(2030, 3, 4, 0, 2, tzinfo=UTC), 30, timedelta(minutes=17))


def settings(**more) -> MailboxSettings:
    return MailboxSettings(host=dated_imap.HOST, user=dated_imap.USER, password="env:MAIL_PASSWORD", **more)


def handed_in(store) -> Counter:
    return Counter(
        (s.data.get("watched") or {}).get("key")
        for s in store.read().list("source")
        if (s.data.get("watched") or {}).get("source") == "box"
    )


def held(store) -> set[str]:
    return {s.data["key"] for s in store.read().find("snapshot", {"source": "box"})}


# ---- S-1753: mail is placed by when it arrived ---------------------------------------------------------------------


def test_a_forwarded_old_message_in_a_capped_first_read_leaves_no_day_of_mail_unread(monkeypatch, tmp_path):
    # One of the newest 20 is an old message forwarded on: its sender's Date is ten days back, it arrived today.
    redirected = sorted(TODAY)[-3]
    serve(monkeypatch, {**EARLIER, **TODAY}, dated={redirected: NOW - timedelta(days=10)})
    ws, cfg, store = workspace(tmp_path, first_headers_days=0)
    refresh(ws, store, cfg, "box", now=NOW)
    assert source_intake.back_to_of(store.read(), "box") == CONNECT_DAY, "the read reached today, not ten days back"

    source_intake.look_further_back(ws, store, cfg, "box", 7, NOW)
    assert {key_of(u) for u in EARLIER} <= held(store), "every message of the week before is read"


def test_a_forwarded_old_message_in_a_full_page_of_a_look_back_doesnt_end_the_read(monkeypatch, tmp_path):
    # In the week before, one message two days back carries a Date a month old; the first read takes the newest 3.
    old = next(u for u, at in EARLIER.items() if at.date() == CONNECT_DAY - timedelta(days=2))
    serve(monkeypatch, {**EARLIER, **dict(sorted(TODAY.items())[:3])}, dated={old: NOW - timedelta(days=30)})
    ws, cfg, store = workspace(tmp_path, first_headers_days=0)
    cfg.watch.sources[0].settings["first_read"] = 3
    cfg.watch.full_read_page_items = 5
    cfg.watch.full_read_max_items = 100
    refresh(ws, store, cfg, "box", now=NOW)

    source_intake.look_further_back(ws, store, cfg, "box", 7, NOW, exact=True, reach_days=7)
    assert {key_of(u) for u in EARLIER} <= held(store), "the pages after the old message's are read too"


def test_new_mail_its_sender_dated_before_the_first_window_is_handed_in_as_new_mail(monkeypatch, tmp_path):
    mailbox = {**EARLIER, **TODAY}
    serve(monkeypatch, mailbox)
    ws, cfg, store = workspace(tmp_path, first_headers_days=0)
    refresh(ws, store, cfg, "box", now=NOW)
    later = NOW + timedelta(hours=1)
    # A scanner with a wrong clock: it arrives now, dated two months back.
    serve(monkeypatch, {**mailbox, 400: later - timedelta(minutes=5)}, dated={400: NOW - timedelta(days=60)})
    refresh(ws, store, cfg, "box", now=later)
    assert handed_in(store)[key_of(400)] == 1, "it is handed in like any new mail"


def test_the_time_received_is_when_the_message_arrived_and_its_date_stays_in_the_text():
    raw = dated_imap.message(7, datetime(2030, 2, 1, 8, 0, tzinfo=UTC))
    item = message_item(raw, "2030-03-04T08:30:00+00:00")
    assert item.message.received == "2030-03-04T08:30:00+00:00"
    assert "Date: Fri, 01 Feb 2030 08:00:00 +0000" in item.text and item.changed_at.startswith("Fri, 01 Feb 2030")


def test_a_date_written_with_no_zone_is_read_as_utc():
    raw = dated_imap.message(7, datetime(2030, 2, 1, 8, 0, tzinfo=UTC)).replace(b"+0000", b"-0000")
    assert message_item(raw).message.received == "2030-02-01T08:00:00+00:00"


def test_the_arrival_time_is_read_from_the_fetch_answer_wherever_the_server_puts_it():
    assert mb._arrived(b'5 (UID 5 INTERNALDATE " 4-Mar-2030 07:15:00 -0500" BODY[] {9}') == "2030-03-04T07:15:00-05:00"
    assert mb._arrived(b"5 (UID 5 BODY[] {9}", b' INTERNALDATE "04-Mar-2030 07:15:00 +0100")') == (
        "2030-03-04T07:15:00+01:00"
    )
    assert mb._arrived(b"5 (UID 5 BODY[] {9}", b")") is None


def test_a_message_saved_with_its_senders_date_is_the_same_message_when_read_again_with_its_arrival():
    written = "Fri, 01 Feb 2030 08:00:00 +0000"
    before = SimpleNamespace(
        data={
            "message": {"received": "2030-02-01T08:00:00+00:00", "sender": "a@example.com"},
            "changed_at": written,
        }
    )
    again = SourceItem(
        "<m@example.com>",
        "t",
        "x",
        changed_at=written,
        message=MessageDetails(sender="a@example.com", received="2030-02-01T08:03:00+00:00"),
    )
    assert not _another_message(before, again), "the same message, read the way the app now reads it"
    other = SourceItem(
        "<m@example.com>",
        "t",
        "x",
        changed_at="Sat, 02 Feb 2030 08:00:00 +0000",
        message=MessageDetails(sender="a@example.com", received="2030-02-02T08:03:00+00:00"),
    )
    assert _another_message(before, other), "another message with the same id is still told apart"


# ---- S-1754: a huge address line is set aside at once --------------------------------------------------------------


class Messages:
    """A stand-in session that answers text fetches from raw messages by UID."""

    def __init__(self, messages: dict[int, bytes]):
        self.messages = messages

    def uid(self, command, uid, what):
        if what == "(RFC822.SIZE)":
            return "OK", [f"{uid} (UID {uid} RFC822.SIZE {len(self.messages[int(uid)])})".encode()]
        return "OK", [(f"{uid} (UID {uid} BODY[] {{1}}".encode(), self.messages[int(uid)]), b")"]


def _long_to(commas: int) -> bytes:
    return (
        f"Message-ID: <wide@example.com>\r\nFrom: Sender <sender@example.com>\r\nTo: {',' * commas}\r\n"
        "Subject: Hello\r\nDate: Mon, 04 Mar 2030 08:00:00 +0000\r\n\r\nText.\r\n"
    ).encode()


def test_a_message_with_a_100_kb_address_line_is_set_aside_within_a_second_and_the_rest_are_read():
    messages = {1: _long_to(100_000), 2: dated_imap.message(2, NOW)}
    began = time.monotonic()
    items, unreadable = _fetch(Messages(messages), [1, 2], max_address_bytes=32 * 1024)
    assert time.monotonic() - began < 1.0
    assert [i.key for i in items] == [key_of(2)]
    assert [(u.key, u.reason) for u in unreadable] == [
        ("message 1", "its From, To, Cc or Reply-To line is too long to read")
    ]


def test_the_address_limit_is_a_setting_and_a_line_under_it_is_read():
    assert MailboxSettings.model_fields["max_address_kb"].default == 32
    assert MailboxSettings.model_fields["max_address_kb"].description
    assert message_item(_long_to(1_000), max_address_bytes=32 * 1024) is not None
    with pytest.raises(mb.AddressTooLong):
        message_item(_long_to(5_000), max_address_bytes=4 * 1024)


def test_a_header_listing_leaves_out_a_message_with_a_huge_address_line_at_once(monkeypatch, tmp_path):
    class Wide(DatedServer):
        def _text(self, uid):
            return _long_to(100_000).replace(b"wide@", f"m{uid}@".encode()) if uid == 2 else super()._text(uid)

    serve(monkeypatch, spaced(1, datetime(2030, 3, 1, 8, 0, tzinfo=UTC), 3, timedelta(hours=1)))
    monkeypatch.setattr(mb.imaplib, "IMAP4_SSL", Wide)
    began = time.monotonic()
    found = read_headers(settings(), date(2030, 2, 1), NOW.date(), 10, ConnectorContext(tmp_path))
    assert time.monotonic() - began < 1.0
    assert sorted(i.key for i in found) == [key_of(1), key_of(3)]


# ---- S-1755: a message forwarded as an attachment ------------------------------------------------------------------


def _forwarded() -> bytes:
    inner = EmailMessage()
    inner["From"], inner["To"] = "Client <client@example.com>", "Manager <manager@example.com>"
    inner["Subject"], inner["Message-ID"] = "Contract: next steps", "<inner@example.com>"
    inner.set_content("Please send the signed contract by Friday.")
    outer = EmailMessage()
    outer["From"], outer["To"] = "Manager <manager@example.com>", dated_imap.USER
    outer["Subject"], outer["Message-ID"] = "FW: Contract", "<outer@example.com>"
    outer["Date"] = "Mon, 04 Mar 2030 08:00:00 +0000"
    outer.set_content("Can you handle this?")
    outer.add_attachment(inner)  # message/rfc822, as mail programs forward as an attachment
    return outer.as_bytes(policy=email.policy.SMTP)


def test_a_message_forwarded_as_an_attachment_is_handed_on_as_a_mail_file_that_is_read():
    item = message_item(_forwarded())
    assert "Can you handle this?" in item.text
    [attached] = item.files
    assert attached.name == "Contract- next steps.eml" and attached.media_type == "message/rfc822"
    read = read_file(attached.data, attached.name, attached.media_type, max_chars=10_000, max_bytes=1_000_000)
    assert "Please send the signed contract by Friday." in read.text
    assert "Subject: Contract: next steps" in read.text and "From: Client <client@example.com>" in read.text


def test_a_part_that_isnt_read_is_named_and_a_text_part_with_no_name_is_read():
    message = EmailMessage()
    message["Message-ID"], message["From"] = "<parts@example.com>", "Sender <sender@example.com>"
    message["Subject"] = "Parts"
    message.set_content("The note.")
    message.add_attachment(b"%PDF-1.4", maintype="application", subtype="pdf", filename="terms.pdf")
    footer = EmailMessage()
    footer.set_content("Sent from the list's own footer.")
    message.attach(footer)
    status = EmailMessage()
    status.add_header("Content-Type", "message/delivery-status")
    status.set_payload([EmailMessage()])
    message.attach(status)
    item = message_item(message.as_bytes())
    assert [f.name for f in item.files] == ["terms.pdf"]
    assert "Sent from the list's own footer." in item.text
    assert "message/delivery-status; not read" in item.text, "a part that isn't read is named, never left out"


# ---- S-1757: a refused or lost batch of headers stops the listing --------------------------------------------------

FIVE_HUNDRED = spaced(1, datetime(2030, 2, 10, 0, 0, tzinfo=UTC), 500, timedelta(hours=1))


def _batches(monkeypatch, answer):
    class Refusing(DatedServer):
        asked = 0

        def uid(self, command, *args):
            if command == "FETCH" and "HEADER.FIELDS" in args[1]:
                type(self).asked += 1
                if type(self).asked == 2:
                    return answer(self)
            return super().uid(command, *args)

    serve(monkeypatch, FIVE_HUNDRED)
    monkeypatch.setattr(mb.imaplib, "IMAP4_SSL", Refusing)


def test_a_batch_of_headers_the_server_refuses_stops_the_listing_to_carry_on_later(monkeypatch, tmp_path):
    _batches(monkeypatch, lambda server: ("NO", [b"fetch failed"]))
    found = read_headers(settings(), date(2030, 2, 1), NOW.date(), 500, ConnectorContext(tmp_path))
    assert isinstance(found, Poll) and found.stopped is not None and found.stopped.kind == "outage"
    assert sorted(i.key for i in found.items) == sorted(key_of(u) for u in range(301, 501)), "the newest batch stays"


def test_a_session_lost_after_the_first_batch_of_headers_stops_the_listing_to_carry_on_later(monkeypatch, tmp_path):
    def drop(server):
        server.closed = True
        raise mb.imaplib.IMAP4.abort("socket error: EOF")

    _batches(monkeypatch, drop)
    found = read_headers(settings(), date(2030, 2, 1), NOW.date(), 500, ConnectorContext(tmp_path))
    assert isinstance(found, Poll) and found.stopped is not None and found.stopped.kind == "outage"
    assert len(found.items) == 200


def test_a_refused_batch_leaves_the_sweep_of_headers_to_carry_on(monkeypatch, tmp_path):
    from engine import mail_headers

    _batches(monkeypatch, lambda server: ("NO", [b"fetch failed"]))
    ws, cfg, store = workspace(tmp_path, first_headers_days=0)
    refresh(ws, store, cfg, "box", now=NOW)
    mail_headers._set_sweep(store, "box", mail_headers._sweep_state(cfg, date(2030, 2, 1), CONNECT_DAY, 500, 500, NOW))
    assert mail_headers.sweep_slice(ws, store, cfg, "box", NOW)
    state = mail_headers.sweep_waiting(store.read(), "box")
    assert state is not None, "the rest of the listing is still to read, never ended as read"
    assert state["kind"] == "outage" and not state["gave_up"] and state["at"] is not None
    assert state["left"] > 0 and date.fromisoformat(state["before"]) > date(2030, 2, 1)


# ---- S-1760: Gmail's sent and archive folders, by the server's flags -----------------------------------------------

GERMAN_GMAIL = [
    b'(\\HasNoChildren) "/" "INBOX"',
    b'(\\HasChildren \\Noselect) "/" "[Gmail]"',
    b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Gesendet"',
    b'(\\HasNoChildren \\All) "/" "[Gmail]/Alle Nachrichten"',
    b'(\\HasNoChildren \\Trash) "/" "[Gmail]/Papierkorb"',
]


class Listing:
    def __init__(self, lines):
        self.lines = lines

    def list(self):
        return "OK", list(self.lines)


def test_a_sent_folder_that_isnt_there_falls_back_to_the_one_the_server_flags_in_any_language():
    pinned = settings(sent_folder="[Gmail]/Sent Mail")  # the name a mailbox connected earlier was given
    assert sent_folder(Listing(GERMAN_GMAIL), pinned) == "[Gmail]/Gesendet"
    assert sent_folder(Listing(GERMAN_GMAIL), settings()) == "[Gmail]/Gesendet"
    assert sent_folder(Listing([*GERMAN_GMAIL, b'(\\HasNoChildren) "/" "Kept"']), settings(sent_folder="Kept")) == (
        "Kept"
    ), "a folder chosen that the mailbox has wins"


def test_gmails_shipped_entry_pins_no_sent_name_and_archives_to_the_folder_flagged_as_all_mail():
    [gmail] = [s for s in mail_services.shipped() if s.archive_to_all_mail]  # the one service that keeps all mail
    assert gmail.sent_folder is None
    filled = mail_services.settings_for(gmail, {"user": dated_imap.USER, "password": "env:MAIL_PASSWORD"})
    assert MailboxSettings.model_validate(filled).archive_to_all_mail and "sent_folder" not in filled


def test_archive_on_a_german_gmail_like_mailbox_goes_to_the_folder_flagged_as_all_mail(monkeypatch):
    from tests.test_mailbox_channel import ORIGINAL, Mail, channel, imap_class, mailbox_act, uid_commands
    from tests.test_mailbox_channel import settings as channel_settings

    monkeypatch.setenv("MAIL_PASSWORD", "app-password")
    mail = Mail()
    mail.folders.update({"[Gmail]/Gesendet": [], "[Gmail]/Alle Nachrichten": []})
    mail.listing = GERMAN_GMAIL
    monkeypatch.setattr(mb.imaplib, "IMAP4_SSL", imap_class(mail))
    mail.put("INBOX", ORIGINAL)

    refused = channel(channel_settings()).send(mailbox_act("archive"), "key-1")
    assert isinstance(refused, ChannelFailed) and refused.kind == "no_folder", (
        "never by flag on a service that didn't say"
    )
    answer = channel(channel_settings(archive_to_all_mail=True)).send(mailbox_act("archive"), "key-2")
    assert isinstance(answer, ChannelSent)
    assert uid_commands(mail, "MOVE")[-1][3] == '"[Gmail]/Alle Nachrichten"'
    assert mail.ids("[Gmail]/Alle Nachrichten") == [ORIGINAL] and mail.ids("INBOX") == []


# ---- S-1762: crafted text is read in a moment ----------------------------------------------------------------------


def test_40_kb_of_dashes_and_letters_is_searched_for_codes_in_under_a_second():
    began = time.monotonic()
    assert references_in("a-" * 20_000) == set()
    assert time.monotonic() - began < 1.0
    assert references_in("Your booking ab-12345 is confirmed; call 555-0100.") == {"AB-12345"}
    assert references_in("COVID-19 in FY2026, see 2026-Q4.") == set()


#: The mailbox's own mail service, whose results header is the only one believed.
OWN_SERVICE = mb.ResultsService(("mx.example.com",), ("mx.example.com",))


def test_an_80_kb_results_header_is_read_in_under_a_second():
    value = 'mx.example.com; dmarc=pass header.from=example.com "' + '\\"' * 40_000
    raw = (
        f"Message-ID: <ar@example.com>\r\nFrom: Sender <sender@example.com>\r\nAuthentication-Results: {value}\r\n"
        "Subject: Hello\r\n\r\nText.\r\n"
    ).encode()
    began = time.monotonic()
    item = message_item(raw, service=OWN_SERVICE)
    assert time.monotonic() - began < 1.0
    assert item.message.sender_verified is None, "a results header longer than any real one proves nothing"
    began = time.monotonic()
    _without_comments("(" * 20_000 + "x" + ")" * 20_000)
    _without_comments('"' + '\\"' * 40_000)
    assert time.monotonic() - began < 1.0


def test_the_comment_stripper_still_takes_out_quotes_and_nested_comments_only():
    assert _without_comments('a "dmarc=pass" (b (c) d) e').split() == ["a", "e"]
    assert _without_comments('a (open "q" e').split() == ["a", "(open", "e"]
    assert _without_comments('a "open (x) e').split() == ["a", '"open', "e"]
    proven = EmailMessage()
    proven["From"] = "Sender <sender@example.com>"
    proven["Authentication-Results"] = "mx.example.com; dmarc=pass (p=none) header.from=example.com"
    assert sender_verified(proven, service=OWN_SERVICE) is True


# ---- S-1763: an HTML mail whose head, style or title is never closed -----------------------------------------------

ASK = "Can you send the contract by Friday?"


@pytest.mark.parametrize(
    "page",
    [
        f"<html><head><meta><title>Offer</title><body><p>{ASK}</p>",
        f"<html><head><style>p{{color:red}}<body><p>{ASK}</p>",
        f"<html><head><title>Offer<body><p>{ASK}</p>",
    ],
    ids=["head never closed", "style never closed", "title never closed"],
)
def test_an_html_mail_whose_head_style_or_title_never_closes_is_read(page):
    assert ASK in to_text(page)
    html = EmailMessage()
    html["Message-ID"], html["From"], html["Subject"] = "<html@example.com>", "Sender <sender@example.com>", "Offer"
    html.set_content(page, subtype="html")
    assert ASK in message_item(html.as_bytes()).text


def test_a_page_with_nothing_shown_stays_empty_and_hidden_parts_stay_hidden():
    assert to_text("<html><head><title>Receipt</title></head><body><img src='x'></body></html>" + " " * 80) == ""
    assert to_text("<html><head><style>p{}</style></head><body><p>Hi</p></body></html>") == "Hi"
