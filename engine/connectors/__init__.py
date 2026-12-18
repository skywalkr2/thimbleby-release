"""Connectors: where the assistant reads from (design 6.2). A connector lists what a source holds now; the watcher
(6.4) compares that with what it saw last time and hands in what is new, changed or gone.

The core ships a folder connector and a stand-in for tests; plugins add others (`registrar.connector`). A connector
returns plain data and raises `ConnectorError` with a kind: `auth` (sign in again), `no_access`, `not_found`,
`outage` (the service is failing) or `offline` (no network here, which is never an outage and files nothing).
"""

from __future__ import annotations

import base64
import fnmatch
import logging
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from engine.extract import media_type_of, reader_for

ErrorKind = Literal["auth", "no_access", "not_found", "outage", "offline", "throttled"]
#: What a connector can say it reads, for the screens that offer mail and calendar services.
ReadKind = Literal["mail", "calendar"]

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class EventPerson:
    """Someone on a calendar event. `address`: their address, without `mailto:`. `name`: as the calendar names them.
    `response`: their answer to the invitation as the service says it, in lower case (accepted, declined, tentative,
    needs-action, delegated); None when it says none."""

    address: str | None = None
    name: str | None = None
    response: str | None = None


@dataclass(frozen=True)
class EventOccurrence:
    """One date of a repeating event the connector expanded. `start` and `end`: as on `EventDetails`. `was`: the
    start it had in the series before it was moved, set only for a moved date (the series' own date is the date's
    identity, so a moved date is still the same one). `cancelled`: this date was called off. `title`, `where`: what
    differs from the series for a changed date; None for the series' own. `sequence`: the revision number the
    organizer gave a changed date (its iCalendar SEQUENCE); None for a date the series' own revision covers."""

    start: str
    end: str | None = None
    was: str | None = None
    cancelled: bool = False
    title: str | None = None
    where: str | None = None
    sequence: int | None = None


@dataclass(frozen=True)
class EventDetails:
    """What a calendar item is, for the day's agenda. `start` and `end`: ISO 8601 date-times with their offset
    (`2026-03-02T09:30:00+01:00` or `...Z`), or plain dates (`2026-03-02`) with `all_day`; an all-day `end` is the day
    after the last day, as calendars write it. `where`: the place or the meeting address, as the service says.
    `cancelled`: the organizer called it off. `repeats`: the repeat rule as the service wrote it, for an item that
    stands for a series; with `occurrences` empty the agenda can't place its dates. `occurrences`: the dates of a
    series the connector expanded over its window (the first in `start` and `end`), each with its own start and end,
    so the agenda shows every date and a changed or called-off date touches only that date. `organizer` and
    `attendees`: who invited and who is asked. `method`: how the calendar says the event was sent (`REQUEST` for an
    invitation). `notes`: plain sentences about how the event was read that the person should see (a repeat rule
    that wasn't understood, a time zone that was guessed). `entries`: ask the core to keep each date as a calendar
    entry of its own (with its attendees), so a promise can be due at it and move with it. `described`: whether the
    event has a description; None when the connector can't say, which the core counts as described. An entry with
    nobody else invited and `described` False is a plain one: the rules file it without the assistant reading it.
    `uid`: the invitation's own identity, its iCalendar UID, which every calendar that holds the same invitation
    gives it the same (each calendar's own id for it differs). Two accounts that hold one invitation then show it once.
    Left out, an item is never taken for the same as another. `sequence`: the revision number the organizer gave the
    event (its iCalendar SEQUENCE), which rises each time they change it; an answer to the invitation echoes it, and
    a newer revision ends a yes given to an answer to the older one. None when the source doesn't say, never a guess."""

    start: str
    end: str | None = None
    all_day: bool = False
    where: str | None = None
    cancelled: bool = False
    repeats: str | None = None
    occurrences: tuple[EventOccurrence, ...] = ()
    organizer: EventPerson | None = None
    attendees: tuple[EventPerson, ...] = ()
    method: str | None = None
    notes: tuple[str, ...] = ()
    entries: bool = False
    described: bool | None = None
    uid: str | None = None
    sequence: int | None = None

    @staticmethod
    def from_dict(data: dict[str, Any]) -> EventDetails:
        """The details as the snapshot keeps them (nested values as plain data) back as they were handed in."""
        organizer = data.get("organizer")
        return EventDetails(
            **{
                **data,
                "occurrences": tuple(EventOccurrence(**o) for o in data.get("occurrences") or ()),
                "organizer": EventPerson(**organizer) if organizer else None,
                "attendees": tuple(EventPerson(**a) for a in data.get("attendees") or ()),
                "notes": tuple(data.get("notes") or ()),
            }
        )


