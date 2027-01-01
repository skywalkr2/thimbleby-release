"""The mailbox connector: new messages in one folder of a mailbox, read over IMAP with TLS, and never changed there
(messages are fetched without being marked as read). Each message is an item keyed by its Message-ID, with its sender,
date, subject and plain text, and its attachments as files for the core to read. Only messages after the last one seen
are read, so the listing is not complete.

The password is a secret reference: many mail services issue an app password for this. Accounts that only allow
sign-in through their own pages need a plugin that provides that sign-in.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import email
import email.quoprimime
import functools
import hashlib
import imaplib
import logging
import re
import socket
import ssl
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import getaddresses
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from engine.app_log import log_place
from engine.automatic_mail import from_a_program
from engine.connectors import (
    COMPUTER_FAULTS,
    ConnectorContext,
    ConnectorError,
    ItemFile,
    MessageDetails,
    Poll,
    ReadTimeUp,
    SourceItem,
    Unreadable,
)
from engine.connectors.folder_names import encoded, is_plain, spelled
from engine.html_text import to_text
from engine.mail_addresses import unread
from engine.mail_policy import BoundedPolicy
from engine.mask_paths import short_ref
from engine.secrets import SecretHint

log = logging.getLogger(__name__)


#: The longest From, To, Cc or Reply-To line, in kilobytes, a message may have and still be read (`max_address_kb`).
ADDRESS_MAX_KB = 32
#: The longest `Authentication-Results` value that is read for the sender's check: a real one is well under this, and
#: a longer one proves nothing.
_RESULTS_MAX = 8 * 1024
#: The headers whose length is measured before a message is parsed: the ones read as lists of addresses.
_ADDRESS_HEADERS = (b"from", b"to", b"cc", b"reply-to")
#: One encoded word of a header (RFC 2047): its character set, its encoding and its text. A Q word may hold plain
#: spaces, which the standard doesn't allow and some senders write.
_ENCODED_WORD = re.compile(r"=\?([^?\s]+)\?(?:([qQ])\?([^?\r\n]*)|[bB]\?([^?\s]*))\?=")
#: Encodings Python knows that no mail is written in, and that take time with the square of a text's length.
_NOT_FOR_MAIL = frozenset({"punycode"})
#: Characters that make a display name need quotes when it is written back beside its address.
_NAME_SPECIALS = frozenset('()<>@,:;."[]')


def raw_headers(message: Any, name: str) -> list[str]:
    """Every value of one header as its sender wrote it, unfolded, with no parsing: bytes that aren't ASCII read as
    UTF-8. The email package's own header reader takes time and memory with the square of a value's length, so a
    message's headers are read here instead."""
    wanted = name.lower()
    found = []
    for key, value in message.raw_items():
        if key.lower() == wanted:
            text = "".join(str(value).splitlines())
            found.append(text.encode("utf-8", "surrogateescape").decode("utf-8", "replace"))
    return found


def decoded_header(value: str) -> str:
    """A header value with its encoded words (RFC 2047) decoded, in one pass: the space between two encoded words is
    dropped, and neighboring words in one character set are joined before decoding, so a character split across them
    reads whole. A word that can't be decoded stays as it was written; a character set that is unknown, or that can't
    be used here, reads as UTF-8."""
    out: list[str] = []
    run: list[bytes] = []
    charset = ""
    at = 0
    as_written = False  # the word before this place was kept as it was written, so the space after it stays

    def flush() -> None:
        if run:
            written = b"".join(run)
            try:
                out.append(written.decode("utf-8" if charset in _NOT_FOR_MAIL else charset, "replace"))
            except (LookupError, ValueError):  # no such name, or one that can't read text or skip what it can't read
                out.append(written.decode("utf-8", "replace"))
            run.clear()

    for word in _ENCODED_WORD.finditer(value):
        between = value[at : word.start()]
        text: bytes | None
        if word.group(2):
            text = email.quoprimime.header_decode(word.group(3)).encode("latin-1", "replace")
        else:
            coded = word.group(4)
            try:
                text = base64.b64decode(coded + "=" * (-len(coded) % 4), validate=True)
            except (binascii.Error, ValueError):
                text = None
        if between and (text is None or as_written or not (at and between.isspace())):
            flush()
            out.append(between)
        at, as_written = word.end(), text is None
        if text is None:
            flush()
            out.append(word.group(0))
            continue
        name = word.group(1).partition("*")[0].lower()
        if name != charset:
            flush()
            charset = name
        run.append(text)
    flush()
    out.append(value[at:])
    return "".join(out)


def address_list(values: Sequence[str]) -> list[tuple[str, str]]:
    """The names and addresses in header values, in one linear pass (`getaddresses`), each name decoded. Commas
    before the first address or after the last are dropped first, since the strict reader refuses such a line."""
    found = getaddresses([v.strip(", \t") for v in values])
    return [(" ".join(decoded_header(n).split()), a) for n, a in found if n or a]


def _written(name: str, address: str) -> str:
    """One person as the email package writes them: `Name <address>`, a name with punctuation in quotes."""
    if name and not _NAME_SPECIALS.isdisjoint(name):
        name = '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return f"{name} <{address}>" if name and address else address or name


def written_addresses(values: Sequence[str]) -> str:
    """Header values of addresses as one line, as the email package writes them: `Name <address>`, a name with
    punctuation in quotes. A value no address can be read from (a name alone, a group with no members) is shown as
    written; when decoding it would show an address its sender did not write as one, it stays undecoded. So is each
    entry with no readable address among others that have one, after them, so it can be said who was left out."""
    line = ", ".join(values)
    if "@" not in line:
        shown_line = " ".join(decoded_header(line).split())
        return shown_line if "@" not in shown_line else " ".join(line.split())
    left = unread(line)
    shown = [_written(name, address) for name, address in address_list(values) if "@" in address or not left]
    if shown:
        for entry in left:
            decoded = " ".join(decoded_header(entry).split())
            shown.append(decoded if decoded.count("@") == entry.count("@") else " ".join(entry.split()))
    return ", ".join(shown) or " ".join(decoded_header(line).split())


class MailboxSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = Field(
        min_length=1,
        description="The mail server's name, for example imap.example.com. Your email provider's help page gives it.",
    )
    port: int = Field(
        993, ge=1, le=65535, description="The number the mail server listens on.", json_schema_extra={"advanced": True}
    )
    user: str = Field(
        min_length=1, description="The account's user name, usually the whole address, such as you@example.com."
    )
    password: str = Field(
        min_length=1,
        description=SecretHint(
            "An app password: a separate password your email provider makes for apps, found in its security settings "
            "(search its help for app passwords). Your usual password often won't work. It is kept on this computer."
        ),
    )
    folder: str = Field("INBOX", description="The folder to read.", json_schema_extra={"advanced": True})
    first_read: int = Field(
        20,
        ge=0,
        le=500,
        description="How many of the latest messages the first read takes.",
        json_schema_extra={"advanced": True},
    )
    max_per_read: int = Field(
        50, ge=1, le=500, description="The most messages one read takes.", json_schema_extra={"advanced": True}
    )
    max_message_mb: int = Field(
        40,
        ge=1,
        le=1000,
        description="The largest message, in megabytes, that is read. A bigger one is left on the server and counted "
        "as skipped.",
        json_schema_extra={"advanced": True},
    )
    timeout_seconds: float = Field(
        30,
        gt=0,
        description="How many seconds to wait for the server.",
        json_schema_extra={"advanced": True},
    )
    from_address: str = Field(
        "",
        description="The address messages are sent from. Empty: the user name, when it is an address.",
        json_schema_extra={"advanced": True},
    )
    smtp_host: str | None = Field(
        None,
        description="The outgoing mail server's name. Empty: the mail server's name, with a leading imap. made smtp.",
        json_schema_extra={"advanced": True},
    )
    smtp_port: int = Field(
        465,
        ge=1,
        le=65535,
        description="The number the outgoing mail server listens on: 465 is a secure connection from the start, "
        "any other number (587, usually) is made secure after connecting.",
        json_schema_extra={"advanced": True},
    )
    sent_folder: str | None = Field(
        None,
        description="The folder a copy of each sent message is saved in, picked from the mailbox's folders. Empty: "
        "the folder the server marks as sent mail, else Sent.",
        json_schema_extra={"advanced": True},
    )
    server_keeps_sent: bool = Field(
        False,
        description="Turn on when the outgoing server saves a copy of what it sends in the sent folder by itself, so "
        "none is saved here.",
        json_schema_extra={"advanced": True},
    )
    archive_folder: str | None = Field(
        None,
        description="The folder Archive moves messages to, picked from the mailbox's folders. Empty: the folder the "
        "server marks as the archive; with none, Archive isn't available for this mailbox.",
        json_schema_extra={"advanced": True},
    )
    archive_to_all_mail: bool = Field(
        False,
        description="Turn on for a service that keeps all mail in one folder and marks none as the archive: with no "
        "archive folder chosen, Archive moves messages to the folder the server marks as all mail.",
        json_schema_extra={"advanced": True},
    )
    results_name: str = Field(
        "",
        description="For a mail service the app doesn't know: the name it signs its sender checks with, the first word "
        "after Authentication-Results: at the top of a message you received (mx.example.com, say; *.example.com for "
        "any name under it). Fill it in only when your service adds that line to every message. Then a reply it "
        "checked counts as really from its sender. Empty: known services need nothing here, and with any other "
        "service a reply waits for your yes.",
        json_schema_extra={"advanced": True},
    )
    max_address_kb: int = Field(
        ADDRESS_MAX_KB,
        ge=1,
        le=1024,
        description="The longest From, To, Cc or Reply-To line, in kilobytes, that is read. A message with a longer "
        "one is set aside as unreadable and named, so one crafted message can't hold up the read.",
        json_schema_extra={"advanced": True},
    )

    @property
    def outgoing_host(self) -> str:
        """The outgoing server: the one set, else the incoming host with a leading `imap.` made `smtp.`."""
        if self.smtp_host:
            return self.smtp_host
        return "smtp." + self.host[5:] if self.host.lower().startswith("imap.") else self.host

    @property
    def sender(self) -> str:
        """The address messages go from: the one set, else the user name when that is an address, else empty."""
        return self.from_address.strip() or (self.user.strip() if "@" in self.user else "")


