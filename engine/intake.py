"""Handing something in: the PM's note and any pasted content become a Source and a queued Request.

Pasted content is saved as a file by content hash and marked untrusted. The PM's own note stays on the request and is
trusted.

A note typed on a button of an action or a question (Mark done, They finished it, Followed up, an answer) is an input
too: `note_as_input` saves it as a trusted source with the item as its context and its author, and queues the usual
notes work, however short it is: the assistant decides whether it holds anything. Only an empty note makes no request.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from engine import audience
from engine.cleaning import one_line_ending
from engine.config import Config
from engine.config.schema import ReportedSpeech
from engine.html_text import as_text
from engine.language_words import language_words
from engine.names import People
from engine.state_file import write_whole
from engine.storage import Store, WriteContext
from engine.workspace import Workspace

_PM = WriteContext(actor="pm", trust="trusted", op="hand-in")


class IntakeError(Exception):
    pass


@dataclass(frozen=True)
class HandedIn:
    request: str
    source: str | None
    pointed: dict | None = None  # the saved links and files the note pointed at, as the request keeps them


def _named_sender(words: str) -> dict[str, str]:
    """The From entry a handed-in message starts with, as its source keeps it; nothing when it names nobody."""
    from engine.sender_link import from_line

    sender = " ".join(from_line(words).split())[:300]
    return {"sender": sender} if sender else {}


#: How far ahead of this computer's clock a mail's own day may be and still be believed.
_CLOCKS_APART = timedelta(days=1)


def mail_times(sent: str | None, now: datetime) -> dict[str, str]:
    """When a mail was received and sent, by its own Date line, as a watched mail's source keeps them; nothing for
    anything else, or for a day still to come, which can't be true."""
    when = datetime.fromisoformat(sent) if sent else None
    when = when.replace(tzinfo=UTC) if when is not None and when.tzinfo is None else when
    if when is None or when > now + _CLOCKS_APART:
        return {}
    return {"received_at": min(when, now).isoformat(), "sent_at": when.isoformat()}


def _words_met(tx: Any, text: str, now: datetime, cfg: Config | None = None) -> None:
    """Note which learned words this input says, as it is saved."""
    from engine import learned_words

    learned_words.met(tx, text, now, cfg)


def save_pasted(
    ws: Workspace,
    tx: Any,
    pasted: str,
    *,
    now: datetime,
    data_level: str | None = None,
    limit: Any = None,
    projects: list[str] | None = None,
    title: str | None = None,
    own: Mapping[str, Any] | None = None,
    kind: str = "pasted",
    by: Mapping[str, Any] | None = None,
    sent: str | None = None,
) -> str:
    """Save outside text as an input inside a transaction: its words are kept by their hash and the input is marked
    untrusted, unless `own` (`own_source`) says it is the person's own. `kind` is the kind of input it is, and `by` who
    it is reported about, for text pasted into a note. `sent` is when a mail handed in on its own says it was sent: its
    days count from then (`mail_times`). Returns the input's id."""
    digest = hashlib.sha256(pasted.encode("utf-8")).hexdigest()
    ws.sources_dir.mkdir(parents=True, exist_ok=True)
    path = ws.sources_dir / f"{digest}.txt"
    if not path.exists():
        write_whole(path, pasted)
    name = title or next((line.strip() for line in pasted.splitlines() if line.strip()), "Pasted content")[:120]
    _words_met(tx, pasted, now)
    return tx.create(
        "source",
        {
            "received_at": now.isoformat(),
            **mail_times(sent, now),
            "kind": kind,
            "title": name,
            "content_hash": digest,
            "trust": "untrusted",
            "sensitivity": data_level or "internal",
            **({"projects": projects} if projects else {}),
            **({"audience": limit} if limit else {}),
            **(own or _named_sender(pasted)),
            **(by or {}),
        },
        _PM,
    ).id