#: The places a message can have been when it was read (`MessageDetails.where`).
MESSAGE_PLACES = ("inbox", "archived", "deleted")


@dataclass(frozen=True)
class MessageDetails:
    """What a mail item is, for the day's inbox. `sender`: who it is from, as the service names them, with the address
    in angle brackets when it has one (`Name <name@example.com>`), which sender rules read. `received`: an ISO 8601
    date-time with its offset. `unread`: whether the person hasn't opened it yet, when the service says. `bulk`:
    whether the message says it was sent to many (it has a list-unsubscribe header, or a bulk or list precedence),
    None when the connector can't tell. `categories`: the service's own categories or labels for it, as read and in
    lower case (promotions, social, say); empty when it has none or doesn't say. `participants`: everyone else on the
    message (the people it was sent to, and those copied), each as the service names them, with the address in angle
    brackets when it has one; empty when there are none or the service doesn't say. A first name in the text means
    the person of that name who is on the message. `message_id`: the message's own `Message-ID` header, which every
    mailbox that holds a copy of it has the same (each mailbox's own id for it differs). `references`: the `Message-ID`s
    of the messages it follows in its thread, as its `References` and `In-Reply-To` headers give them. Two mailboxes
    that hold messages of one thread (they share a `message_id` or a reference) show that thread once. Left out, a
    message is never taken for the same as another. `where`: where the message was when it was read, `"inbox"`,
    `"archived"` or `"deleted"` (None when the connector doesn't say). A deleted or archived message is read in full
    like any other: the core never skips it, sets it aside or lowers it for that reason, and its packets only tell the
    assistant, as context about the person's habits."""

    sender: str | None = None
    received: str | None = None
    unread: bool | None = None
    bulk: bool | None = None
    categories: tuple[str, ...] = ()
    participants: tuple[str, ...] = ()
    message_id: str | None = None
    references: tuple[str, ...] = ()
    where: str | None = None


@dataclass(frozen=True)
class ItemFile:
    """A file an item carries (a mail's attachment, a document in a folder). `name`: its file name. `media_type`: its
    type as the service says it; when that is missing or generic, the name's ending decides. `data`: its bytes. The
    core reads it as text with its readers (a plugin's reader for the type first), cuts the text at the configured
    size and adds it to the item's text, so a connector never parses a file and hands over what it has."""

    name: str
    media_type: str
    data: bytes


@dataclass(frozen=True)
class SourceItem:
    """One thing a source holds. `key`: stable within the source (a message or event id), so the same thing read
    again is compared with what was seen. `title`: one line naming it. `text`: everything the assistant should read
    about it now, as plain text; a change is a change in this text. `author`: who changed it last, as the service
    names them (triage rules compare it with `workspace.our_accounts`). `changed_at`: when, as the service says it.
    `link`: where the person can open it. `event` or `message` (at most one): what it is, for a calendar item or a
    mail item, so Today can show the day's agenda and what came in; the text still says everything the assistant
    reads. `files`: the files it carries (attachments), which the core reads and adds to the text."""

    key: str
    title: str
    text: str
    author: str | None = None
    changed_at: str | None = None
    link: str | None = None
    event: EventDetails | None = None
    message: MessageDetails | None = None
    files: tuple[ItemFile, ...] = ()


@dataclass(frozen=True)
class Unreadable:
    """One thing a source holds that the connector couldn't read. `key`: how the service names it (or where it is in
    the listing), never its content. `reason`: why, in plain words, without any of the item's own text. `kind`: what
    sort of fault it is where the core counts it apart (`"too_large"`: the item is over what can be read here), None
    for any other reason."""

    key: str
    reason: str
    kind: str | None = None


#: The kinds of skipped item the core counts apart; any other reason is counted as `OTHER_SKIPPED`.
SKIPPED_KINDS = ("too_large",)
OTHER_SKIPPED = "other"