def _without_quotes(text: str) -> str:
    """The text with each quoted string (from a `"` to the next one not after a backslash) made one space. A quote
    with no end stays as it is, and so does the rest: once one has no end, no later one has. One pass."""
    out: list[str] = []
    at, n = 0, len(text)
    while at < n:
        start = text.find('"', at)
        if start < 0:
            break
        end = start + 1
        while end < n and text[end] != '"':
            end += 2 if text[end] == "\\" else 1
        if end >= n:  # no end to this quote, nor to any after it
            break
        out += [text[at:start], " "]
        at = end + 1
    out.append(text[at:])
    return "".join(out)


def _without_parentheses(text: str) -> str:
    """The text with each parenthesised comment, nested ones in it, made one space; a bracket with no partner stays
    as it is. One pass that counts how deep it is."""
    out: list[str] = []
    opened: list[int] = []  # where in `out` each bracket still open began
    for char in text:
        if char == "(":
            opened.append(len(out))
            out.append(char)
        elif char == ")" and opened:
            del out[opened.pop() :]
            out.append(" ")
        else:
            out.append(char)
    return "".join(out)


def _without_comments(text: str) -> str:
    """A header's value with its quoted strings and parenthesised comments (nested ones too) taken out: what a sender
    can write there is never read as a result. Takes time in line with the value's length."""
    return _without_parentheses(_without_quotes(text))


def _named_as(name: str, patterns: Sequence[str]) -> bool:
    """Whether a server's name is one of these, a leading `*.` standing for any name under the domain."""
    return any(name.endswith(p[1:]) and len(name) > len(p) - 1 if p.startswith("*.") else name == p for p in patterns)


@dataclass(frozen=True)
class ResultsService:
    """The mail service a mailbox is read from, by the names it writes its `Authentication-Results` headers under.
    `several` for one that writes a few headers on a message, one for each kind of check; `results` are then the names
    whose header holds the sender's result."""

    names: tuple[str, ...]
    results: tuple[str, ...]
    several: bool = False


@functools.cache
def _known_services() -> tuple[tuple[tuple[str, ...], ResultsService], ...]:
    """The services known to write their results on every message (`defaults/mail_results.yaml`), by their servers."""
    path = Path(__file__).parents[1] / "defaults" / "mail_results.yaml"
    listed = yaml.safe_load(path.read_text(encoding="utf-8"))["services"]
    return tuple(
        (
            tuple(s["hosts"]),
            ResultsService(tuple(s["names"]), tuple(s.get("results") or s["names"]), bool(s.get("several"))),
        )
        for s in listed
    )


def results_service(settings: MailboxSettings) -> ResultsService | None:
    """The person's own mail service as the writer of results headers: the name their mailbox's settings give, else the
    known service of the server they sign in to. None for any other server: nothing in a message can then say that a
    results header is the service's own, since its sender could have written it."""
    given = settings.results_name.strip().lower().rstrip(".")
    if given:
        return ResultsService((given,), (given,))
    host = settings.host.strip().lower().rstrip(".")
    return next((service for hosts, service in _known_services() if _named_as(host, hosts)), None)


def _auth_results(header: str) -> tuple[str, dict[str, list[tuple[str, dict[str, str]]]]]:
    """An `Authentication-Results` header read as RFC 8601 lays it out: the name of the server that wrote it (empty
    when it gives none), then each part separated by `;` starts with `method=result` (spaces and a `/version` allowed),
    followed by its properties (`header.from=example.com`). Words anywhere else in a part are not a result."""
    parts = [p.strip() for p in _without_comments(header.lower()).split(";")]
    said = parts[0].split()
    name = said[0].rstrip(".") if said and "=" not in parts[0] else ""
    found: dict[str, list[tuple[str, dict[str, str]]]] = {}
    for part in parts[1:]:
        match = re.match(r"([a-z0-9-]+)\s*(?:/\s*\d+\s*)?=\s*([a-z]+)(.*)\Z", part, re.S)
        if match is None:
            continue
        method, result, rest = match.groups()
        props = dict(re.findall(r"(?:^|\s)([a-z]+\.[a-z0-9-]+)\s*=\s*(\S+)", rest))
        found.setdefault(method, []).append((result, props))
    return name, found


def _same_or_parent(signed: str, domain: str) -> bool:
    """Whether a domain that passed a check is the From address's domain, or a domain it belongs to."""
    signed = signed.rpartition("@")[2].strip(".")
    return bool(signed) and (domain == signed or domain.endswith("." + signed))


#: The checks that say whether a message is from its sender's domain.
_SENDER_CHECKS = ("dmarc", "dkim", "spf")


def _own_results(message: Any, service: ResultsService | None) -> dict[str, list[tuple[str, dict[str, str]]]] | None:
    """What the person's own mail service found out about a message's sender, from its topmost results header alone. A
    service writes its headers above everything the message arrived with, so a topmost header under any other name
    means it wrote none, and one under its own name further down could be the sender's: neither is ever read. Only
    for a service that writes several headers are those of its own that say nothing of the sender passed over, up to
    its first that does. None when the service isn't known, or no header is certain to be its own result."""
    if service is None:
        return None
    for value in raw_headers(message, "Authentication-Results"):
        if len(value) > _RESULTS_MAX:
            return None
        name, results = _auth_results(value)
        if not _named_as(name, service.names):
            return None
        if any(check in results for check in _SENDER_CHECKS):
            return results if _named_as(name, service.results) else None
        if not service.several:
            return None
    return None


def sender_verified(
    message: Any, froms: Sequence[Any] | None = None, service: ResultsService | None = None
) -> bool | None:
    """What the person's own mail service's check of the sender says, from the results header that service wrote
    (`_own_results`; `service` is theirs, `results_service`). True only on positive proof for the From address's own
    domain: DMARC passed for it, or a DKIM signature of it passed. False when DMARC failed or, with no DMARC result and
    no such signature, SPF failed. None when nothing proves or disproves it: always when the service isn't known or
    wrote no header, for a message with more than one From header or more than one address in it, and for a results
    header longer than any real one. `froms` is the message's From headers when the caller has read them already."""
    froms = raw_headers(message, "From") if froms is None else froms
    senders = [a for _, a in getaddresses([str(f) for f in froms]) if a]
    if len(froms) != 1 or len(senders) != 1:
        return None
    domain = senders[0].lower().rpartition("@")[2]
    results = _own_results(message, service)
    if results is None or not domain:
        return None
    dmarc = (results.get("dmarc") or [None])[0]
    if dmarc is not None and dmarc[0] == "fail":
        return False
    if dmarc is not None and dmarc[0] == "pass" and _same_or_parent(dmarc[1].get("header.from", ""), domain):
        return True
    for result, props in results.get("dkim") or []:
        if result == "pass" and _same_or_parent(props.get("header.d") or props.get("header.i") or "", domain):
            return True
    spf = (results.get("spf") or [None])[0]
    if dmarc is None and spf is not None and spf[0] in ("fail", "softfail"):
        return False
    # An SPF pass is for the envelope sender's domain, which needn't be the From address's: it proves nothing here.
    return None


class AddressTooLong(ValueError):
    """A message's From, To, Cc or Reply-To line is longer than the setting allows: it is set aside unread, never
    parsed."""


def _header_block(raw: bytes) -> bytes:
    """A raw message's header lines: everything before the first blank line (all of it when there is none)."""
    ends = [at for at in (raw.find(b"\r\n\r\n"), raw.find(b"\n\n")) if at >= 0]
    return raw[: min(ends)] if ends else raw


