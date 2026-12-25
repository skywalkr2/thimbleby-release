"""Capture folders (design 6.32, "What arrives"): a folder the person drops notes, documents and voice notes into.

A source of the core's capture kind is read like any folder, but what lands in it was put there by the person: a plain
note is handed in as their words (a trusted source authored by the person, like a note they type), and a sound file is
a voice note, stored and turned into text by an account that takes speech (`engine/transcribe.py`), whose words are
then read the same way. A document may be anybody's: `engine/document_author.py` says whose words it holds, and one that
isn't known to be the person's is read at once as outside content, with a question to them when nothing settles it.
Nothing in the folder is triaged or set aside, and everything already in it when the source is added is taken in the
first time. A note that changes is compared, by its lines, with the
version the assistant last read (`engine/note_lines.py`), and hands in only its added or changed ones, with the rest of
it as context already read, as an update of that version; when no version was read (the earlier input was refused,
dropped or never ran) it goes in whole. A note is known by its words as well as its name: the same words under another
name, or back in the folder, are the same note, and two notes there with the same words are handed in once
(`_same_words`). One that is gone is only marked gone. A file the read listed but couldn't take
(too large, can't be opened) is named to the person by the read and gets no snapshot, so it is taken in once it can be.
Reads and writes only through the usual hand-in functions, so the usual cost rules apply."""

from __future__ import annotations

import contextlib
import hashlib
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from engine import document_author, intake, note_lines, transcribe
from engine.app_log import log_place
from engine.connectors import CAPTURE, CaptureFolderSettings, SourceItem, folder_marks
from engine.html_text import as_text
from engine.mask_paths import short_ref
from engine.names import People
from engine.own_accounts import own_names
from engine.prompts import render
from engine.storage import StoreError, WriteContext

log = logging.getLogger(__name__)

_WATCHER = WriteContext(actor="watcher", trust="untrusted", op="watch.read")
#: The whole text an earlier version saved for a document it couldn't read: a line that names it, none of its words.
_PLACEHOLDER = re.compile(r"Attached file: .* \(not read: .*\)")
#: What a mail source's snapshot of an item handed in as the person's own capture says closed it, so Today's inbox
#: leaves it out and a later read of the source doesn't take it for ordinary mail.
CAPTURED = "capture"


def is_capture(source: Any) -> bool:
    return source.connector == CAPTURE


class FolderLook:
    """Notices a file newly put in a capture folder, so it is read in a few seconds and not at the folder's next turn.
    Only the folder's list is looked at. A file counts once two looks in a row find it the same, so one still being
    written or copied is left to finish. An edit of a note that was already taken in waits for the folder's turn, as
    before: a program that saves as the person types would otherwise have it read again and again. A folder whose own
    interval was set by hand keeps it."""

    def __init__(self) -> None:
        self._known: dict[str, set[str]] = {}  # by source: the files taken in, or tried
        self._before: dict[str, dict[str, tuple[int, int]]] = {}  # by source: the others, as the last look found them

    def arrived(self, ws: Any, store: Any, cfg: Any, now: datetime) -> dict[str, set[str]]:
        """The sources with a new file that is whole, each with those files. `tried` says that one was read."""
        from engine.watch import last_run

        found: dict[str, set[str]] = {}
        for source in cfg.watch.sources:
            if not is_capture(source) or not source.enabled or source.every_minutes:
                continue
            last = last_run(store, source.id)
            if last is None:
                continue  # its first read takes in everything there, and is made as soon as the folder is added
            retry_at = last.data.get("retry_at")
            if retry_at and now < datetime.fromisoformat(str(retry_at)):
                continue  # its last read failed, and says when it is tried again
            try:
                marks = folder_marks(CaptureFolderSettings.model_validate(source.settings), ws.root)
            except ValidationError:
                continue  # the read itself tells the person which setting doesn't fit
            if marks is None:
                continue
            known = self._known.setdefault(source.id, set())
            known &= marks.keys()  # one taken out and put back is new again
            others = {key: mark for key, mark in marks.items() if key not in known}
            before, self._before[source.id] = self._before.get(source.id, {}), others
            whole = {key for key, mark in others.items() if before.get(key) == mark}
            if not whole:
                continue
            taken = store.read().snapshots_by_key((source.id, key) for key in whole)
            have = {key for (_, key), snaps in taken.items() if any(not s.data.get("gone") for s in snaps)}
            known |= have
            if whole - have:
                found[source.id] = whole - have
        return found

    def tried(self, source_id: str, files: set[str]) -> None:
        """A read of the source took these files, or said why it can't: they aren't looked for again."""
        self._known.setdefault(source_id, set()).update(files)