def hand_in(
    ws: Workspace,
    store: Store,
    *,
    note: str = "",
    pasted: str = "",
    now: datetime | None = None,
    data_level: str | None = None,
    project: str | None = None,
    cfg: Config | None = None,
    answers: str | None = None,
    own: bool = False,
    title: str | None = None,
    sent: str | None = None,
) -> HandedIn:
    """Hand in a note, pasted content or both. What is pasted is outside content, unless `own` says it is a document
    the person wrote (`engine/document_author.py` decides that); `title` names it, its first line does otherwise, and
    `sent` is when it was sent, for a saved mail."""
    note, pasted = one_line_ending(note).strip(), one_line_ending(as_text(pasted)).strip()
    if not note and not pasted:
        raise IntakeError("Nothing to hand in: add a note or paste something.")
    if project is not None and store.read().get("project", project) is None:
        raise IntakeError(f"There is no project {project}.")
    now = now or datetime.now(UTC)
    source_id = None
    limit = None
    theirs: dict[str, Any] = {}
    if pasted and own:
        theirs = own_source(store, cfg or ws.config(), pasted)
    elif pasted:
        settings = cfg or ws.config()
        limit = audience.limit_of(pasted, language_words(settings.language, "limit_markings"), People(store, settings))
    pointed = None
    if note:
        from engine import pointed_parts

        found = pointed_parts.resolve(
            ws,
            store,
            cfg or ws.config(),
            {"task": "notes", "origin": "pm", "note": note, "project": project},
            note,
            beside=pointed_parts.files_of(pasted),
        )
        pointed = found.as_record() if found.any else None
    with store.transaction() as tx:
        if note:
            _words_met(tx, note, now, cfg)
        if pasted:
            source_id = save_pasted(
                ws,
                tx,
                pasted,
                now=now,
                data_level=data_level,
                limit=limit,
                title=title,
                own=theirs,
                sent=sent,
                projects=[project] if project else None,
            )
        request = tx.create(
            "request",
            {
                "task": "notes",
                "note": note or None,
                "source": source_id,
                "origin": "pm",
                "state": "queued",
                "waiting": "With the assistant, starting now",
                "created_at": now.isoformat(),
                **({"sensitivity": data_level} if data_level else {}),
                **({"project": project} if project else {}),
                **({"answers": answers} if answers else {}),
                **({"pointed": pointed} if pointed else {}),
            },
            _PM,
        )
    return HandedIn(request.id, source_id, pointed)


def place_stored(store: Store) -> int:
    """Say on each saved input the person handed in for a project, by an earlier version, which project that was, once:
    without it the input counted as on no side. Returns how many records changed."""
    view = store.read()
    pasted = {s.id: s for s in view.shared_valued("source", "kind", ("pasted",)) if not s.data.get("projects")}
    if not pasted:
        return 0
    meant = {
        r.data["source"]: r.data["project"]
        for r in view.find_any("request", "source", pasted)
        if r.data.get("origin") == "pm" and r.data.get("project") and view.get("project", r.data["project"]) is not None
    }
    if not meant:
        return 0
    write = WriteContext(actor="engine", trust="trusted", op="migrate.handed_in_for")
    with store.transaction() as tx:
        for source, project in meant.items():
            tx.update("source", source, {"projects": [project]}, write, read_version=pasted[source].version)
    return len(meant)


@dataclass(frozen=True)
class WaitingHandIn:
    """Something the person handed in that waits its turn, as they would know it: its first words and when."""

    request: str
    version: int
    words: str
    at: str


#: How many characters of a hand-in's own words name it in a list.
FIRST_WORDS = 80


def waiting_hand_ins(ws: Workspace, store: Store) -> list[WaitingHandIn]:
    """The person's own hand-ins (a note, something pasted) that still wait their turn, newest first: with no AI account
    nothing reads them, so they are listed where the person can see and remove them."""
    view = store.read()
    found = []
    for req in view.find("request", {"task": "notes", "origin": "pm", "state": "queued"}):
        note = (req.data.get("note") or "").strip()
        words = note or " ".join(source_text(ws, store, req.data.get("source")).split())
        if not words:
            src = view.get("source", req.data["source"]) if req.data.get("source") else None
            words = (src.data.get("title") or "") if src else ""
        words = words or part_names(req.data)
        words = " ".join(words.split())
        if len(words) > FIRST_WORDS:
            words = words[: FIRST_WORDS - 1].rstrip() + "\u2026"
        found.append(WaitingHandIn(req.id, req.version, words, req.data.get("created_at") or ""))
    return sorted(found, key=lambda w: w.at, reverse=True)


def part_names(request: Mapping[str, Any]) -> str:
    """The names of the files a request came with, for one that has no words of its own yet."""
    return ", ".join(part["name"] for part in request.get("parts") or [] if part.get("name"))