def address_too_long(raw: bytes, max_bytes: int) -> bool:
    """Whether the raw message's From, To, Cc or Reply-To lines (each header's occurrences and folded lines together)
    are longer than `max_bytes`, measured on the raw bytes before anything is parsed, in one pass."""
    sizes: dict[bytes, int] = {}
    current: bytes | None = None
    for line in _header_block(raw).split(b"\n"):
        if line[:1] in (b" ", b"\t"):
            if current is not None:
                sizes[current] += len(line)
            continue
        name, colon, _ = line.partition(b":")
        current = name.strip().lower() if colon else None
        if current not in _ADDRESS_HEADERS:
            current = None
            continue
        sizes[current] = sizes.get(current, 0) + len(line)
    return any(size > max_bytes for size in sizes.values())


#: One Message-ID as headers write them.
_MESSAGE_ID = re.compile(r"<[^<>\s]+>")
#: The most Message-IDs of a thread kept from one message: the first (what began the thread) and the latest.
_REFERENCES_MAX = 50


#: The most characters of a message's own id that are kept as they are; no mail program writes one near this long.
_OWN_ID_MAX = 998


def _own_id(message: Any) -> str:
    """The message's own Message-ID as its sender wrote it; empty when it has none. A longer one than any mail program
    writes is known by its start and a digest of the whole, so it is the same at each read and no size to keep."""
    own = "".join(raw_headers(message, "Message-ID")[:1]).strip()
    if len(own) <= _OWN_ID_MAX:
        return own
    return f"{own[:64]}…{hashlib.sha256(own.encode('utf-8', 'surrogatepass')).hexdigest()}"


def _references(message: Any, own: str) -> tuple[str, ...]:
    """The Message-IDs of the messages this one follows, as its `References` and `In-Reply-To` headers give them, each
    once."""
    written = [*raw_headers(message, "References")[:1], *raw_headers(message, "In-Reply-To")[:1]]
    found = [i for i in dict.fromkeys(_MESSAGE_ID.findall(" ".join(written))) if i != own]
    return tuple(found if len(found) <= _REFERENCES_MAX else [found[0], *found[1 - _REFERENCES_MAX :]])


def _reply_to(message: Any) -> tuple[str, ...]:
    """Where a message asks for replies: each address of its Reply-To header, with the name beside it."""
    found = address_list([str(v) for v in raw_headers(message, "Reply-To")[:1]])
    return tuple(dict.fromkeys(_written(name, address) for name, address in found if address.count("@") == 1))


#: The most characters read of a Content-Type or of a line that marks automatic mail; a real one is far shorter.
_MARK_MAX = 1000


def _automatic(message: Any) -> tuple[str | None, str]:
    """The kind of automatic mail a message's own headers say it is, with the header line that says so; None and an
    empty line for any other mail. Its subject decides nothing."""
    pairs = [(str(name), str(value)[:_MARK_MAX]) for name, value in message.raw_items()]
    content_type = "".join(raw_headers(message, "Content-Type")[:1])[:_MARK_MAX]
    found = from_a_program(pairs, content_type)
    if found.kind == "none":
        return None, ""
    return found.kind, " ".join((found.evidence or "").split())


def message_item(
    raw: bytes,
    arrived: str | None = None,
    max_address_bytes: int | None = None,
    service: ResultsService | None = None,
) -> SourceItem | None:
    """A message as an item: keyed by Message-ID, with the headers people need and its plain text. `arrived` is when the
    server says it arrived, as an ISO 8601 date-time: the item's `received`, which places it among the days of mail;
    without it, the Date header its sender wrote. The Date header itself stays in the text for the person. A message
    whose From, To, Cc or Reply-To line is longer than `max_address_bytes` (the setting's default when None) raises
    `AddressTooLong` before it is parsed. `service` is the person's own mail service, the only one whose check of the
    sender counts (`sender_verified`). Each header is read once."""
    if address_too_long(raw, ADDRESS_MAX_KB * 1024 if max_address_bytes is None else max_address_bytes):
        raise AddressTooLong("an address line is too long")
    message = email.message_from_bytes(raw, policy=BoundedPolicy())
    key = _own_id(message)
    if not key:
        return None
    read = {name: raw_headers(message, name) for name in ("From", "To", "Cc")}
    read["Date"] = message.get_all("Date") or []
    subject = " ".join(decoded_header(" ".join(raw_headers(message, "Subject")[:1])).split()) or "(no subject)"
    sender = written_addresses(read["From"][:1]) if read["From"] else ""
    sender = sender or None
    date_written = str(read["Date"][0]) if read["Date"] else ""
    lines = [f"From: {sender or 'unknown'}"]
    for header in ("To", "Cc"):
        if read[header] and (shown := written_addresses(read[header][:1])):
            lines.append(f"{header}: {shown}")
    if read["Date"] and str(read["Date"][0]):
        lines.append(f"Date: {' '.join(str(read['Date'][0]).split())}")
    files, more = _parts(message)
    lines += [f"Subject: {subject}", "", body_text(message), *more]
    details = MessageDetails(
        sender=sender,
        received=arrived or _received(date_written),
        bulk=is_bulk(message),
        participants=_participants(read["To"], read["Cc"]),
        message_id=key,
        references=_references(message, key),
        sender_verified=sender_verified(message, read["From"], service),
        reply_to=_reply_to(message),
        automatic=_automatic(message)[0],
    )
    return SourceItem(
        key,
        subject[:200],
        "\n".join(lines).strip(),
        sender,
        date_written or None,
        message=details,
        files=files,
    )


#: Why a file inside an attached message isn't read.
_INNER_FILE = "a file inside an attached message isn't read"


@dataclass(frozen=True)
class SavedMessage:
    """A whole mail message as it was saved: its header lines and words as text, the files in it, the From entry it
    was sent under and when it was sent (an ISO 8601 date-time; None when its Date line can't be read). `empty`: it
    holds no subject, no words and no file."""

    text: str
    files: tuple[ItemFile, ...]
    sender: str
    sent: str | None
    empty: bool


def message_text(raw: bytes) -> str:
    """A whole mail message attached to another, as text: what `saved_message` reads of it, then a line naming each
    file in it, which isn't read."""
    saved = saved_message(raw)
    return "\n".join([saved.text, *(f"Attached file: {f.name} (not read: {_INNER_FILE})" for f in saved.files)]).strip()


def saved_message(raw: bytes) -> SavedMessage:
    """A whole mail message, saved or attached to another: its text is its From, To, Cc, Reply-To, Date and Subject
    lines, the header line that marks it as automatic mail when one does, and its words. Address lines longer than the
    default limit are left out unparsed, with a line saying so."""
    long = address_too_long(raw, ADDRESS_MAX_KB * 1024)
    message = email.message_from_bytes(raw, policy=BoundedPolicy())
    lines: list[str] = []
    given: dict[str, str] = {}
    for header in ("Date", "Subject") if long else ("From", "To", "Cc", "Reply-To", "Date", "Subject"):
        if header == "Date":
            value = " ".join(str(message.get(header) or "").split())
        elif header == "Subject":
            value = " ".join(decoded_header(" ".join(raw_headers(message, header)[:1])).split())
        else:
            found = raw_headers(message, header)[:1]
            value = written_addresses(found) if found else ""
        if value:
            given[header] = value
            lines.append(f"{header}: {value}")
    if long:
        lines.append("From, To, Cc and Reply-To: not read, as one of them is too long to read")
    if mark := _automatic(message)[1]:
        lines.append(mark)
    files, more = _parts(message)
    words = body_text(message)
    lines += ["", words, *more]
    return SavedMessage(
        text="\n".join(lines).strip(),
        files=files,
        sender=given.get("From", ""),
        sent=_received(given.get("Date", "")),
        empty=not (given.get("Subject") or words.strip() or more or files),
    )


#: Characters a file name can't hold on common systems, made a dash in the name of an attached message.
_NOT_IN_NAMES = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')
#: The longest name, before its ending, given to an attached message.
_NAME_MAX = 100


def _attached_message_file(part: EmailMessage) -> ItemFile | None:
    """A message attached whole (`message/rfc822`, how mail programs forward as an attachment) as a `.eml` file, named
    by its own file name or its subject, for the core's mail reader. None when the part holds no message."""
    payload = part.get_payload()
    inner = payload[0] if isinstance(payload, list) and payload else None
    if not isinstance(inner, email.message.Message):
        return None
    try:
        # Written out as it came: refolding a long header line would run the email package's slow header reader.
        data = inner.as_bytes(policy=inner.policy.clone(refold_source="none"))
    except (LookupError, ValueError, UnicodeError):
        return None
    name = " ".join(str(part.get_filename() or "").split())
    if not name:
        subject = " ".join(str(inner.get("Subject") or "").split())
        name = _NOT_IN_NAMES.sub("-", subject)[:_NAME_MAX].strip(" .-") or "Forwarded message"
    if not name.lower().endswith(".eml"):
        name += ".eml"
    return ItemFile(name, "message/rfc822", data)