def skipped_counts(unreadable: Sequence[Unreadable]) -> dict[str, int]:
    """How many of the unreadable items each kind of fault accounts for: a kind the core knows by its name, any other
    under `OTHER_SKIPPED`. Kinds with none are left out, so an empty answer says nothing was skipped."""
    counts: dict[str, int] = {}
    for item in unreadable:
        name = item.kind if item.kind in SKIPPED_KINDS else OTHER_SKIPPED
        counts[name] = counts.get(name, 0) + 1
    return counts


def unreadable_dicts(unreadable: Sequence[Unreadable]) -> list[dict[str, str]]:
    """The unreadable items as a read records them: key and reason, and the kind where there is one."""
    return [{"key": u.key, "reason": u.reason, **({"kind": u.kind} if u.kind else {})} for u in unreadable]


@dataclass
class Poll:
    """What a source holds now. `items`: what it lists. `complete`: True when the list is everything, so an item
    missing from it is gone; False when it is only what changed since `state`. `removed`: keys the service says are
    gone, for a read that lists only changes (handed in like an item missing from a complete read, when the source
    reports removals). `state`: kept and given back on the next read (a change marker, say); a read that fails keeps
    the state of the last read that worked. `unreadable`: the things the connector listed but couldn't read, each
    with its reason; the read moves past them (a read that lists only changes moves its state past them too), they are
    recorded on the read, and the person is told, so one bad item never stops the rest being read. `capped`: True when
    this source will not hand in the rest of its first window, because the first read stopped for good at a limit; a
    first read that queues its window and brings the rest in on later polls is not capped. `generated_at`: when the
    source's own data was made, as an ISO 8601 date-time with its offset, for a source that says (a copy of a calendar
    a file holds, a service's last-modified time); left out when the source holds no such time, so a source that is
    quiet is never taken for an old one. Data older than the source's normal refresh (`data_fresh_hours`) is told to
    the person as old, never read as "no changes"; set it only to a time the source itself gives, never to the time of
    the read. `stopped`: for the `older` and `headers` functions only, a `ConnectorError` that cut the read short after
    `items` were read: the core keeps the items, notes the stop (a throttled one carries on after its `retry_after`
    seconds, other kinds after the setting's wait) and asks again for what is older than the oldest item it holds,
    where raising would throw the items away. A `Poll` from `poll` that carries it is refused."""

    items: list[SourceItem]
    state: dict[str, Any] = field(default_factory=dict)
    complete: bool = True
    removed: list[str] = field(default_factory=list)
    unreadable: list[Unreadable] = field(default_factory=list)
    capped: bool = False
    generated_at: str | None = None
    stopped: ConnectorError | None = None


@dataclass(frozen=True)
class OlderCount:
    """How many older items a connector's `older_count` found. `estimate`: True when the number is the service's own
    rough figure, not a count of items, so the screens say "about" and the cost they show follows."""

    count: int
    estimate: bool = False


#: The most of a service's own reply a connector error keeps: enough to read a long one whole behind Show details.
DETAIL_MAX = 4000


def _reason_code(reason: str | None) -> str | None:
    import re

    return reason if isinstance(reason, str) and re.fullmatch(r"[A-Za-z0-9_.\-]{1,40}", reason) else None


class ConnectorError(Exception):
    """Why a read failed. `kind`: auth (sign in again), no_access, not_found, outage (the service is failing),
    offline (no network here: never counted as a failure), or throttled (the service asked to wait: `retry_after`
    seconds; the source isn't read again before then, and it isn't counted as a failure). When the web client raised
    it from an answer, `status`, `headers` and `body` (its text, at most 20 KB) are the service's own, and `json()`
    parses the body, so a connector can read the service's error code and raise a better kind itself. `advice_key`
    names, in the screen's wording sheet, a sentence that says what the person should do about it (it replaces the
    kind's usual advice); leave it out to use the kind's. `reason` is the service's short error code, if the connector
    read one (letters, digits, `_`, `-` and `.`, at most 40; anything else is dropped, never the service's free text);
    it is kept on the run record beside the status and the wait."""

    def __init__(
        self,
        kind: ErrorKind,
        detail: str = "",
        *,
        retry_after: float | None = None,
        status: int | None = None,
        headers: dict[str, str] | None = None,
        body: str | None = None,
        advice_key: str | None = None,
        reason: str | None = None,
    ):
        self.kind = kind
        self.advice_key = advice_key
        self.reason = _reason_code(reason)
        self.detail = detail[:DETAIL_MAX]
        self.retry_after = retry_after
        self.status = status
        self.headers = dict(headers or {})
        self.body = body[:20_000] if body is not None else None
        super().__init__(f"{kind}: {self.detail}" if self.detail else kind)

    def json(self) -> Any:
        """The answer's body as JSON, or None when it isn't any."""
        import json

        try:
            return json.loads(self.body) if self.body else None
        except ValueError:
            return None