#: The mark on the line of a picture still to be read (`engine/submission.py`), which only the settling of it reads.
_WAITING_MARK = re.compile(r"(?m)^(Attached picture: .*\)) \[[0-9a-f]{8}\]$")


def source_text(ws: Workspace, store: Store, source_id: str | None) -> str:
    """A source's words as they are read and shown."""
    if source_id is None:
        return ""
    src = store.read().get("source", source_id)
    if src is None:
        return ""
    path = ws.sources_dir / f"{src.data['content_hash']}.txt"
    return _WAITING_MARK.sub(r"\1", path.read_text(encoding="utf-8")) if path.exists() else ""


#: The buttons a note can be typed on, each with the words the assistant is told it was typed under.
NOTE_ROUTES = {
    "mark_done": "marked the action done",
    "reopened": "reopened the action",
    "they_finished": "said the person it waits on finished the action",
    "followed_up": "chased the person the action waits on",
    "owner_picked": "picked the owner of the action",
    "notes_edited": "added to the notes of the record",
    "answered": "answered the question",
    "answered_for": "recorded the answer of the person the question was asked of",
    "change_requested": "asked for this record to be changed",
    "missed_one": "said the assistant missed something",
    "meeting_capture": "wrote down what happened at the calendar entry",
}

#: What a route tells the assistant to do with the note beyond reading it, for the buttons that need it.
ROUTE_HINTS = {
    "meeting_capture": (
        "The note says what happened at the calendar entry in the record. Every action, question or fact it gives came "
        'out of that meeting: name the entry\'s id in "event" on each, and keep the exact words that justify it.'
    ),
}

#: The buttons whose note is content the person reports, not their own words: what someone else did or said, as the
#: person tells it. Such a note is authored by that other person, and nothing it says changes how the product behaves
#: until the person confirms it.
REPORTED_ROUTES = frozenset({"they_finished", "followed_up", "answered_for"})
NOTE_KIND = "note:"
#: The source kind of a sentence the person typed to say what the assistant missed: no record, no source.
MISSED_KIND = NOTE_KIND + "missed_one"


def is_reported_note(source_kind: str | None) -> bool:
    """Whether a source's kind is a note typed on a button that relays someone else's words."""
    kind = source_kind or ""
    return kind.startswith(NOTE_KIND) and kind.removeprefix(NOTE_KIND) in REPORTED_ROUTES


def is_reported(source: Mapping[str, Any] | None) -> bool:
    """Whether a source is content the person reports: marked so when it was saved, or typed on a relaying button."""
    return source is not None and (bool(source.get("reported")) or is_reported_note(source.get("kind")))


def _words(words: list[str]) -> str:
    return "|".join(re.escape(w) for w in words)


#: A line that starts with a name and a colon ("Name: words"), the name up to four words.
_NAMED_LINE = re.compile(r"^[ \t]*([^\W\d_][\w'’.-]*(?:[ \t]+[^\W\d_][\w'’.-]*){0,3})[ \t]*:[ \t]+\S", re.MULTILINE)


def saved_names(view: Any, cfg: Any) -> dict[str, str]:
    """The names of the people saved here other than the person, as a pasted exchange writes them, each with the id of
    the person it names: each full name, its first word, and each alias, folded. A name two people share keeps the
    first."""
    me = cfg.workspace.user.person
    found: dict[str, str] = {}
    for person in view.list("person"):
        if person.id == me:
            continue
        full = " ".join(str(person.data.get("full_name") or "").split())
        names = [full, full.split(" ")[0] if full else "", *(person.data.get("aliases") or [])]
        for name in names:
            if name:
                found.setdefault(name.casefold(), person.id)
    return found


#: The longest name read before or after a word of speech; a longer run of letters and marks is nobody's name, and
#: reading each to its end takes time that grows with the square of the text.
_NAME = r"[^\W\d_][\w'’.-]{0,60}"


def _quoted_passages(text: str) -> Iterator[str]:
    """The passages between quotation marks, straight or curly, each from its opening mark to the first closing one.
    The text is read once: a kind of mark with no closing one left is not looked for again."""
    closing = {'"': '"', "“": "”"}
    end = 0
    for found in re.finditer('["“]', text):
        mark = found.group()
        if found.start() < end or mark not in closing:
            continue
        at = text.find(closing[mark], found.end())
        if at < 0:
            del closing[mark]
        elif at > found.end():
            yield text[found.end() : at]
            end = at + 1


