"""Titles for items: what a person scans a list by (design 7.14).

A title is "{kind} from {person} · {topic}": the kind of input, who it came from, and a few words on what it is about.
Each part comes from structured fields first (a watched item's kind, author and subject; a pasted message's own header
lines), then from the assistant's short topic for the input. A topic from the assistant with fewer words than
`language.title_min_words` gives way to the first meaningful line of the text (skipping greetings, quoted headers and
sign-offs, `language.title_skip`) only when that line fits whole: a title never ends in a piece of a sentence. With no
whole line, a short topic of at least two words stays; with nothing usable the topic is empty and the screen says it is
missing. Work the app started carries its kind of task and what it is about, which the screen puts into words. A change
the app made by itself, with no message, note or AI run behind it, is titled by what it did.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from engine.intake import part_names
from engine.mail_addresses import listed, name_and_address
from engine.names import People
from engine.origin import read_from_note_alone

# How far into an input its header lines and first meaningful line are looked for.
_HEAD_CHARS = 4000
_HEAD_LINES = 40
TOPIC_WORDS = 8
#: The kind of source the words typed to answer a question are kept as.
ANSWER_NOTE = "note:answered"

_HEADER = re.compile(r"^\s*(from|subject)\s*:\s*(.+?)\s*$", re.IGNORECASE)
_ADDRESS = re.compile(r"\s*<[^>]*>\s*|\s*\([^)]*\)\s*")
_REPLY_PREFIX = re.compile(r"^\s*((re|fw|fwd|aw|sv)\s*:\s*)+", re.IGNORECASE)


@dataclass(frozen=True)
class Title:
    """`kind`: email, email_sent (mail proven to be the person's own), calendar, change (another watched item), note
    (the person's own words), pasted, task (work the app started, such as a stage's task), or own (a change the app
    made by itself, named by what it did). `person`: the id of who it came from, when known, or for mail the person
    sent of who it went to. `sender`: that one as written, when it isn't a known person. `topic`: a few words on what
    it is about; may be empty."""

    kind: str
    person: str | None
    sender: str | None
    topic: str
    #: For work the app started: its kind of task (an AI task kind id) and what it is about, in the record's own words.
    task: str | None = None
    subject: str = ""
    #: The address it came from, when nobody known has it: whoever writes chooses the name.
    address: str | None = None
    #: For mail the person sent: how many more it went to than the one named.
    others: int = 0


def by_itself(request: dict[str, Any], changeset: dict[str, Any] | None) -> bool:
    """Whether the app made this change by itself: nobody's message or note and no work of the assistant is behind it,
    only the app's own upkeep, which it records as work it filed."""
    return (
        changeset is not None
        and not request.get("source")
        and request.get("origin") != "pm"
        and request.get("task") == "notes"
        and not changeset.get("run")
    )


def persons_note(request: dict[str, Any], changeset: dict[str, Any] | None) -> str | None:
    """The words the person wrote with a request, or None. What the app wrote there itself is never theirs: the note of
    work it started on a schedule, and the change's own sentence kept as the note of a change nobody asked for."""
    note = request.get("note")
    if not note or request.get("origin") == "schedule":
        return None
    if request.get("origin") != "pm" and changeset is not None and note == changeset.get("summary"):
        return None
    return note


def title_for(
    request: dict[str, Any],
    source: dict[str, Any] | None,
    changeset: dict[str, Any] | None,
    *,
    people: People,
    skip: list[str],
    head: str | Callable[[], str] = "",
    watched_kind: str | None = None,
    min_words: int = 1,
    subject: str = "",
) -> Title:
    """The title of one request: `source` is its input's record (if any), `changeset` the assistant's answer (if any),
    `head` the beginning of the input's text (or a function that reads it, called only when the title needs it),
    `watched_kind` "email" or "calendar" when the watched item said what it was, and `subject` the words of the record
    work the app started is about, or what a change made on a screen did when its own summary doesn't name it. A topic
    from the assistant with fewer than `min_words` words (a bare "Noted.") gives way to the input's first line only when
    that line is whole."""
    skipping = _compiled(tuple(skip))
    assistant = (changeset or {}).get("topic") or ""

    def topic_from() -> str:
        return _topic(assistant, head() if callable(head) else head, skipping, min_words)

    if source is None:
        note = request.get("note") or part_names(request)
        if request.get("task") == "action-work":
            # The drafting of a to-do is titled by that to-do.
            return Title("task", None, None, assistant, "action-work", subject)
        if request.get("origin") == "pm" and request.get("task") == "ask":
            # What the person put to the assistant is their question, not a note they wrote down.
            return Title("question", None, None, _topic(assistant, note, skipping, min_words))
        if request.get("origin") == "pm":
            # A change the person made on a screen (setting something up, an edit) carries its own summary as the
            # request's note: it is worded by what it did, not as a note they wrote.
            if changeset is not None and note and note == changeset.get("summary"):
                return Title("screen", None, None, subject or _topic(assistant, note, skipping, min_words))
            return Title("note", None, None, _topic(assistant, note, skipping, min_words))
        if by_itself(request, changeset):
            return Title("own", None, None, assistant or " ".join(str((changeset or {}).get("summary") or "").split()))
        return Title("task", None, None, assistant, request.get("task") or None, subject)
    watched = source.get("watched")
    if watched and watched.get("by_you") and watched_kind == "email":
        # Their own mail is named by who it went to: "from" would call their words somebody else's.
        person, shown, address, others = went_to(_to_line(head() if callable(head) else head), people)
        words = _clean_subject(source.get("title") or "") or topic_from()
        return Title("email_sent", person, shown, words, address=address, others=others)
    if watched:
        sender = watched.get("author")
        person, shown = _who(sender, people)
        words = _clean_subject(source.get("title") or "") or topic_from()
        return Title(watched_kind or "change", person, shown, words, address=_beside(sender, person, shown))
    if source.get("trust") == "trusted":
        # The words typed to answer a question are the person's answer, though they are kept as a note.
        return Title("answer" if source.get("kind") == ANSWER_NOTE else "note", None, None, topic_from())
    headers = _headers(head() if callable(head) else head)
    if "from" in headers or "subject" in headers:
        sender = headers.get("from")
        person, shown = _who(sender, people)
        words = _clean_subject(headers.get("subject", "")) or topic_from()
        return Title("email", person, shown, words, address=_beside(sender, person, shown))
    # Read from the words they typed beside what they pasted, and from nothing else: it is their note.
    return Title("note" if read_from_note_alone(request, changeset) else "pasted", None, None, topic_from())


def went_to(entries: list[str], people: People) -> tuple[str | None, str | None, str | None, int]:
    """Who mail the person sent went to, from its To entries: the first one's person, name as written and address (as
    `_who` and `_beside` give them), and how many more there are. The person themselves is passed over."""
    found = [(entry, *_who(entry, people)) for entry in entries if entry.strip()]
    named = [each for each in found if people.pm is None or each[1] != people.pm]
    if not named:
        return None, None, None, 0
    entry, person, shown = named[0]
    return person, shown, _beside(entry, person, shown), len(named) - 1


def sent_title(source: dict[str, Any], text: str, people: People) -> Title | None:
    """The title of mail the person sent, from its record and text; None for any other input."""
    if not (source.get("watched") or {}).get("by_you") or not _to_line(text):
        return None
    return title_for({}, source, None, people=people, skip=[], head=text, watched_kind="email")


def _to_line(head: str) -> list[str]:
    """The entries on the To line a message's text starts with, as they are written."""
    from engine.reply_lines import leading_headers

    found = leading_headers(head)
    return (
        [f"{a.name} <{a.email}>" if a.name else a.email for a in listed(found[0].get("to", ""))]
        if found is not None
        else []
    )


@lru_cache(maxsize=64)
def _compiled(patterns: tuple[str, ...]) -> list[re.Pattern[str]]:
    """The skip patterns, compiled once for each set of them. The list is shared: callers only read it."""
    return [re.compile(p, re.IGNORECASE) for p in patterns]


def _topic(assistant: str, text: str, skipping: list[re.Pattern[str]], min_words: int) -> str:
    """The topic of an input: the assistant's when it has enough words; else the input's first meaningful line when that
    fits whole; else the assistant's short topic when it is more than a bare word; else none."""
    words = len(assistant.split())
    if words >= max(min_words, 1):
        return assistant
    return first_line(text, skipping) or (assistant if words >= 2 else "")


def subject_of(view: Any, request: dict[str, Any]) -> str:
    """The words of the record work the app started is about (the record the request names, or the one its stage entry
    belongs to), or nothing when it is about none or the record has no words of its own."""
    about = request.get("about") or {}
    kind, record_id = about.get("kind"), about.get("id")
    if not kind and request.get("stage_start"):
        kind, record_id = request["stage_start"].get("kind"), request["stage_start"].get("record")
    found = view.get(kind, record_id) if kind and record_id else None
    if found is None:
        return ""
    for key in ("title", "name", "full_name", "text"):
        if found.data.get(key):
            return " ".join(str(found.data[key]).split())
    return ""


def source_kind(source: dict[str, Any], *, watched_kind: str | None = None) -> str:
    """What kind of input a source is, in one word: email or calendar (a watched item that said which, else change),
    note (the person's own words), or pasted. A pasted message whose first line is a header line (From or Subject) is an
    email."""
    if source.get("watched"):
        return watched_kind or "change"
    if source.get("trust") == "trusted":
        return "note"
    return "email" if _HEADER.match(source.get("title") or "") else "pasted"


def first_line(text: str, skipping: list[re.Pattern[str]]) -> str:
    """The first meaningful line of `text` when it fits in a title whole (at most `TOPIC_WORDS` words); a longer one is
    never cut, so there is none. Greetings, quoted header lines, sign-offs and blank lines are passed over."""
    for line in text.splitlines()[:_HEAD_LINES]:
        stripped = line.strip()
        if not stripped or any(p.match(stripped) for p in skipping) or is_token(stripped):
            continue
        words = stripped.split()
        return " ".join(words) if len(words) <= TOPIC_WORDS else ""
    return ""


def _headers(head: str) -> dict[str, str]:
    """From and Subject lines at the top of a pasted message, before its first blank line after them."""
    found: dict[str, str] = {}
    for line in head.splitlines()[:_HEAD_LINES]:
        if not line.strip():
            if found:
                break
            continue
        match = _HEADER.match(line)
        if match:
            found.setdefault(match.group(1).lower(), match.group(2))
        elif found:
            continue
        else:
            break
    return found


def _who(sender: str | None, people: People) -> tuple[str | None, str | None]:
    """The person id a sender names when it is one known person, and the sender's name as written (address parts
    removed) either way, so a title still names the sender when the person's name can't be shown. A sender is worked
    out once for the people as they stand (the same sender heads many rows of a list); a change of who is in context
    starts the answers again."""
    if not sender:
        return None, None
    context = getattr(people, "in_context", None)
    if context is None:
        return _who_of(sender, people)
    held = getattr(people, "_who_answers", None)
    if held is None or held[0] is not context:
        held = (context, {})
        people._who_answers = held  # type: ignore[attr-defined]
    answers = held[1]
    if sender not in answers:
        answers[sender] = _who_of(sender, people)
    return answers[sender]


def _beside(sender: str | None, person: str | None, shown: str | None) -> str | None:
    """The address to show beside a sender's name, when the sender is nobody known. None for someone known, and for a
    sender already shown as their address."""
    address = name_and_address(sender or "")[1].strip()
    return address if person is None and "@" in address and address != shown else None


def _who_of(sender: str, people: People) -> tuple[str | None, str | None]:
    name = _ADDRESS.sub(" ", sender).strip().strip('"').strip() or sender.strip()
    # An address a person can be reached at says who on its own, whatever title or spelling the name is written with.
    if "@" in sender and (by_address := people.resolve(sender)).status == "ok" and by_address.person:
        return by_address.person, name
    # The name alone says who only when no address is given, or the person of that name is saved with none.
    address = name_and_address(sender)[1].strip()
    resolved = people.resolve(f"{name} <{address}>" if "@" in address and "@" not in name else name)
    if resolved.status == "ok" and resolved.person:
        return resolved.person, name
    # A bare address names the service or the person it belongs to, never the address itself.
    return None, (readable_sender(name) or name) if "@" in name and " " not in name else name


#: Domain labels that name a kind of organization or a country's second level, never the sender.
_PLAIN_LABELS = frozenset({"co", "com", "org", "net", "gov", "edu", "ac"})
_SENDER_PARTS = re.compile(r"[._+-]+")


def readable_sender(address: str, automated: tuple[str, ...] | None = None) -> str:
    """The words a bare address stands for: the service for an automated sender (its address starts with a word of
    `watch.automated_mail.senders`), else the person's name from the part before the @ sign. Empty when the address has
    neither (digits only, no domain), so the caller keeps what it had."""
    if automated is None:
        from engine.config.schema import AutomatedMail

        automated = tuple(AutomatedMail.model_fields["senders"].default_factory())  # type: ignore[misc,call-arg]
    local, _, domain = address.strip().strip("<>").partition("@")
    local = local.lower()
    labels = [x for x in domain.lower().split(".") if x]
    service = ""
    if len(labels) >= 2:
        rest = labels[:-1]
        while len(rest) > 1 and rest[-1] in _PLAIN_LABELS:
            rest = rest[:-1]
        service = " ".join(w.capitalize() for w in _SENDER_PARTS.split(rest[-1]) if w)
    words = [w.capitalize() for w in _SENDER_PARTS.split(local) if w.isalpha()]
    if local.startswith(tuple(w.lower() for w in automated)) or not words:
        return service
    return " ".join(words)


#: The shortest run of letters and digits with no space that is a token (a machine-made subject), never words.
_TOKEN_LENGTH = 20


def is_token(text: str) -> bool:
    """Whether a subject is a machine-made token: one long run with no space, mixing letters and digits."""
    text = text.strip()
    return (
        len(text) >= _TOKEN_LENGTH
        and not any(c.isspace() for c in text)
        and any(c.isdigit() for c in text)
        and any(c.isalpha() for c in text)
    )


def _clean_subject(subject: str) -> str:
    """A subject without its reply prefixes; nothing when it is a token, so the title falls back to the topic."""
    cleaned = _REPLY_PREFIX.sub("", " ".join(subject.split())).strip()
    return "" if is_token(cleaned) else cleaned


@lru_cache(maxsize=2048)
def _head_of(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read(_HEAD_CHARS)
    except OSError:
        return ""


def head_of(sources_dir: Path, content_hash: str | None) -> str:
    """The beginning of a saved input's text (inputs never change, so it is kept once read)."""
    if not content_hash:
        return ""
    return _head_of(str(sources_dir / f"{content_hash}.txt"))