def checked_poll(poll: Any) -> Poll:
    """A connector's answer, checked the way the watcher reads it. Raises ValueError with what is wrong."""
    if not isinstance(poll, Poll):
        raise ValueError("poll must return a Poll")
    for item in poll.items:
        if not isinstance(item, SourceItem):
            raise ValueError("a Poll's items are SourceItems")
        if not all(isinstance(v, str) for v in (item.key, item.title, item.text)) or not item.key:
            raise ValueError("a SourceItem has a key, a title and its text, all text")
        _check_details(item)
        _check_files(item)
    if poll.stopped is not None and not isinstance(poll.stopped, ConnectorError):
        raise ValueError("a Poll's stopped is a ConnectorError, or None")
    if not isinstance(poll.state, dict):
        raise ValueError("a Poll's state is a dict")
    if not isinstance(poll.capped, bool):
        raise ValueError("a Poll's capped is True or False")
    if poll.generated_at is not None:
        try:
            _aware(poll.generated_at)
        except (TypeError, ValueError):
            raise ValueError("a Poll's generated_at is a date-time with its offset, or None") from None
    if not all(isinstance(k, str) and k for k in poll.removed):
        raise ValueError("a Poll's removed lists keys")
    if poll.complete and poll.removed:
        raise ValueError("only a read that lists changes (complete=False) names removed keys")
    if not all(isinstance(u, Unreadable) and u.key and u.reason for u in poll.unreadable):
        raise ValueError("a Poll's unreadable lists Unreadable items, each with a key and a reason")
    if not all(u.kind is None or (isinstance(u.kind, str) and u.kind) for u in poll.unreadable):
        raise ValueError("an Unreadable's kind is text, or None")
    keys = [i.key for i in poll.items]
    if len(keys) != len(set(keys)):
        raise ValueError("a Poll lists each key once")
    return poll


def _check_files(item: SourceItem) -> None:
    if not isinstance(item.files, (tuple, list)):
        raise ValueError(f"item {item.key!r}: files is a list of ItemFile")
    for file in item.files:
        if not isinstance(file, ItemFile):
            raise ValueError(f"item {item.key!r}: files is a list of ItemFile")
        if not isinstance(file.name, str) or not isinstance(file.media_type, str) or not isinstance(file.data, bytes):
            raise ValueError(f"item {item.key!r}: a file has a name and a media type (text) and its data (bytes)")


def moment(value: str, *, all_day: bool = False) -> datetime | date:
    """An ISO 8601 date-time with its offset, or with `all_day` a plain date. Raises ValueError otherwise."""
    if all_day:
        return date.fromisoformat(value) if len(value) == 10 else _aware(value).date()
    return _aware(value)


def _aware(value: str) -> datetime:
    when = datetime.fromisoformat(value.replace("Z", "+00:00") if value.endswith("Z") else value)
    if when.tzinfo is None:
        raise ValueError(f"{value!r} has no offset; write it as 2026-03-02T09:30:00+01:00 or ...Z")
    return when


def _check_event_people(key: str, event: EventDetails) -> None:
    people = [*event.attendees, *([event.organizer] if event.organizer is not None else [])]
    if not isinstance(event.attendees, (tuple, list)) or not all(isinstance(p, EventPerson) for p in people):
        raise ValueError(f"event {key!r}: attendees is a list of EventPerson, and organizer an EventPerson")
    if not isinstance(event.occurrences, (tuple, list)) or not all(
        isinstance(o, EventOccurrence) for o in event.occurrences
    ):
        raise ValueError(f"event {key!r}: occurrences is a list of EventOccurrence")
    for occurrence in event.occurrences:
        try:
            moment(occurrence.start, all_day=event.all_day)
            if occurrence.end:
                moment(occurrence.end, all_day=event.all_day)
        except (TypeError, ValueError) as err:
            raise ValueError(f"event {key!r}: an occurrence: {err}") from None
    if not isinstance(event.notes, (tuple, list)) or not all(isinstance(n, str) for n in event.notes):
        raise ValueError(f"event {key!r}: notes is a list of text")