def _part_text(part: EmailMessage) -> str | None:
    """A text part's words as plain text; None when it can't be decoded."""
    try:
        content = part.get_content()
    except (LookupError, ValueError):
        return None
    if not isinstance(content, str):
        return None
    return to_text(content) if part.get_content_type() == "text/html" else content.strip()


def _parts(message: EmailMessage) -> tuple[tuple[ItemFile, ...], list[str]]:
    """The message's attachments as files for the core to read (the core limits their size), and lines for its text:
    the words of a text part with no file name (more of the message, such as a list's footer or the text after an
    attachment), and a line naming each part that isn't read, so nothing is left out without a word. An attached
    message becomes a `.eml` file for the core's mail reader."""
    found: list[ItemFile] = []
    lines: list[str] = []
    for at, part in enumerate(message.iter_attachments() if message.is_multipart() else [], start=1):
        kind = part.get_content_type()
        if kind == "message/rfc822" and (attached := _attached_message_file(part)) is not None:
            found.append(attached)
            continue
        name = " ".join(str(part.get_filename() or "").split())
        if not name and part.get_content_maintype() == "text":
            words = _part_text(part)
            if words is not None:
                lines += ["", words] if words else []
                continue
        try:
            data = part.get_payload(decode=True)
        except (LookupError, ValueError):
            data = None
        if name and isinstance(data, bytes):
            charset = part.get_param("charset") if part.get_content_maintype() == "text" else None
            # What the part says its text is written in goes with its type, so the core reads it in that.
            found.append(ItemFile(name, f"{kind}; charset={charset}" if isinstance(charset, str) else kind, data))
        else:
            lines += ["", f"Attached part: {name or f'part {at}'} ({kind}; not read: this kind of part isn't read)"]
    return tuple(found), lines


def attachments(message: EmailMessage) -> tuple[ItemFile, ...]:
    """The message's attachments as files for the core to read; the core limits their size (see `_parts`)."""
    return _parts(message)[0]


def participants(message: EmailMessage) -> tuple[str, ...]:
    """Everyone else on the message: the people in its To and Cc headers, each once, as `Name <address>` (a name with
    punctuation in quotes; or the address or the name alone), in the order the headers list them."""
    return _participants(raw_headers(message, "To"), raw_headers(message, "Cc"))


def _participants(to: Sequence[Any], cc: Sequence[Any]) -> tuple[str, ...]:
    found: list[str] = []
    for given in (to, cc):
        for name, address in address_list([str(v) for v in given]):
            written = _written(name, address)
            if written and written not in found:
                found.append(written)
    return tuple(found)


#: Values of the Precedence header that mark a message as sent to many.
BULK_PRECEDENCE = ("bulk", "list", "junk")


def is_bulk(message: EmailMessage) -> bool:
    """Whether the headers say the message was sent to many: a list-unsubscribe address, or a bulk, list or
    junk precedence. A list's own name alone says nothing: a team's list carries one, and its mail is from people."""
    if "".join(raw_headers(message, "List-Unsubscribe")[:1]).strip():
        return True
    return "".join(raw_headers(message, "Precedence")[:1]).strip().lower() in BULK_PRECEDENCE


def _received(header: str) -> str | None:
    """A Date header as an ISO 8601 date-time with its offset; one with no zone (`-0000`, or none written) is read as
    UTC. None when it can't be read."""
    from email.utils import parsedate_to_datetime

    try:
        when = parsedate_to_datetime(header)
    except (TypeError, ValueError, IndexError):
        return None
    if when is None:
        return None
    return (when if when.tzinfo is not None else when.replace(tzinfo=UTC)).isoformat()


_ARRIVED = re.compile(rb'INTERNALDATE "\s?(\d{1,2})-([A-Za-z]{3})-(\d{4}) (\d\d):(\d\d):(\d\d) ([+-])(\d\d)(\d\d)"')


def _arrived(*meta: Any) -> str | None:
    """When the server says a message arrived (its INTERNALDATE, in a fetch answer's lines), as an ISO 8601
    date-time with its offset; None when the answer doesn't say or can't be read."""
    for line in meta:
        found = _ARRIVED.search(line) if isinstance(line, bytes) else None
        if found is None:
            continue
        day, month, year, hour, minute, second, sign, zone_h, zone_m = (g.decode("ascii") for g in found.groups())
        if month.title() not in _MONTHS:
            return None
        offset = timedelta(hours=int(zone_h), minutes=int(zone_m)) * (-1 if sign == "-" else 1)
        try:
            when = datetime(
                int(year),
                _MONTHS.index(month.title()) + 1,
                int(day),
                int(hour),
                int(minute),
                int(second),
                tzinfo=timezone(offset),
            )
        except ValueError:
            return None
        return when.isoformat()
    return None


def body_text(message: EmailMessage) -> str:
    """The message's plain text: its text part, or its HTML part as text."""
    part = message.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        content = part.get_content()
    except (LookupError, ValueError):
        content = part.get_payload(decode=True).decode("utf-8", errors="replace") if part.get_payload() else ""
    # Never cut at a fixed size: the run's own size check says plainly when a message is too long for an account.
    return to_text(content) if part.get_content_type() == "text/html" else content.strip()


#: The kind of failure each classified refusal is, for the kinds a connector can raise.
_REFUSAL_KINDS = {
    "credentials_refused": "auth",
    "wrong_password": "auth",
    "app_password_needed": "auth",
    "account_locked": "auth",
    "sign_in_method_off": "no_access",
    "server_busy": "outage",
    "secure_connection_failed": "no_access",
    "unknown": "auth",
}
#: The most of the server's own words kept in the problem.
_SAID_MAX = 300


def _refusal(err: imaplib.IMAP4.error, host: str) -> ConnectorError:
    """The error for a refused sign-in: the cause by rules, the advice as a wording key, and the server's own words
    only as quoted text (addresses in them already shortened to their domain)."""
    from engine.connectors.imap_refusal import imap_problem

    problem = imap_problem(_words(err), host)
    said = " ".join(problem.text.split())
    if len(said) > _SAID_MAX:
        said = said[:_SAID_MAX].rstrip() + "…"
    # A server that is only busy refused nothing: the person is never pointed at their password for it.
    what = "the mail server is busy" if problem.kind == "server_busy" else "the mail server refused the sign-in"
    detail = what + (f"; it said \u201c{said}\u201d." if said else ".")
    return ConnectorError(
        _REFUSAL_KINDS[problem.kind],  # type: ignore[arg-type]
        detail,
        advice_key=f"sources.advice.{problem.advice_key}",
    )


def _words(err: imaplib.IMAP4.error) -> str | bytes:
    """The server's own words in an error, as `imaplib` gives them."""
    said = err.args[0] if err.args else ""
    return said if isinstance(said, (str, bytes)) else str(said)


def _dropped(err: imaplib.IMAP4.error, host: str) -> ConnectorError:
    """The error for a connection the server closed before the sign-in was answered: busy when its words say so, else
    only that it stopped answering. Never a refused sign-in: nothing was said of the password."""
    from engine.connectors.imap_refusal import imap_problem

    if imap_problem(_words(err), host).kind == "server_busy":
        return _refusal(err, host)
    return ConnectorError("outage", _STOPPED_ANSWERING)


def _open(settings: MailboxSettings) -> imaplib.IMAP4_SSL:
    """A signed-in connection to the server. Refusals and unreachable servers become connector errors."""
    from engine.connectors import certificate_error
    from engine.secrets import SecretError, resolve_secret
    from engine.tls import trusted

    try:
        password = resolve_secret(settings.password)
    except SecretError as err:
        raise ConnectorError("auth", f"the mailbox password isn't set: {err}") from None
    try:
        server = imaplib.IMAP4_SSL(
            settings.host, settings.port, ssl_context=trusted(), timeout=settings.timeout_seconds
        )
    except ssl.SSLCertVerificationError as err:
        raise certificate_error(err) from None
    except (socket.gaierror, ConnectionError, OSError):
        raise ConnectorError("offline", "couldn't reach the mail server") from None
    except imaplib.IMAP4.error as err:  # it answered the connection with a goodbye, or with no greeting
        raise _dropped(err, settings.host) from None
    try:
        server.login(settings.user, password or "")
    except imaplib.IMAP4.abort as err:  # the line dropped (`abort` is a kind of `error`, so it is caught first)
        _close(server)
        raise _dropped(err, settings.host) from None
    except imaplib.IMAP4.error as err:
        _close(server)
        raise _refusal(err, settings.host) from None
    except (TimeoutError, OSError):
        _close(server)
        raise ConnectorError("outage", _STOPPED_ANSWERING) from None
    return server


def _close(server: imaplib.IMAP4) -> None:
    with contextlib.suppress(imaplib.IMAP4.error, OSError):
        server.logout()