def _repeats_someone_here(store: Store, cfg: Config, text: str) -> bool:
    """`repeats_someone` for words handed in here. A text longer than the assistant reads (`dispatch.max_input_chars`)
    waits for the person, so no more of it than that is looked at. Words that hold a mail's header lines are a mail,
    however they got here."""
    read = text[: cfg.dispatch.max_input_chars]
    return holds_mail_headers(read) or repeats_someone(
        read, cfg.language.reported_speech, saved_names(store.read(), cfg)
    )


#: The header lines of a mail as it is copied from a mail program, each at the start of a line, quoted or not.
_FROM_LINE = re.compile(r"^[ \t>*]*from[ \t]*:\**[ \t]*(\S.*)$", re.IGNORECASE | re.MULTILINE)
_SUBJECT_LINE = re.compile(r"^[ \t>*]*subject[ \t]*:", re.IGNORECASE | re.MULTILINE)


def holds_mail_headers(text: str) -> bool:
    """Whether a text holds the header lines of a mail: a "From:" line with a "Subject:" line, or one that names an
    address. One such word alone ("From: the station", "Subject: maths") is a plain note."""
    senders = [found.group(1) for found in _FROM_LINE.finditer(text)]
    return bool(senders) and (_SUBJECT_LINE.search(text) is not None or any("@" in sender for sender in senders))


def repeats_someone(text: str, speech: ReportedSpeech, names: Mapping[str, str] | None = None) -> bool:
    """Whether a note repeats someone else's words: a speaker other than the person next to a word of speech (before
    it, or after a leading word such as "per"), a passage in quotation marks of at least the configured length, or a
    chat pasted in: lines that match the chat patterns, or lines that start with the name of a saved person and a colon
    ("Name: words", `names`, each name to the id of the person it names), from at least two people: two names of one
    person are one speaker. A line such as "Note: call Sam" names nobody saved and never
    counts. A speech word followed by a request to the person ("<name> asked me to ...") is not."""
    own = {w.casefold() for w in language_words(speech, "own_speakers")}
    verbs = language_words(speech, "verbs")
    if verbs:
        request_words = language_words(speech, "request_words")
        asked = f"(?!\\s+(?:{_words(request_words)})\\b)" if request_words else ""
        pattern = rf"(?i)\b({_NAME})\s+(?:{_words(verbs)})\b{asked}"
        if any(found.group(1).casefold() not in own for found in re.finditer(pattern, text)):
            return True
    lead_words = language_words(speech, "lead_words")
    if lead_words:
        pattern = rf"(?i:\b(?:{_words(lead_words)}))\s+([^\W\d_a-z][\w'’.-]{{0,60}})"
        if any(found.group(1).casefold() not in own for found in re.finditer(pattern, text)):
            return True
    if any(len(quoted.split()) >= speech.quote_min_words for quoted in _quoted_passages(text)):
        return True
    chat = [re.compile(p, re.MULTILINE) for p in language_words(speech, "chat_line_patterns")]
    # Runs of empty lines are read as one line break, so a pattern that starts with any space never reads a run again
    # from each of its lines.
    lines = re.sub(r"\n\s+", "\n", text)
    if sum(1 for p in chat for _ in p.finditer(lines)) >= speech.chat_min_lines:
        return True
    if names:
        speakers = [m.group(1).casefold() for m in _NAMED_LINE.finditer(text)]
        said = [names[s] for s in speakers if s in names and s not in own]
        if len(said) >= speech.chat_min_lines and len(set(said)) >= 2:
            return True
    return False