def _check_details(item: SourceItem) -> None:
    if item.event is not None and item.message is not None:
        raise ValueError(f"item {item.key!r} is an event or a message, not both")
    if item.event is not None:
        event = item.event
        if not isinstance(event, EventDetails):
            raise ValueError("a SourceItem's event is an EventDetails")
        try:
            start = moment(event.start, all_day=event.all_day)
            end = moment(event.end, all_day=event.all_day) if event.end else None
        except (TypeError, ValueError) as err:
            raise ValueError(f"event {item.key!r}: {err}") from None
        if end is not None and end < start:
            raise ValueError(f"event {item.key!r} ends before it starts")
        _check_event_people(item.key, event)
    if item.message is not None:
        if not isinstance(item.message, MessageDetails):
            raise ValueError("a SourceItem's message is a MessageDetails")
        if item.message.received:
            try:
                _aware(item.message.received)
            except (TypeError, ValueError) as err:
                raise ValueError(f"message {item.key!r}: {err}") from None
        if item.message.bulk is not None and not isinstance(item.message.bulk, bool):
            raise ValueError(f"message {item.key!r}: bulk is true, false or left out")
        categories = item.message.categories
        if not isinstance(categories, (tuple, list)) or not all(isinstance(c, str) for c in categories):
            raise ValueError(f"message {item.key!r}: categories is a list of text")
        participants = item.message.participants
        if not isinstance(participants, (tuple, list)) or not all(isinstance(p, str) for p in participants):
            raise ValueError(f"message {item.key!r}: participants is a list of text")


@dataclass(frozen=True)
class FirstWindow:
    """The window the core takes in on a source's first read, so a read need not fetch what the core would drop.
    `since` is the start of the window and `days` how many days it looks back (the source's `first_run_days`, never
    more than `max_days`); `max_days` is the furthest back a first read may reach and `max_items` the most messages it
    hands in. These are the values the core applies, never a suggestion."""

    since: datetime
    days: int
    max_days: int
    max_items: int


@dataclass(frozen=True)
class ConnectorContext:
    """What a connector's read gets besides its settings: the workspace's folder (for paths relative to it), and for
    a plugin that declares them, a web client limited to its `requires.network` hosts and its declared secrets."""

    workspace_root: Path
    web: Any = None  # engine.net.WebClient, or None when the connector may not reach the network
    secret: Callable[[str], str | None] | None = None  # a declared secret's value, or None when it isn't set
    keep_secret: Callable[[str, str], None] | None = None  # keep a declared secret (a refreshed token) on this computer
    access_token: Callable[[str], str] | None = None  # a current token for one of the plugin's own sign-ins
    granted: Callable[[str], set[str]] | None = None  # the scopes the person allowed for one of its sign-ins
    #: The address of the account of the plugin's sign-in this source reads with (read-only): what the source names,
    #: else the one account signed in. None when none is signed in, or several are and none is named.
    account: str | None = None
    #: The moment of this read, and the person's time zone (an IANA name), for the core's own connectors: a window
    #: and times with no zone are read against them. Not given to a plugin's connector.
    now: datetime | None = None
    timezone: str | None = None
    #: The app is hosted, so a core connector doesn't read files from the computer it runs on.
    hosted: bool = False
    #: How long a core connector may spend fetching one batch before it stops and leaves the rest for the next read.
    fetch_deadline_seconds: float | None = None
    #: The window of a source's first read, when this read is that first one and the source takes in quietly
    #: (`first_run: intake`); None on every later read and for any other first-read mode.
    first_window: FirstWindow | None = None


@dataclass(frozen=True)
class Connector:
    name: str
    label: str
    settings: type[BaseModel]
    poll: Callable[[Any, dict[str, Any], ConnectorContext], Poll]
    network: bool = False
    #: A kind made for tests and fixtures: sources already set up with it still read and show, but it is not offered
    #: to a person adding a source.
    test_only: bool = False
    #: What the connector reads, when it says: "mail" or "calendar". Left out, the kind is guessed from its name.
    reads: ReadKind | None = None
    #: A plugin's connector that can be asked for items older than its first read took (a look further back):
    #: `older(settings, since, before, max_items, context)` returns the newest `max_items` items dated from `since` up
    #: to `before`, and `older_count(...)` optionally says how many there are, reading none of them.
    older: Callable[..., Any] | None = None
    older_count: Callable[..., Any] | None = None
    #: A plugin's mail connector that can list message headers alone for a first sign-in's year:
    #: `headers(settings, since, before, max_items, context)` returns the newest `max_items` items (details and title,
    #: no text) dated from `since` up to `before`.
    headers: Callable[..., Any] | None = None