#: Why a message couldn't be read, in the words the person is told; never any of the message's own text.
_UNREADABLE_WHY = {
    "empty": "the server gave no text for it",
    "no_id": "it has no Message-ID",
    "deep": "its parts are nested too deeply to read",
    "other": "it couldn't be read",
    "too_large": "too large to read here",
    "long_address": "its From, To, Cc or Reply-To line is too long to read",
    "closed": "the mail server closed the connection each time it was asked for",
}

_SIZED = re.compile(rb"RFC822\.SIZE\s+(\d+)", re.IGNORECASE)

#: What a read says when the server closed the session part-way through it.
_CLOSED = "the mail server closed the connection part-way through the read"
#: What a read says when the server closed the session, or stopped answering, and the read can only be tried again.
_STOPPED_ANSWERING = "the mail server stopped answering"
#: What a listing of headers says when the server refused a batch of it.
_REFUSED_BATCH = "the mail server refused part of the listing"


class _SessionClosed(imaplib.IMAP4.abort):
    """The server closed the session part-way through a fetch, or stopped answering in it (a BYE, a dropped socket, a
    wait that ran out), with the messages fetched before it. Every message after it is still to read: none of them is
    set aside here."""

    def __init__(self, items: list[SourceItem], unreadable: list[Unreadable]) -> None:
        super().__init__(_CLOSED)
        self.items, self.unreadable = items, unreadable


def _size(server: imaplib.IMAP4, uid: int) -> int | None:
    """The size in bytes the server reports for one message, asked without fetching any text; None when the server gives
    none, so the message is read as if it were within the limit."""
    try:
        status, parts = server.uid("FETCH", str(uid), "(RFC822.SIZE)")
    except imaplib.IMAP4.abort:
        raise  # the session is gone: the read ends, never only this message
    except imaplib.IMAP4.error:
        return None
    if status != "OK":
        return None
    for part in parts or []:
        line = part[0] if isinstance(part, tuple) and part else part
        found = _SIZED.search(line) if isinstance(line, bytes) else None
        if found:
            return int(found.group(1))
    return None


def _fetch(
    server: imaplib.IMAP4,
    uids: Sequence[int],
    max_bytes: int | None = None,
    deadline_seconds: float | None = None,
    done: list[int] | None = None,
    max_address_bytes: int | None = None,
    service: ResultsService | None = None,
) -> tuple[list[SourceItem], list[Unreadable]]:
    """The messages with these UIDs as items, fetched without marking them read, each with when the server says it
    arrived, and those that couldn't be read, each named by its UID with its reason. A message the server says is
    over `max_bytes` is not fetched; it is set aside as too large, and one whose From, To, Cc or Reply-To line is over
    `max_address_bytes` is set aside unparsed. One message that can't be read never stops the others. Two
    messages can carry one Message-ID, so a caller gives each its own key (`_each_its_key`). When `deadline_seconds`
    passes, the rest are left unread (at least one message is always read, so a read always moves); `done` collects
    the UIDs that were dealt with, so a caller can resume. When the server closes the session, `_SessionClosed` carries
    what was fetched before it, and the message it closed on is not in `done`: it and every one after it are still to
    read."""
    items: list[SourceItem] = []
    unreadable: list[Unreadable] = []
    began = time.monotonic()
    for uid in uids:
        if done and deadline_seconds is not None and time.monotonic() - began > deadline_seconds:
            break
        key = f"message {uid}"
        try:
            size = _size(server, uid) if max_bytes else None
            if size is not None and max_bytes and size > max_bytes:
                unreadable.append(Unreadable(key, _UNREADABLE_WHY["too_large"], kind="too_large"))
                if done is not None:
                    done.append(uid)
                continue
            status, parts = server.uid("FETCH", str(uid), "(INTERNALDATE BODY.PEEK[])")
        except (imaplib.IMAP4.abort, OSError):  # the session is gone, not this message: the rest are still to read
            raise _SessionClosed(items, unreadable) from None
        except imaplib.IMAP4.error:  # the server refused this one message: only it is set aside
            unreadable.append(Unreadable(key, _UNREADABLE_WHY["other"]))
            if done is not None:
                done.append(uid)
            continue
        if done is not None:
            done.append(uid)
        raw = next((p[1] for p in parts or [] if isinstance(p, tuple) and len(p) > 1), None)
        if status != "OK" or not raw:
            unreadable.append(Unreadable(key, _UNREADABLE_WHY["empty"]))
            continue
        meta = [p[0] if isinstance(p, tuple) and p else p for p in parts or []]
        try:
            item = message_item(raw, _arrived(*meta), max_address_bytes, service)
        except AddressTooLong:
            unreadable.append(Unreadable(key, _UNREADABLE_WHY["long_address"]))
            continue
        except COMPUTER_FAULTS:  # no fault of the message: the read fails, and the next one takes it
            raise
        except Exception as err:  # a hostile or broken message: whatever it does, only it is set aside
            log_place(log, f"A message ({short_ref(key)}) couldn't be read", err)
            why = "deep" if isinstance(err, RecursionError) else "other"
            unreadable.append(Unreadable(key, _UNREADABLE_WHY[why]))
            continue
        if item is None:
            unreadable.append(Unreadable(key, _UNREADABLE_WHY["no_id"]))
            continue
        items.append(item)
    return items, unreadable


def _each_its_key(items: Sequence[SourceItem]) -> list[SourceItem]:
    """The messages of one read with a key each: a Message-ID an earlier one of them already has gets `#2`, `#3` and so
    on after it, so a later message is never taken for another one's change."""
    used: dict[str, int] = {}
    keyed = []
    for item in items:
        used[item.key] = used.get(item.key, 0) + 1
        keyed.append(replace(item, key=f"{item.key}#{used[item.key]}") if used[item.key] > 1 else item)
    return keyed


def _waiting_ranges(state: dict[str, Any]) -> list[tuple[int, int]]:
    """The UIDs an earlier read saw and left for the next (`waiting` in the state), as (first, last) pairs."""
    return [(int(low), int(high)) for low, high in state.get("waiting") or []]


def _still_waiting(asked: Sequence[tuple[int, int]], held: Sequence[int], left: set[int]) -> list[list[int]]:
    """Where the messages `left` to read are, as ranges of UIDs inside the ranges asked about, oldest first. A range
    runs over neighbours among the messages the folder holds (`held`, sorted), never over one that was dealt with."""
    found: list[list[int]] = []
    for low, high in asked:
        run: list[int] | None = None
        for uid in held:
            if not low <= uid <= high or uid not in left:
                run = None
            elif run is None:
                run = [uid, uid]
                found.append(run)
            else:
                run[1] = uid
    return sorted(found)


def _uid_next(server: imaplib.IMAP4) -> int:
    """The UID the server will give the next message to arrive in the open folder; 0 when it doesn't say."""
    value = (server.response("UIDNEXT")[1] or [b""])[0]
    match = re.search(rb"\d+", value or b"")
    return int(match.group(0)) if match else 0