def marks_mail(source: Any) -> bool:
    """Whether a mail source is marked as holding the person's own capture: a folder or label they move mail to, or an
    address mail to which is theirs."""
    return source.connector != CAPTURE and bool(source.capture or (source.capture_address or "").strip())


def _address(written: str | None) -> str:
    """The address in a name as a service writes it (`Name <name@example.com>`), lower case; a bare address as it is."""
    text = (written or "").strip()
    if "<" in text and ">" in text:
        text = text[text.rindex("<") + 1 : text.rindex(">")]
    return text.strip().lower()


def _is_the_persons(cfg: Any, written: str | None) -> bool:
    """Whether this sender is one of the person's own addresses or names (`workspace.user.accounts` and the accounts
    they signed in with), never one of the app's."""
    mine = {_address(n) for n in own_names(cfg)} | {" ".join(n.split()).lower() for n in own_names(cfg)}
    return bool(written) and (_address(written) in mine or " ".join(written.split()).lower() in mine)


def to_capture(source: Any, item: SourceItem) -> bool:
    """Whether a mail is in what the source marks as capture: everything it reads when it is a capture folder or label,
    else mail sent to its capture address."""
    if source.capture:
        return True
    alias = _address(source.capture_address)
    if not alias or item.message is None:
        return False
    return any(_address(p) == alias for p in item.message.participants)


def proven_own(cfg: Any, item: SourceItem) -> bool:
    """Whether a mail is the person's own words: from one of their own addresses, with the receiving mail service's
    proof of that sender, and with a copy in the sent mail of the account it was read from, whose words the item
    carries. Mail that only says it is from the person, whatever else it shows, is outside content. The one place the
    rule lives, for capture and for the person's own work in a watched source."""
    message = item.message
    sender = (message.sender if message is not None else None) or item.author
    return (
        message is not None
        and message.sender_verified is True
        and message.in_sent is True
        and _is_the_persons(cfg, sender)
    )


def own_mail(cfg: Any, source: Any, item: SourceItem) -> bool:
    """Whether a mail is the person's own capture: in what the source marks as capture (by the sent copy's own
    addressing, for a capture address), and proven to be their own words (`proven_own`). Mail from anyone else, or
    mail nothing proves is theirs, stays outside content, marked untrusted like any mail."""
    return to_capture(source, item) and proven_own(cfg, item)


def own_mail_keys(cfg: Any, source: Any, items: list[SourceItem]) -> set[str]:
    """The keys of the mail in a read that is the person's own capture; none for a source that isn't marked."""
    return {i.key for i in items if marks_mail(source) and own_mail(cfg, source, i)}


def _mail_words(item: SourceItem) -> str:
    """What the person wrote in a mail to themselves: its subject, then its body (the text after the header lines when
    the connector writes them)."""
    text = item.text.strip()
    head, gap, body = text.partition("\n\n")
    words = body.strip() if gap and head.lstrip().lower().startswith(("from:", "to:", "subject:")) else text
    subject = " ".join(item.title.split())
    return f"{subject}\n\n{words}".strip() if words and subject and subject not in words else (words or subject)


def _sound(item: SourceItem) -> tuple[list[Any], SourceItem]:
    """The sound files an item carries, and the item without them."""
    sound = [f for f in item.files if f.media_type.startswith("audio/")]
    return sound, replace(item, files=tuple(f for f in item.files if f not in sound))


#: How a voice note's hash is written in a snapshot's marker, after the words.
_VOICE = "voice:"
#: The prompt template that frames an edited note: what was added or changed, and the rest as already read.
UPDATE_PROMPT = "notes-capture-update"


def _words_of(ws: Any, digest: str | None) -> str:
    """The words of a saved version of a capture item, from its kept text (its voice note marks left out); empty when
    there is none, or it isn't kept, so the item is handed in whole."""
    from engine.watch import _read_text

    lines = _read_text(ws, digest).splitlines() if digest else []
    words = "\n".join(line for line in lines if not line.startswith(_VOICE)).strip()
    return "" if _PLACEHOLDER.fullmatch(words) else words