def note_as_input(
    ws: Workspace,
    store: Store,
    cfg: Config,
    *,
    item: tuple[str, str],
    text: str,
    route: str,
    pasted: str = "",
    author: str | None = None,
    brought: bool = False,
    now: datetime | None = None,
) -> str | None:
    """Hand in the note typed on a button of `item` (a kind and an id), once the button's own change is saved. A note
    with no words is kept with the change and makes no request. Any other note, however short, is read: the assistant
    decides whether it holds anything. The note is saved as a trusted source whose
    context is the item and its project, and the usual notes work is queued about the item, under the usual cost rules.
    Returns the request's id, or None for an empty note. Undoing the button's change never takes the note back:
    it is kept, and what the assistant makes of it is reviewed and undone on its own.

    Whose words it is follows the button. Most buttons record the person's own words, authored by the person running
    the app. A button that relays someone else (`REPORTED_ROUTES`) records that other person as `author`, which the
    caller names, and the source counts as reported content. So does a note on any button that repeats what someone
    else said (`repeats_someone`) or holds a mail's header lines; its author stays the person who typed it.

    `pasted` is what the person brought into the box from somewhere else. It is saved as outside content, as text pasted
    into the hand-in box is, and the words they typed go beside it as the request's note: one request about the item.
    `brought` says the note itself holds words they pasted and sent as theirs: it is their note for the work, and a step
    that reaches further waits for their yes."""
    if route not in NOTE_ROUTES:
        raise ValueError(f"unknown route {route}")
    if route in REPORTED_ROUTES and not author:
        raise ValueError(f"a note on {route} names the person it is reported about")
    note, pasted = text.strip(), as_text(pasted).strip()
    if not note and not pasted:
        return None
    record = store.read().get(*item)
    if record is None:
        raise IntakeError(f"There is no {item[0]} {item[1]}.")
    project = record.data.get("project")
    if not isinstance(project, str) or store.read().get("project", project) is None:
        project = None
    now = now or datetime.now(UTC)
    relayed = route in REPORTED_ROUTES
    reported = relayed or _repeats_someone_here(store, cfg, note)
    by = {
        **({"author": author} if author and relayed else {}),
        **({"reported": True} if reported else {}),
    }
    if not pasted and not relayed and (pm := People(store, cfg).pm):
        by["author"] = pm
    return _note_in(
        ws,
        store,
        cfg,
        note,
        pasted,
        route,
        by,
        now,
        project=project,
        about={"kind": item[0], "id": item[1]},
        brought=brought and bool(note),
    )


def _note_in(
    ws: Workspace,
    store: Store,
    cfg: Config,
    note: str,
    pasted: str,
    route: str,
    by: dict[str, Any],
    now: datetime,
    *,
    project: str | None = None,
    about: dict[str, str] | None = None,
    brought: bool = False,
) -> str:
    """Save a note and queue the notes work on it: with nothing pasted, the typed words are the person's own trusted
    source; else what was pasted is the source, as outside content, and the typed words are the request's note."""
    ctx = WriteContext(actor="pm", trust="trusted", op=f"note.{route}")
    kind = f"{NOTE_KIND}{route}"
    projects = [project] if project else []
    note, pasted = one_line_ending(note), one_line_ending(pasted)
    if not pasted:
        digest = hashlib.sha256(note.encode("utf-8")).hexdigest()
        ws.sources_dir.mkdir(parents=True, exist_ok=True)
        path = ws.sources_dir / f"{digest}.txt"
        if not path.exists():
            write_whole(path, note)
    limit = (
        audience.limit_of(pasted, language_words(cfg.language, "limit_markings"), People(store, cfg))
        if pasted
        else None
    )
    with store.transaction() as tx:
        if pasted:
            source = save_pasted(ws, tx, pasted, now=now, limit=limit, projects=projects, kind=kind, by=by)
        else:
            _words_met(tx, note, now, cfg)
            source = tx.create(
                "source",
                {
                    "received_at": now.isoformat(),
                    "kind": kind,
                    "title": " ".join(note.split())[:120],
                    "content_hash": digest,
                    "trust": "trusted",
                    **({"projects": projects} if about else {}),
                    **by,
                },
                ctx,
            ).id
        request = tx.create(
            "request",
            {
                "task": "notes",
                "source": source,
                **({"note": note} if pasted and note else {}),
                **({"note_brought": True} if brought else {}),
                **({"about": about} if about else {}),
                "origin": "pm",
                "state": "queued",
                "waiting": "With the assistant, starting now",
                "created_at": now.isoformat(),
                **({"project": project} if project else {}),
            },
            ctx,
        )
    return request.id


def missed_note(
    ws: Workspace,
    store: Store,
    cfg: Config,
    *,
    text: str,
    pasted: str = "",
    now: datetime | None = None,
    brought: bool = False,
) -> str:
    """Hand in a sentence the person typed to say what the assistant missed: saved as the person's own trusted words,
    kept whole, and the usual notes work queued with it, under the usual cost rules. It is about no record and has no
    source to read; the packet marks it as a miss so the run adds what the words name. What they `pasted` with it is
    outside content beside their words, as in `note_as_input`. Returns the request's id."""
    note, pasted = text.strip(), as_text(pasted).strip()
    if not note and not pasted:
        raise IntakeError("Say what the assistant missed.")
    pm = People(store, cfg).pm
    by = {"author": pm} if pm and not pasted else {}
    if holds_mail_headers(note):
        by["reported"] = True
    return _note_in(
        ws, store, cfg, note, pasted, "missed_one", by, now or datetime.now(UTC), brought=brought and bool(note)
    )