def read_mailbox(settings: MailboxSettings, state: dict[str, Any], context: ConnectorContext) -> Poll:
    """The folder's new messages, the newest first when there are more than one read takes: the newest `max_per_read`
    are read now, and where the rest are is kept in the state (`waiting`, ranges of UIDs) for the next read, which the
    core makes at once (`watch.more_waits`). `last_uid` is the newest message seen, read or waiting. When the server
    closes the session part-way, what was read before it is handed over with `stopped` set, and the message it closed on
    is noted (`closed_on`): it is asked for last from then on, so it holds up nothing else, and it is set aside as one
    that couldn't be read when the server closes the session on it a second time."""
    server = _open(settings)
    try:
        open_folder(server, settings.folder)
        validity = _validity(server)
        known = state.get("validity") == validity
        last = int(state.get("last_uid", 0)) if known else 0
        # A folder read before is one with a message read, or one noted as read when it held none (`begun`): a read
        # that took nothing from a full folder in an earlier version kept neither, and is begun again.
        first = not last and not (known and state.get("begun"))
        ranges = _waiting_ranges(state) if known else []
        query = "ALL" if first else "UID " + ",".join([*(f"{low}:{high}" for low, high in ranges), f"{last + 1}:*"])
        status, found = server.uid("SEARCH", None, query)
        if status != "OK":
            raise ConnectorError("outage", "the mail server didn't answer the search")
        # `n:*` always names the folder's last message, however old, so what the server gives is held to the question.
        held = sorted({int(u) for u in (found[0] or b"").split()})
        there = [u for u in held if u > last or any(low <= u <= high for low, high in ranges)]
        # An empty folder is noted as read up to the number before its next message, so that one is new when it comes.
        newest = max(last, *there) if there else (max(_uid_next(server) - 1, 0) if first else last)
        if first and len(there) > settings.first_read:
            # The newest by when they arrived: an old message moved back into the folder has a new UID, and taken for
            # new mail it would make the look further back begin before everything that lies between.
            today = (context.now or datetime.now(UTC)).astimezone(UTC).date()
            most = settings.first_read
            there = [u for _, u in _newest_by_time(server, most, _EARLIEST, None, today)] if most else []
        # A message the server closed the session on goes last, so whatever is wrong with it holds up no other.
        closed_on = [u for u in (state.get("closed_on") or []) if known and u in there]
        uids = [u for u in there if u not in closed_on][-settings.max_per_read :][::-1]
        uids += closed_on[: settings.max_per_read - len(uids)]
        done: list[int] = []
        session: imaplib.IMAP4 | None = server
        try:
            items, unreadable = _fetch(
                server,
                uids,
                settings.max_message_mb * 1024 * 1024,
                context.fetch_deadline_seconds,
                done,
                settings.max_address_kb * 1024,
                results_service(settings),
            )
        except _SessionClosed as closed:
            session, items, unreadable = None, closed.items, closed.unreadable
            struck = uids[len(done)]
            if struck in closed_on:
                unreadable.append(Unreadable(f"message {struck}", _UNREADABLE_WHY["closed"]))
                done.append(struck)
            else:
                closed_on.append(struck)
        # Handed over oldest first, so a reply in the same read follows what it answers.
        items = _with_sent_copies(session, settings, _each_its_key(items[::-1]))
        # Every message is either dealt with (one that couldn't be read among them, so it isn't tried on every pass) or
        # still waiting: the ones past the most one read takes, and the ones a read that ended early never reached.
        left = set(there) - set(done)
        waiting = _still_waiting([*ranges, (1 if first else last + 1, newest)], held, left)
        closed_on = [u for u in closed_on if u in left]
        moved: dict[str, Any] = {"validity": validity, "last_uid": newest, "begun": True}
        if first and there and not done:
            moved = {"validity": validity}  # nothing was read of it: the next read is still the folder's first
        elif waiting:
            moved["waiting"] = waiting
        if closed_on:
            moved["closed_on"] = closed_on
        # A first read with as many messages as it may take, or with some left for the next, stopped short of the end.
        capped = first and bool(settings.first_read) and (len(there) >= settings.first_read or bool(waiting))
        return Poll(
            items,
            moved,
            complete=False,
            unreadable=unreadable[::-1],
            capped=capped,
            stopped=ConnectorError("outage", _STOPPED_ANSWERING) if session is None and left else None,
        )
    except (imaplib.IMAP4.abort, TimeoutError, OSError):
        raise ConnectorError("outage", _STOPPED_ANSWERING) from None
    finally:
        _close(server)


def sent_folder(server: Any, settings: MailboxSettings) -> str:
    """The folder sent copies are saved in and read from: the one set, when the mailbox has it; else the one the
    server marks as sent mail (whatever its name, in any language); else the one set, or Sent. When the server
    doesn't list its folders, the one set, or Sent."""
    status, data = server.list()
    if status != "OK":
        return settings.sent_folder or "Sent"
    found = parse_folders(list(data or []))
    return (found.find(settings.sent_folder) if settings.sent_folder else None) or (
        found.sent or settings.sent_folder or "Sent"
    )


def _address_of(written: str | None) -> str:
    """The address in a sender as a message names it, lower case; empty when it names none or several."""
    found = [a for _, a in getaddresses([written or ""]) if a]
    return found[0].strip().lower() if len(found) == 1 else ""


#: At most this many messages a sent-folder search finds are fetched to find the copy of one message.
_SENT_MATCHES = 3


def _with_sent_copies(
    server: imaplib.IMAP4 | None, settings: MailboxSettings, items: list[SourceItem]
) -> list[SourceItem]:
    """The items, with each message from the mailbox's own address whose sender the receiving service proved looked up
    in the sent folder by its Message-ID: one with a copy there becomes that copy (its title, text, participants and
    files, so its words are the ones sent, `in_sent` True), one with none is marked `in_sent` False. Nothing is looked
    up for any other message. With no `server` (the read's own session was closed) one is opened for the look and closed
    after it. When the sent folder can't be read, what wasn't looked up yet stays as read."""
    mine = settings.sender.strip().lower()
    wanted = [
        i
        for i in items
        if mine
        and i.key.endswith(">")  # a Message-ID another message of the same read also has is never matched
        and i.key.isascii()  # a search can only send plain characters: any other id is never looked up, nor proven
        and i.message is not None
        and i.message.sender_verified is True
        and _address_of(i.message.sender) == mine
    ]
    if not wanted:
        return items
    found: dict[str, SourceItem] = {}
    opened: imaplib.IMAP4 | None = None
    try:
        if server is None:
            server = opened = _open(settings)
        status, _ = server.select(folder_argument(server, sent_folder(server, settings)), readonly=True)
        if status != "OK":
            return items
        for item in wanted:
            found[item.key] = _as_sent(server, settings, item, mine)
    except (ConnectorError, imaplib.IMAP4.error, imaplib.IMAP4.abort, TimeoutError, OSError, ValueError):
        log.warning("the sent folder couldn't be searched for the copies of %d messages", len(wanted) - len(found))
    finally:
        if opened is not None:
            _close(opened)
    return [found.get(i.key, i) for i in items]


def _as_sent(server: imaplib.IMAP4, settings: MailboxSettings, item: SourceItem, mine: str) -> SourceItem:
    """A message as the sent folder's copy of it (same Message-ID, from the same address), keeping when and where it
    was received and the receiving service's check; or as read, marked as having no copy there."""
    if item.message is None:
        return item
    status, matched = server.uid("SEARCH", None, "HEADER", "Message-ID", _quoted(item.key))
    uids = [int(u) for u in (matched[0] or b"").split()] if status == "OK" and matched else []
    copies, _ = _fetch(
        server,
        uids[:_SENT_MATCHES],
        settings.max_message_mb * 1024 * 1024,
        max_address_bytes=settings.max_address_kb * 1024,
    )
    copy = next(
        (c for c in copies if c.key == item.key and c.message is not None and _address_of(c.message.sender) == mine),
        None,
    )
    if copy is None or copy.message is None:
        return replace(item, message=replace(item.message, in_sent=False))
    kept = {"received": item.message.received, "unread": item.message.unread, "where": item.message.where}
    return replace(
        copy,
        message=replace(copy.message, **kept, sender_verified=item.message.sender_verified, in_sent=True),
    )


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _imap_day(day: date) -> str:
    return f"{day.day:02d}-{_MONTHS[day.month - 1]}-{day.year}"


#: Where a message is in a folder read by time: when the server received it, then its UID (several can share a time).
_Place = tuple[datetime, int]
#: The time given to every message of a server that says none, which leaves them in the order of their UIDs.
_NO_TIME = datetime.min.replace(tzinfo=UTC)
#: No mail is older than this day.
_EARLIEST = date(1970, 1, 1)
#: How many messages one question about when they were received names.
_TIME_BATCH = 500
#: How many days back the search for a page's newest messages looks first, and how many times further each time after.
_LOOK_DAYS, _LOOK_FURTHER = 1, 3
_UID = re.compile(rb"\bUID (\d+)")


def _uids_of_days(server: imaplib.IMAP4, since: date, before: date | None) -> list[int]:
    """The open folder's messages the server has from the start of `since` up to the start of `before` (None: every
    later one), by UID. The days are the server's own, in its time zone."""
    until = f" BEFORE {_imap_day(before)}" if before is not None else ""
    status, found = server.uid("SEARCH", None, f"SINCE {_imap_day(since)}{until}")
    if status != "OK":
        raise ConnectorError("outage", "the mail server didn't answer the search")
    return sorted(int(u) for u in (found[0] or b"").split())


def _named(uids: Sequence[int]) -> str:
    """These UIDs (sorted) as a fetch names them, neighbours as one range."""
    runs: list[list[int]] = []
    for uid in uids:
        if runs and uid == runs[-1][1] + 1:
            runs[-1][1] = uid
        else:
            runs.append([uid, uid])
    return ",".join(str(low) if low == high else f"{low}:{high}" for low, high in runs)


def _received_times(server: imaplib.IMAP4, uids: Sequence[int]) -> dict[int, datetime]:
    """When the server received each of these messages (sorted by UID), asked in batches with no text. A message it
    gives no time for takes its neighbour's, so none is left out. Empty when it refuses a batch or gives no time at
    all."""
    times: dict[int, datetime] = {}
    for at in range(0, len(uids), _TIME_BATCH):
        batch = uids[at : at + _TIME_BATCH]
        try:
            status, parts = server.uid("FETCH", _named(batch), "(INTERNALDATE)")
        except imaplib.IMAP4.abort:
            raise
        except imaplib.IMAP4.error:
            return {}
        if status != "OK":
            return {}
        for part in parts or []:
            line = part[0] if isinstance(part, tuple) and part else part
            named_as = _UID.search(line) if isinstance(line, bytes) else None
            received = _arrived(line) if named_as else None
            if named_as and received:
                times[int(named_as.group(1))] = datetime.fromisoformat(received).astimezone(UTC)
    if not times:
        return {}
    near = next(times[u] for u in uids if u in times)
    for uid in uids:
        near = times.setdefault(uid, near)
    return times