#: Words in a connector's name (the part after the add-on's name) that say what kind of thing it reads. Used only for a
#: connector that doesn't declare what it reads.
READS_WORDS: dict[str, tuple[str, ...]] = {
    "mail": ("mail", "mailbox", "email", "inbox"),
    "calendar": ("calendar",),
}

_guessed: set[str] = set()


def declared_reads(connectors: Mapping[str, Connector]) -> dict[str, str | None]:
    """What each of these connectors says it reads (None for one that doesn't say), by name."""
    return {name: connector.reads for name, connector in connectors.items()}


def reads(connector: str, declared: Mapping[str, str | None] | None = None) -> list[str]:
    """What a connector reads: "mail" or "calendar", or nothing for any other kind. The declaration comes first
    (`declared` maps a connector's name to what it says it reads: a registered connector's `reads`, or a manifest's
    `provides.connector_reads`). A connector that says nothing is read by its name, and a match is logged once, since
    the connector should say so itself."""
    said = (declared or {}).get(connector)
    if said:
        return [said]
    last = connector.rsplit("/", 1)[-1].lower()
    guessed = [kind for kind, words in READS_WORDS.items() if last in words]
    if guessed and connector not in _guessed:
        _guessed.add(connector)
        log.warning("Connector %s doesn't declare what it reads; guessed %s from its name", connector, guessed[0])
    return guessed


# ---- the folder connector ------------------------------------------------------------------------------------------


#: The files a folder source reads by default: text, documents, spreadsheets, presentations and PDFs.
READ_PATTERNS = ["*.txt", "*.md", "*.docx", "*.xlsx", "*.pptx", "*.pdf"]
#: Endings of document files the core can't read; a watched folder lists one it finds instead of skipping it quietly.
UNREAD_DOCUMENT_ENDINGS = (".doc", ".xls", ".ppt", ".rtf", ".odt", ".ods", ".odp", ".pages", ".numbers", ".key")


class FolderSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(
        min_length=1,
        description="The folder to read. Choose it from the list; a folder inside the workspace can be given by "
        "its name.",
        json_schema_extra={"picker": "folder"},
    )
    patterns: list[str] = Field(
        default_factory=lambda: list(READ_PATTERNS),
        description="Which files to read, as name patterns. Documents, spreadsheets, presentations and PDFs are read "
        "as text too. A document of a kind that can't be read is listed with why, never skipped quietly.",
        json_schema_extra={"advanced": True},
    )
    subfolders: bool = Field(True, description="Read the folders inside it too.", json_schema_extra={"advanced": True})
    max_kb: int = Field(
        512,
        ge=1,
        description="Files larger than this many kilobytes are listed as too large and not read.",
        json_schema_extra={"advanced": True},
    )
    max_audio_mb: float = Field(
        25,
        gt=0,
        description="Voice notes (sound files) larger than this many megabytes are listed as too large.",
        json_schema_extra={"advanced": True},
    )


class CaptureFolderSettings(FolderSettings):
    patterns: list[str] = Field(
        default_factory=lambda: [*READ_PATTERNS, "*.m4a", "*.mp3", "*.wav", "*.ogg", "*.webm", "*.flac", "*.aac"],
        description="Which files to take in, as name patterns. Notes and documents are read as your own words; a "
        "sound file is a voice note, turned into text by an account that takes speech.",
        json_schema_extra={"advanced": True},
    )


#: The connector whose items are the person's own: what lands in a capture folder is handed in as their words.
CAPTURE = "capture"