@dataclass(frozen=True)
class _Standing:
    """How far the assistant is with a capture item. `read`: the hash of the last version it read, None when it read
    none. `waiting`: the input made for the saved version, when it was not read. `busy`: it is being read now."""

    read: str | None
    waiting: Any = None
    busy: bool = False


def _latest_try(view: Any, request: Any) -> Any:
    """The request, or the newest one that tries it again."""
    seen = {request.id}
    while True:
        again = [r for r in view.find("request", {"previous": request.id}) if r.id not in seen]
        if not again:
            return request
        request = max(again, key=lambda r: str(r.data["created_at"]))
        seen.add(request.id)


def _was_read(request: dict[str, Any]) -> bool:
    """Whether the assistant read an input: it gave an answer, whatever became of the answer. One that was refused,
    stopped, or set aside before it was read was not."""
    if request.get("changeset") or request.get("superseded_by"):
        return True
    state = request.get("dismissed_from") if request.get("dismissed") else request["state"]
    return state in ("review", "done") and not request.get("folded_into")


def _standing(view: Any, before: Any) -> _Standing:
    """How far the assistant is with the saved version of an item and the versions before it."""
    data = before.data
    request = view.get("request", data["handed_in"]) if data.get("handed_in") else None
    if request is None and data.get("read_hash"):
        return _Standing(data["read_hash"])
    if request is None:
        # Saved before this was kept: the input made for a note's first version holds the same words.
        inputs = [
            r
            for s in view.find("source", {"content_hash": data["content_hash"]})
            if str(s.data["kind"]).startswith("capture:")
            for r in view.find("request", {"source": s.id})
        ]
        if not inputs:
            return _Standing(data["content_hash"])
        request = max(inputs, key=lambda r: str(r.data["created_at"]))
    request = _latest_try(view, request)
    if _was_read(request.data):
        return _Standing(data["content_hash"])
    return _Standing(data.get("read_hash"), request, busy=request.data["state"] == "running")


def _still_to_run(request: dict[str, Any]) -> bool:
    """Whether an input waits only for its turn, so the assistant will read it with nothing done by the person."""
    return request["state"] == "queued" and not request.get("dismissed")


def _replaces(ws: Any, cfg: Any, view: Any, waiting: Any, saved: str, words: str) -> bool:
    """Whether the note as it is now stands for an input that was never read, so that one is closed: it holds every
    line of it, or that one was too long to read and the person cut the note down. Any other stays, so a line taken out
    before the assistant came to it is still read."""
    if waiting.data["state"] not in ("queued", "needs_you", "failed") or waiting.data.get("dismissed"):
        return False
    if note_lines.holds_every_line(words, saved):
        return True
    source = view.get("source", waiting.data["source"]) if waiting.data.get("source") else None
    text = _words_of(ws, source.data["content_hash"]) if source is not None else ""
    return waiting.data["state"] == "needs_you" and len(text) > cfg.dispatch.max_input_chars


def _code(text: str) -> str:
    """The code the headings of an update carry: made from what stands under them, and nowhere in it, so no line of
    the note can be taken for a heading of the app's."""
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    length = 6
    while f"[{digest[:length]}]" in text and length < len(digest):
        length += 1
    return f"[{digest[:length]}]"


def update_text(ws: Any, title: str, earlier: str, words: str) -> str | None:
    """What to hand in for a note whose earlier version was read: its added or changed lines, the wording a changed
    line replaces, and the lines it kept as context already read, framed by the update prompt. None when no line was
    added or changed (lines were only moved or taken out), so nothing is handed in again."""
    found = note_lines.changes(earlier, words)
    if not found.added:
        return None
    parts = {
        "title": " ".join(title.split()),
        "added": "\n".join(found.added),
        "replaced": "\n".join(f"- {was}\n+ {now}" for was, now in found.replaced) or "none",
        "earlier": "\n".join(found.kept) or "none",
    }
    return render(UPDATE_PROMPT, {**parts, "code": _code("\n".join(parts.values()))}, ws.root)