def _newest_by_time(
    server: imaplib.IMAP4, limit: int, since: date, before: date | None, today: date, below: _Place | None = None
) -> list[_Place]:
    """The newest `limit` messages the open folder received from the day `since` up to the day `before` (UTC days; None:
    every later one), oldest first, and only those before the place `below` when it is given. They go by when the server
    received them, never by UID: a message moved back into the folder gets the newest UID however old it is. The search
    looks through the last days first and further back only while it holds too few, so the times asked for are those of
    about a page of messages, not of the whole folder. A server that gives no times is read in the order of its UIDs."""
    until = before
    if below is not None and below[0] != _NO_TIME:
        day = below[0].date() + timedelta(days=1)
        until = min(until, day) if until is not None else day
    times: dict[int, datetime] = {}
    back = _LOOK_DAYS
    while True:
        start = max(since, (until or today) - timedelta(days=back))
        whole = start <= since
        # The server's days are in its own time zone, so a day more is asked for on each side and the times decide.
        found = _uids_of_days(
            server, start - timedelta(days=1), until + timedelta(days=1) if until is not None else None
        )
        if found and (whole or len(found) >= limit):
            asked = [u for u in found if u not in times]
            times.update(_received_times(server, asked) if asked else {})
            if not all(u in times for u in found):
                places = [(_NO_TIME, u) for u in _uids_of_days(server, since, before)]
                return [p for p in places if below is None or p < below][-limit:]
            places = sorted((times[u], u) for u in found)
            days = [p for p in places if start <= p[0].date() and (until is None or p[0].date() < until)]
            days = [p for p in days if below is None or p < below]
            if whole or len(days) >= limit:
                return days[-limit:]
        elif whole:
            return []
        back *= _LOOK_FURTHER


def count_older(settings: MailboxSettings, since: date, before: date, limit: int, context: ConnectorContext) -> int:
    """How many messages dated from `since` up to `before` a look further back would read, at most `limit`. Reads no
    message and changes nothing."""
    server = _open(settings)
    try:
        open_folder(server, settings.folder)
        return min(len(_uids_of_days(server, since, before)), limit)
    except (imaplib.IMAP4.abort, TimeoutError, OSError):
        raise ConnectorError("outage", _STOPPED_ANSWERING) from None
    finally:
        _close(server)


def _got_to(validity: str, since: date, context: ConnectorContext) -> _Place | None:
    """The place an earlier part of the same read noted when its time ran out (`ReadTimeUp.resume`): everything from it
    on was dealt with. None when there is none, or when the folder isn't the same one or the days begin elsewhere."""
    resume = context.resume or {}
    if resume.get("validity") != validity or resume.get("since") != since.isoformat():
        return None
    below = resume.get("below")
    return (datetime.fromisoformat(below[0]), int(below[1])) if isinstance(below, list) else None


def _time_up(below: _Place, validity: str, since: date) -> ReadTimeUp:
    """The read's own time ran out with everything from the message at `below` on dealt with."""
    return ReadTimeUp({"validity": validity, "since": since.isoformat(), "below": [below[0].isoformat(), below[1]]})


def read_older(settings: MailboxSettings, since: date, before: date, limit: int, context: ConnectorContext) -> Poll:
    """The newest `limit` messages dated from `since` up to `before`, fetched without marking them read, with the ones
    that couldn't be read (too large, say) set aside and named. A read that ran out of its time says where it got to
    (`ReadTimeUp`), and the next one (`context.resume`) fetches nothing it dealt with again."""
    server = _open(settings)
    try:
        open_folder(server, settings.folder)
        validity = _validity(server)  # read once: the client keeps a server's answer only until it is asked for
        places = _newest_by_time(server, limit, since, before, before, _got_to(validity, since, context))[::-1]
        done: list[int] = []
        try:
            items, unreadable = _fetch(
                server,
                [uid for _, uid in places],
                settings.max_message_mb * 1024 * 1024,
                context.fetch_deadline_seconds,
                done,
                settings.max_address_kb * 1024,
                results_service(settings),
            )
        except _SessionClosed as closed:
            # What was fetched stays; the older messages it never reached are the part still to read.
            return Poll(
                _with_sent_copies(None, settings, _each_its_key(closed.items)),
                complete=False,
                unreadable=closed.unreadable,
                stopped=ConnectorError("outage", _CLOSED),
            )
        # Newest first, so a read that ran out of time leaves the oldest unread and the next ask resumes before them.
        stopped = _time_up(places[len(done) - 1], validity, since) if len(done) < len(places) else None
        items = _with_sent_copies(server, settings, _each_its_key(items))
        return Poll(items, complete=False, unreadable=unreadable, stopped=stopped)
    except (imaplib.IMAP4.abort, TimeoutError, OSError):
        raise ConnectorError("outage", _STOPPED_ANSWERING) from None
    finally:
        _close(server)


_HEADER_FIELDS = "FROM TO CC DATE SUBJECT MESSAGE-ID IN-REPLY-TO REFERENCES LIST-UNSUBSCRIBE PRECEDENCE"
_HEADER_BATCH = 200


def header_item(
    raw: bytes, seen: bool, arrived: str | None = None, max_address_bytes: int | None = None
) -> SourceItem | None:
    """A message's header alone as an item: the same key, sender, participants, bulk mark and time received a full
    read gives (`arrived`, when the server says it arrived; else the Date header), the subject as its title, whether
    it was opened, and no text, no files and no check of the sender (its headers aren't asked for). None when it has no
    Message-ID. Raises `AddressTooLong` as `message_item` does, before parsing."""
    if address_too_long(raw, ADDRESS_MAX_KB * 1024 if max_address_bytes is None else max_address_bytes):
        raise AddressTooLong("an address line is too long")
    message = email.message_from_bytes(raw, policy=BoundedPolicy())
    key = _own_id(message)
    if not key:
        return None
    read = {name: raw_headers(message, name) for name in ("From", "To", "Cc")}
    read["Date"] = message.get_all("Date") or []
    subject = " ".join(decoded_header(" ".join(raw_headers(message, "Subject")[:1])).split()) or "(no subject)"
    sender = (written_addresses(read["From"][:1]) if read["From"] else "") or None
    date_written = str(read["Date"][0]) if read["Date"] else ""
    details = MessageDetails(
        sender=sender,
        received=arrived or _received(date_written),
        bulk=is_bulk(message),
        participants=_participants(read["To"], read["Cc"]),
        unread=not seen,
        where="inbox",
        message_id=key,
        references=_references(message, key),
    )
    return SourceItem(key, subject[:200], "", sender, date_written or None, message=details)


def read_headers(
    settings: MailboxSettings, since: date, before: date, limit: int, context: ConnectorContext
) -> list[SourceItem]:
    """The headers of the newest `limit` messages in the folder that arrived from `since` up to `before`, fetched with
    IMAP's own header fetch: no text, no files, nothing marked read. A message whose header can't be read, or that has
    no Message-ID, is left out and the next older one takes its place. When the server refuses a batch or closes the
    session after the first, what was read comes back as a `Poll` that says it stopped, so the listing carries on later
    from the oldest header read; never as if it were all."""
    server = _open(settings)
    try:
        open_folder(server, settings.folder)
        validity = _validity(server)
        places = _newest_by_time(server, limit, since, before, before, _got_to(validity, since, context))
        items: list[SourceItem] = []
        began = time.monotonic()
        deadline = context.fetch_deadline_seconds
        stopped: ConnectorError | None = None
        room = limit
        got_to: _Place | None = None  # everything from this message on was dealt with
        while places and stopped is None:
            # Newest batch first: a read out of time leaves the oldest unread, and the next ask resumes before them.
            for end in range(len(places), 0, -_HEADER_BATCH):
                if items and got_to and deadline is not None and time.monotonic() - began > deadline:
                    stopped = _time_up(got_to, validity, since)
                    break
                batch = sorted(uid for _, uid in places[max(0, end - _HEADER_BATCH) : end])
                try:
                    status, parts = server.uid(
                        "FETCH",
                        ",".join(str(u) for u in batch),
                        f"(FLAGS INTERNALDATE BODY.PEEK[HEADER.FIELDS ({_HEADER_FIELDS})])",
                    )
                except imaplib.IMAP4.abort:  # the session is gone (`abort` is a kind of `error`, so it is caught first)
                    if not items:
                        raise
                    stopped = ConnectorError("outage", _CLOSED)  # the older batches are still to read
                    break
                except imaplib.IMAP4.error:
                    stopped = ConnectorError("outage", _REFUSED_BATCH)  # this batch and older ones are still to read
                    break
                if status != "OK":
                    stopped = ConnectorError("outage", _REFUSED_BATCH)
                    break
                listed = list(parts or [])
                for at, part in enumerate(listed):
                    if not (isinstance(part, tuple) and len(part) > 1 and isinstance(part[0], bytes)):
                        continue
                    # A server may say the flags before the header's text or after it, in the bytes closing the answer.
                    after = listed[at + 1] if at + 1 < len(listed) and isinstance(listed[at + 1], bytes) else b""
                    try:
                        item = header_item(
                            part[1],
                            b"\\Seen" in part[0] or b"\\Seen" in after,
                            _arrived(part[0], after),
                            settings.max_address_kb * 1024,
                        )
                    except Exception as err:  # a broken header only leaves that one message out
                        log.warning("A message header couldn't be read: %s", type(err).__name__)
                        continue
                    if item is not None:
                        items.append(item)
                got_to = places[max(0, end - _HEADER_BATCH)]
            # A message with no Message-ID has no header to keep. The next older one takes its place, so a page is short
            # only when the folder has no more: the caller ends the listing at a short page.
            short = limit - len(items)
            if stopped is not None or len(places) < room or short <= 0:
                break
            room = short
            try:
                places = _newest_by_time(server, room, since, before, before, places[0])
            except (imaplib.IMAP4.abort, OSError):
                if not items:
                    raise
                stopped = ConnectorError("outage", _CLOSED)  # what was read stays; the older ones are still to read
        items = _each_its_key(items)
        return Poll(items, complete=False, stopped=stopped) if stopped else items
    except (imaplib.IMAP4.abort, TimeoutError, OSError):
        raise ConnectorError("outage", _STOPPED_ANSWERING) from None
    finally:
        _close(server)