def own_source(store: Store, cfg: Config, words: str) -> dict[str, Any]:
    """What an input's record says when its words are the person's own: trusted, authored by them, and marked as
    reported when they repeat what someone else said."""
    author = People(store, cfg).pm
    reported = _repeats_someone_here(store, cfg, words)
    return {
        "trust": "trusted",
        **({"author": author} if author else {}),
        **({"reported": True} if reported else {}),
    }


def own_words_in(
    ws: Workspace,
    store: Store,
    cfg: Config,
    *,
    text: str,
    title: str,
    kind: str,
    project: str | None = None,
    data_level: str | None = None,
    now: datetime | None = None,
) -> HandedIn:
    """Hand in words the person put there themselves (a file dropped in a capture folder, a voice note turned into
    text, a note they mailed to their capture address that is proven theirs): saved as a trusted source authored by
    the person, with the usual notes work queued about it under the usual cost rules. Words that repeat what someone
    else said are marked as reported, as in any note, so what they say about others is never the person's own word.
    Returns the request and its source."""
    own = own_source(store, cfg, text.strip())
    return _captured(ws, store, cfg, text, title, kind, own, project=project, data_level=data_level, now=now)


def outside_words_in(
    ws: Workspace,
    store: Store,
    cfg: Config,
    *,
    text: str,
    title: str,
    kind: str,
    note: str = "",
    project: str | None = None,
    data_level: str | None = None,
    now: datetime | None = None,
) -> HandedIn:
    """Hand in a document the person put there that isn't known to be their own words (`engine/document_author.py`): the
    same work as `own_words_in`, on a source kept as outside content, with who may see it when its own words limit that,
    and `note` as what the person wrote beside it. Returns the request and its source."""
    words = text.strip()
    limit = audience.limit_of(words, language_words(cfg.language, "limit_markings"), People(store, cfg))
    outside = {"trust": "untrusted", **({"audience": limit} if limit else {})}
    return _captured(
        ws, store, cfg, text, title, kind, outside, note=note, project=project, data_level=data_level, now=now
    )


def _captured(
    ws: Workspace,
    store: Store,
    cfg: Config,
    text: str,
    title: str,
    kind: str,
    whose: Mapping[str, Any],
    *,
    note: str = "",
    project: str | None,
    data_level: str | None,
    now: datetime | None,
) -> HandedIn:
    """Save what the person put in a capture place, as `whose` says whose words it holds, and queue the notes work."""
    words = one_line_ending(text).strip()
    if not words:
        raise IntakeError("Nothing to hand in: there are no words in it.")
    now = now or datetime.now(UTC)
    digest = hashlib.sha256(words.encode("utf-8")).hexdigest()
    ws.sources_dir.mkdir(parents=True, exist_ok=True)
    path = ws.sources_dir / f"{digest}.txt"
    if not path.exists():
        write_whole(path, words)
    ctx = WriteContext(actor="pm", trust="trusted", op=f"capture.{kind}")
    with store.transaction() as tx:
        _words_met(tx, words, now, cfg)
        source = tx.create(
            "source",
            {
                "received_at": now.isoformat(),
                "kind": f"capture:{kind}",
                "title": " ".join(title.split())[:120] or "Captured words",
                "content_hash": digest,
                "projects": [project] if project else [],
                "sensitivity": data_level or "internal",
                **(_named_sender(words) if whose.get("trust") != "trusted" else {}),
                **whose,
            },
            ctx,
        )
        request = tx.create(
            "request",
            {
                "task": "notes",
                "source": source.id,
                **({"note": note.strip()} if note.strip() else {}),
                "origin": "pm",
                "state": "queued",
                "waiting": "With the assistant, starting now",
                "created_at": now.isoformat(),
                **({"sensitivity": data_level} if data_level else {}),
                **({"project": project} if project else {}),
            },
            ctx,
        )
    return HandedIn(request.id, source.id)