def _same_words(snapshots: list[Any], digest: str, item: SourceItem, there: Callable[[str], bool]) -> Any:
    """The snapshot of the note whose words a file with no snapshot of its own holds, or None: one whose file is no
    longer `there` (the note was renamed), else one that had gone (it was put back), else one still in the folder (a
    copy of it). A file written after a note that had gone was last read is the person's words again, so it is new."""
    alike = [s for s in snapshots if s.data["content_hash"] == digest]
    renamed = next((s for s in alike if not s.data["gone"] and not there(s.data["key"])), None)
    if renamed is not None:
        return renamed
    written = datetime.fromisoformat(item.changed_at) if item.changed_at else None
    back = [
        s for s in alike if s.data["gone"] and (written is None or written <= datetime.fromisoformat(s.data["seen_at"]))
    ]
    if back:
        return max(back, key=lambda s: (s.data["key"] == item.key, s.data["seen_at"]))
    return next((s for s in alike if not s.data["gone"]), None)


def compare(ws: Any, store: Any, cfg: Any, source: Any, poll: Any, now: datetime, everything: Any = None) -> Any:
    """Hand in what is new or changed in a capture folder: a note as the person's own words, a voice note, a document
    as whosever words it holds. Returns the watcher's result (the requests handed in, new and changed). For a mail
    source, `poll` holds only the mail that is the person's own capture and `everything` the keys of everything the
    read listed, so a captured mail that has gone from the source is marked gone and nothing else is touched."""
    from engine.watch import FOLDED, Result, _keep_text, data_level_of, files_read_or_aside, unread_before

    result = Result(source.id, "ok")
    mail = source.connector != CAPTURE
    seen = {s.data["key"]: s for s in store.read().find("snapshot", {"source": source.id}) if not s.data["gone"]}
    level = data_level_of(cfg, source)
    known = unread_before(source, poll)
    # Something the read listed but couldn't read is still there.
    listed = {p.key for p in poll.items} | set(everything or ()) | {u.key for u in poll.unreadable}

    def there(key: str) -> bool:
        return key in listed if poll.complete else key not in poll.removed

    for polled in poll.items:
        sound, item = _sound(polled)
        typed = _mail_words(replace(item, text=as_text(item.text))) if mail and item.files else ""
        files: list[Any] = []
        read = files_read_or_aside(
            ws,
            store,
            cfg,
            item,
            source.label or source.id,
            result,
            None if mail else known,
            mark=source.id,
            read_files=files,
        )
        if read is None:
            continue  # set aside and named on the read; it is still listed, so it is never taken as gone
        item = read
        words = (_mail_words(item) if mail else item.text).strip().removeprefix("\ufeff").strip()
        voices = [hashlib.sha256(f.data).hexdigest() for f in sound]
        marker = words if not voices else "\n".join([words, *(f"{_VOICE}{v}" for v in voices)]).strip()
        before = seen.get(item.key)
        if not marker and (mail or before is None):
            continue  # nothing in it yet: no input and no snapshot, so it is taken in once it holds something
        digest = _keep_text(ws, marker)
        if before is not None and before.data["content_hash"] == digest:
            continue
        copied = None
        if before is None and not mail:
            same = _same_words(store.read().find("snapshot", {"source": source.id}), digest, item, there)
            if same is not None and (same.data["gone"] or not there(same.data["key"])):
                with store.transaction() as tx:
                    named = {"key": item.key, "title": item.title, "gone": False}
                    moved = tx.update("snapshot", same.id, named, _WATCHER, read_version=same.version)
                seen.pop(same.data["key"], None)
                seen[item.key] = moved
                continue
            copied = same.data["key"] if same is not None else None
        text, kept = words, {"handed_in": None, "read_hash": None, "same_as": copied}
        if copied is not None:
            text, sound = "", []
        folded = None
        saved = _words_of(ws, before.data["content_hash"]) if before is not None else ""
        if saved and words and note_lines.same_lines(saved, words):
            # Only how it is written changed (line endings, white space, the order): nothing in it is new.
            text, kept = "", {k: before.data.get(k) for k in kept}
        elif saved and words and not before.data.get("same_as"):
            view = store.read()
            standing = _standing(view, before)
            if standing.busy:
                continue  # compared at the next read, when what is being read now has been
            read_before = standing.read
            if standing.waiting is not None and _replaces(ws, cfg, view, standing.waiting, saved, words):
                folded = standing.waiting
            elif standing.waiting is not None and _still_to_run(standing.waiting.data):
                # That input stays and is read first, so this one is compared with it: a line both have goes in once.
                read_before = before.data["content_hash"]
            if earlier := _words_of(ws, read_before):
                # An edited note hands in only what is new in it, marked as an update of the version read before.
                text = update_text(ws, item.title, earlier, words) or ""
                kept["read_hash"] = read_before if text else digest
        documents = [f for f in files if f.kind != "text"]
        found = None
        if documents and not mail:
            found = document_author.of_version(store.read(), People(store, cfg), cfg, source.id, documents[0], before)
        own = found.own if found is not None else True
        if documents and mail:
            view, people = store.read(), People(store, cfg)
            whose = [document_author.handed(view, people, cfg, f, note=typed, came_from=None) for f in documents]
            own = all(w.own for w in whose)
        handed: list[str] = []
        asked: list[document_author.Asked] = []
        try:
            if text:
                how = {
                    "title": item.title,
                    "kind": "mail" if mail else "folder",
                    "project": source.project,
                    "data_level": level,
                    "now": now,
                }
                if own:
                    made = intake.own_words_in(ws, store, cfg, text=text, **how)
                elif mail and text == words:
                    # What the person wrote in the mail stays their note; what came attached is outside content.
                    came = words.removeprefix(typed).strip() or words
                    made = intake.outside_words_in(ws, store, cfg, text=came, note=typed, **how)
                else:
                    made = intake.outside_words_in(ws, store, cfg, text=text, **how)
                kept["handed_in"] = made.request
                handed.append(kept["handed_in"])
                if mail and documents and made.source and document_author.one_question(whose):
                    theirs = [f for f, w in zip(documents, whose, strict=True) if not w.own]
                    asked = [document_author.Asked(f.name, f.digest, made.source, f.authors) for f in theirs]
            for file in sound:
                handed.append(
                    transcribe.hand_in(
                        store,
                        cfg,
                        file.data,
                        name=file.name,
                        media_type=file.media_type,
                        project=source.project,
                        data_level=level,
                        origin="input",
                        now=now,
                    )
                )
        except (StoreError, intake.IntakeError) as err:
            # One file that can't be handed in (too large, a kind of file not accepted) is left for the next read; the
            # rest of the folder is still taken in.
            log_place(log, f"Capture folder {source.id}: file {short_ref(item.key)} couldn't be handed in", err)
            continue
        data = {
            "source": source.id,
            "key": item.key,
            "title": item.title,
            "content_hash": digest,
            "author": item.author if mail else None,
            "seen_at": now.isoformat(),
            "closed_by": CAPTURED if mail else None,
            "set_aside": None,
            "document": document_author.snapshot_of(documents[0], found) if found is not None else None,
            **kept,
        }
        with store.transaction() as tx:
            if before is None:
                tx.create("snapshot", data, _WATCHER)
            else:
                tx.update("snapshot", before.id, data, _WATCHER, read_version=before.version)
            unread = tx.get("request", folded.id) if folded is not None and kept["handed_in"] else None
            if unread is not None and unread.version == folded.version:
                closed = {"state": "done", "waiting": FOLDED, "cause": None, "folded_into": kept["handed_in"]}
                tx.update("request", unread.id, closed, _WATCHER, read_version=unread.version)
        if asked:
            _ask(source.id, lambda documents=asked: document_author.ask(ws, store, cfg, documents))
        (result.new if before is None else result.changed).extend(handed)
    # In a mail source only what was handed in as capture is this pass's to mark gone; the rest is the ordinary read's.
    ours = {k: s for k, s in seen.items() if not mail or s.data.get("closed_by") == CAPTURED}
    gone = [k for k in ours if k not in listed] if poll.complete else [k for k in poll.removed if k in ours]
    for key in gone:
        with contextlib.suppress(StoreError), store.transaction() as tx:
            tx.update("snapshot", ours[key].id, {"gone": True}, _WATCHER, read_version=ours[key].version)
    if not mail:
        # The question is worked out from what is saved, so when it can't be written the next read asks it.
        _ask(source.id, lambda: document_author.ask_for_folder(ws, store, cfg, source.id))
    return result


def _ask(source: str, ask: Callable[[], Any]) -> None:
    """Ask whose words documents hold. One that can't be written never stops the read; they stay outside content."""
    try:
        ask()
    except StoreError as err:
        log.warning("Capture source %s: whose documents these are wasn't asked: %s", source, err)