def _unread_documents(folder: Path, settings: FolderSettings) -> list[Unreadable]:
    """The documents in the folder of a kind that can't be read, each with why, so none is skipped quietly."""
    paths = folder.rglob("*") if settings.subfolders else folder.glob("*")
    return [
        Unreadable(
            path.relative_to(folder).as_posix(),
            "this kind of document can't be read here; save it as a .docx, .xlsx, .pptx or .pdf file",
        )
        for path in sorted(paths)
        if path.suffix.lower() in UNREAD_DOCUMENT_ENDINGS
        and path.is_file()
        and not any(part.startswith(".") for part in path.parts[-3:])
    ]


def _list_folder(folder: Path, subfolders: bool) -> tuple[list[Path], bool]:
    """Everything in the folder (and the folders inside it, when asked), sorted, and whether the listing was whole:
    false when any part of it could not be listed, so a caller never takes what is missing for gone."""
    if not subfolders:
        try:
            return sorted(folder.iterdir()), True
        except OSError:
            return [], False
    found: list[Path] = []
    cut: list[OSError] = []
    for root, dirs, files in os.walk(folder, onerror=cut.append):
        found.extend(Path(root) / name for name in (*dirs, *files))
    return sorted(found), not cut


def _read_folder(settings: FolderSettings, state: dict[str, Any], context: ConnectorContext) -> Poll:
    folder = Path(settings.path).expanduser()
    if not folder.is_absolute():
        folder = context.workspace_root / folder
    if not folder.is_dir():
        raise ConnectorError("not_found", f"the folder {folder} isn't there")
    items = []
    found = set()
    unreadable = _unread_documents(folder, settings)
    # A pattern matches whatever the case of a file's name ("*.pdf" finds "Scan.PDF"), which a glob does not on every
    # system, so the names are listed and matched here.
    listed, whole = _list_folder(folder, settings.subfolders)
    for pattern in settings.patterns:
        wanted = pattern.lower()
        for path in (
            p
            for p in listed
            if fnmatch.fnmatchcase((p.relative_to(folder).as_posix() if "/" in wanted else p.name).lower(), wanted)
        ):
            if not path.is_file() or path in found or any(part.startswith(".") for part in path.parts[-3:]):
                continue
            found.add(path)
            key = path.relative_to(folder).as_posix()
            stat = path.stat()
            modified = datetime.fromtimestamp(stat.st_mtime, UTC).isoformat()
            media = media_type_of(path.name, None)
            sound = media.startswith("audio/")
            if sound and stat.st_size > settings.max_audio_mb * 1024 * 1024:
                items.append(
                    SourceItem(
                        key, path.name, f"(not read: larger than {settings.max_audio_mb:g} MB)", changed_at=modified
                    )
                )
                continue
            if not sound and stat.st_size > settings.max_kb * 1024:
                items.append(
                    SourceItem(key, path.name, f"(not read: larger than {settings.max_kb} KB)", changed_at=modified)
                )
                continue
            if media.startswith("audio/"):
                # A voice note: handed over as bytes. It is not text, so it is turned into words by an account that
                # takes speech when it is handed in, never read here.
                try:
                    data = path.read_bytes()
                except OSError:
                    items.append(
                        SourceItem(key, path.name, "(not read: the file can't be opened)", changed_at=modified)
                    )
                    continue
                items.append(
                    SourceItem(key, path.name, "", changed_at=modified, files=(ItemFile(path.name, media, data),))
                )
                continue
            reader = reader_for(media)
            if reader is not None and reader.kind != "text":
                # A document, spreadsheet, presentation or PDF: handed over as bytes, read by the core.
                try:
                    data = path.read_bytes()
                except OSError:
                    items.append(
                        SourceItem(key, path.name, "(not read: the file can't be opened)", changed_at=modified)
                    )
                    continue
                items.append(
                    SourceItem(key, path.name, "", changed_at=modified, files=(ItemFile(path.name, media, data),))
                )
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                items.append(SourceItem(key, path.name, "(not read: not plain text)", changed_at=modified))
                continue
            items.append(SourceItem(key, path.name, text, changed_at=modified))
    # A listing that was cut off (a part of the folder that stopped answering or can't be opened) is not everything the
    # folder holds, so what it lacks is never taken as removed.
    return Poll(items, state, complete=whole, unreadable=unreadable)


# ---- the stand-in connector -----------------------------------------------------------------------------------------


class FakeSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[dict[str, Any]] = Field(
        default_factory=list,
        description="What the source holds: key, title, text, event or message details, and files (name, media type "
        "and data as base64 text).",
    )
    error: ErrorKind | None = Field(None, description="Fail every read with this kind of error.")
    capped: bool = Field(False, description="The read stopped at its cap, as a mail connector's first read can.")
    unreadable: list[dict[str, str]] = Field(
        default_factory=list,
        description="Things the source listed but couldn't read, each with a key and a reason (and a kind, "
        "`too_large`, where it fits), as a mail connector reports a message it can't take.",
    )
    crash: bool = Field(False, description="Stop every read with an error nothing expected.")
    generated_at: str | None = Field(None, description="When the source's own data was made, as the source says it.")


def _read_fake(settings: FakeSettings, state: dict[str, Any], context: ConnectorContext) -> Poll:
    if settings.error:
        raise ConnectorError(settings.error, "the stand-in source is set to fail")
    if settings.crash:
        raise RuntimeError("the stand-in source is set to crash")
    reads = int(state.get("reads", 0)) + 1
    items = []
    for raw in settings.items:
        item = dict(raw)
        event, message = item.pop("event", None), item.pop("message", None)
        files = tuple(
            ItemFile(f["name"], f["media_type"], base64.b64decode(f["data"])) for f in item.pop("files", None) or []
        )
        items.append(
            SourceItem(
                **item,
                files=files,
                event=EventDetails.from_dict(event) if event else None,
                message=MessageDetails(
                    **{
                        **message,
                        "categories": tuple(message.get("categories", ())),
                        "participants": tuple(message.get("participants", ())),
                        "references": tuple(message.get("references", ())),
                    }
                )
                if message
                else None,
            )
        )
    return Poll(
        items,
        {"reads": reads},
        complete=True,
        unreadable=[Unreadable(u["key"], u["reason"], u.get("kind")) for u in settings.unreadable],
        capped=settings.capped,
        generated_at=settings.generated_at,
    )


def _core() -> dict[str, Connector]:
    from engine.connectors.calendar import CalendarSettings, read_calendar
    from engine.connectors.feed import FeedSettings, read_feed
    from engine.connectors.mailbox import MailboxSettings, read_mailbox

    return {
        "folder": Connector("folder", "A folder", FolderSettings, _read_folder),
        CAPTURE: Connector(CAPTURE, "A capture folder", CaptureFolderSettings, _read_folder),
        "feed": Connector("feed", "A news feed (RSS or Atom)", FeedSettings, read_feed, network=True),
        "calendar": Connector(
            "calendar", "A calendar (its private link)", CalendarSettings, read_calendar, True, reads="calendar"
        ),
        "mailbox": Connector(
            "mailbox",
            "Your mailbox (address and app password)",
            MailboxSettings,
            read_mailbox,
            network=True,
            reads="mail",
        ),
        "fake": Connector("fake", "A stand-in source for tests", FakeSettings, _read_fake, test_only=True),
    }


CORE: dict[str, Connector] = _core()


@dataclass(frozen=True)
class OlderMail:
    """How a core mail connector reads mail older than its first read took: `count(settings, since, before, limit,
    context)` says how many messages dated from `since` up to `before` there are (at most `limit`), reading none;
    `read(...)` returns the newest `limit` of them, as a list or as a `Poll` (its `items` and `unreadable` are used)."""

    count: Callable[[Any, date, date, int, ConnectorContext], int | OlderCount]
    read: Callable[[Any, date, date, int, ConnectorContext], list[SourceItem] | Poll]
    counts: bool = True  # False when `count` reads the items to count them, so it costs as much as a read


#: The core connectors that can be asked for older mail, by name. A plugin's connector that can be asked says so when it
#: registers (`older=`), and its way of being asked comes from the plugin host (`PluginHost.older_mail`).
_OLDER: dict[str, OlderMail] = {}


def older_mail(connector: str) -> OlderMail | None:
    """How to ask a connector for older mail, or None when it can't be asked."""
    if connector == "mailbox" and connector not in _OLDER:
        from engine.connectors.mailbox import count_older, read_older

        _OLDER[connector] = OlderMail(count_older, read_older)
    return _OLDER.get(connector)


def header_mail(connector: str) -> Callable[[Any, date, date, int, ConnectorContext], list[SourceItem] | Poll] | None:
    """How to ask a core mail connector for message headers alone, or None when it can't be asked."""
    if connector == "mailbox":
        from engine.connectors.mailbox import read_headers

        return read_headers
    return None