@dataclass(frozen=True)
class Folders:
    """The folders of a mailbox that can be read, the one the server marks as the sent mail, the one it marks as the
    archive and the one it marks as holding all mail (each None when it marks none), all in their real spelling.
    `given` is each name exactly as the server gave it, where that isn't its real spelling."""

    names: tuple[str, ...]
    sent: str | None
    archive: str | None = None
    all_mail: str | None = None
    given: Mapping[str, str] = field(default_factory=dict)

    def find(self, name: str) -> str | None:
        """The real spelling of the folder a name stands for: its real name, or the form the server gave it in, which
        an earlier version saved. None when the mailbox has no such folder."""
        if name in self.names:
            return name
        return next((real for real, raw in self.given.items() if raw == name), None)


_LISTED = re.compile(rb'^\((?P<flags>[^)]*)\) (?:"(?:[^"\\]|\\.)*"|NIL) (?P<name>"(?:[^"\\]|\\.)*"|\S+)\s*$')


def parse_folders(lines: list[Any]) -> Folders:
    """The folders in a server's LIST answer. A folder flagged as not selectable is left out; the one flagged `\\Sent`
    (the server's own word for the sent mail, where it gives one) is the sent folder, the one flagged `\\Archive` the
    archive and the one flagged `\\All` the folder that holds all mail. A name the server sends apart from its line (a
    literal, for characters a quoted name can't hold) is read like any other."""
    names: list[str] = []
    sent: str | None = None
    archive: str | None = None
    all_mail: str | None = None
    given: dict[str, str] = {}
    for line in lines:
        literal = isinstance(line, tuple) and len(line) == 2 and all(isinstance(part, bytes) for part in line)
        found = _LISTED.match(line[0] if literal else line) if literal or isinstance(line, bytes) else None
        if found is None:
            continue
        flags = {f.lower() for f in found["flags"].decode("ascii", "replace").split()}
        raw = (line[1] if literal else found["name"]).decode("utf-8", "replace")
        if raw.startswith('"') and not literal:
            raw = re.sub(r"\\(.)", r"\1", raw[1:-1])
        if "\\noselect" in flags or "\\nonexistent" in flags:
            continue
        name = spelled(raw)
        if raw != name:
            given.setdefault(name, raw)
        names.append(name)
        if "\\sent" in flags and sent is None:
            sent = name
        if "\\archive" in flags and archive is None:
            archive = name
        if "\\all" in flags and all_mail is None:
            all_mail = name
    return Folders(tuple(names), sent, archive, all_mail, given)


def find_sent(found: Folders, names: Sequence[str] = ()) -> str | None:
    """The folder that holds the person's sent mail: the one the server marks as sent mail, else the first of `names`
    (ignoring capitals) that the mailbox has, in the order given. None when neither is there."""
    if found.sent is not None:
        return found.sent
    have = {n.lower(): n for n in found.names}
    return next((have[n.lower()] for n in names if n.lower() in have), None)


def list_folders(settings: MailboxSettings) -> Folders:
    """The mailbox's folders, read without changing anything there."""
    server = _open(settings)
    try:
        status, data = server.list()
        if status != "OK":
            raise ConnectorError("outage", "the mail server didn't list its folders")
        return parse_folders(list(data or []))
    except (imaplib.IMAP4.abort, imaplib.IMAP4.error, TimeoutError, OSError):
        raise ConnectorError("outage", _STOPPED_ANSWERING) from None
    finally:
        _close(server)


#: The response code at the start of a server's answer (RFC 3501 7.1, RFC 5530), such as `[NONEXISTENT]`.
_RESPONSE_CODE = re.compile(rb"^\s*\[([A-Za-z0-9.-]+)")


def _answer_text(data: Any) -> bytes:
    """The first line of a server's answer; empty when there is none."""
    first = data[0] if isinstance(data, (list, tuple)) and data else data
    if isinstance(first, str):
        return first.encode("utf-8", "replace")
    return first if isinstance(first, bytes) else b""


def response_code(data: Any) -> str:
    """The response code a server's tagged answer starts with, in capitals; empty when it gives none. Only the code is
    read, never the words after it."""
    found = _RESPONSE_CODE.match(_answer_text(data))
    return found.group(1).decode("ascii").upper() if found else ""


#: A response code as servers write them: one short word of capitals.
_CODE_WORD = re.compile(rb"\[([A-Z][A-Z-]{1,24})[\] ]")


def kept_code(data: Any) -> str | None:
    """The response code of a server's answer as the log and the read's record keep it: a short word of capitals as it
    is, anything else in its place as `other`, so no word of the server's own is kept. None when it gives no code."""
    text = _answer_text(data).lstrip()
    if not text.startswith(b"["):
        return None
    found = _CODE_WORD.match(text)
    return found.group(1).decode("ascii") if found else "other"


def _folders_now(server: Any) -> Folders | None:
    """The folders of an open mailbox; None when the server doesn't list them."""
    try:
        status, data = server.list()
    except (imaplib.IMAP4.error, AttributeError):
        return None
    return parse_folders(list(data or [])) if status == "OK" else None


def _listed(server: Any, folder: str) -> bool | None:
    """Whether the server's listing holds the folder; None when the server doesn't list its folders."""
    if folder.upper() == "INBOX":
        return True
    found = _folders_now(server)
    return None if found is None else found.find(folder) is not None


def open_folder(server: Any, folder: str, *, readonly: bool = True) -> None:
    """Open a folder, or raise. The folder is missing (`not_found`) only when the server says so with its
    `[NONEXISTENT]` code, or answers no with no code at all and its listing doesn't hold the folder. Any other no (a
    folder the server can't open just now, a label it has only just made) is an `outage`, tried again at the next read.
    Decided from the server's response code and its listing, never from its words. The code is the error's `reason`, so
    the log and the read's record show which answer it was."""
    status, data = server.select(folder_argument(server, folder), readonly=readonly)
    if status == "OK":
        return
    code = response_code(data)
    if code == "NONEXISTENT" or (not code and _listed(server, folder) is False):
        raise ConnectorError("not_found", f"there is no folder {spelled(folder)}", reason=kept_code(data))
    raise ConnectorError(
        "outage", f"the mail server didn't open the folder {spelled(folder)} just now", reason=kept_code(data)
    )


def _quoted(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def folder_argument(server: Any, folder: str) -> str | bytes:
    """A folder's name as a command to the server carries it. One that isn't plain English goes exactly as the server's
    own listing gave it, whether it is asked for by its real spelling or by the encoded form an earlier version saved;
    one the listing doesn't hold (or no listing) goes encoded."""
    if is_plain(folder):
        return _quoted(folder)
    listed = _folders_now(server)
    real = listed.find(folder) if listed is not None else None
    name = encoded(spelled(folder)) if listed is None or real is None else listed.given.get(real, real)
    sent = _quoted(name)
    return sent if sent.isascii() else sent.encode("utf-8")


def _validity(server: imaplib.IMAP4) -> str:
    """The folder's UIDVALIDITY: when it changes, UIDs start over and the last one seen means nothing."""
    response = server.response("UIDVALIDITY")[1]
    value = response[0] if response else b""
    match = re.search(rb"\d+", value or b"")
    return match.group(0).decode() if match else ""
