"""One press of Hand in is one piece of work (design 6.32, "One submission").

The note, what was pasted and every file, picture and voice note go in together, in one transaction, or none of them
does. They become one request about one source, which holds a block for each part, so the parts are read together and a
claim quotes the block it came from. A picture and a voice note are turned into text first, as steps of the same
request: each step is one call, kept as soon as it answers, so a stop between two of them reads nothing twice and pays
for nothing twice. What a voice note says is the person's own and joins their note; what a picture shows is outside
content and takes its place in the source.

A part that can't be read is kept in the person's files and said to be unread, to the assistant and to the person, and
the rest is read without it."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from engine import audience, document_author, handed_file, read_image, transcribe
from engine.ai import pricing
from engine.ai.router import CannotReadImages, CannotTranscribe, NoProvider, Router
from engine.ai.task import AiTask
from engine.cleaning import one_line_ending
from engine.config import Config
from engine.extract.core import ExtractError
from engine.files import check_file, read_bytes, record_file, store_blob
from engine.html_text import as_text
from engine.intake import IntakeError, own_source, save_pasted
from engine.language_words import language_words
from engine.names import People
from engine.storage import Store, StoreError, WriteContext
from engine.workspace import Workspace

_PM = WriteContext(actor="pm", trust="trusted", op="hand-in")
_READ = WriteContext(actor="engine", trust="trusted", op="hand-in.read")
#: How the blocks of a source stand apart.
_BETWEEN = "\n\n"
#: How many characters one unit of an AI account's count stands for, for the room a reading not made yet will take.
_CHARS_PER_TOKEN = 4


@dataclass(frozen=True)
class GivenFile:
    """A file as it came with the submission."""

    name: str
    media_type: str
    data: bytes


@dataclass(frozen=True)
class Submitted:
    """What a submission became. `request` is none when it held only files nothing can read: they are kept, and there
    is nothing to read."""

    request: str | None
    source: str | None
    parts: list[dict[str, Any]] = field(default_factory=list)
    pointed: dict | None = None


@dataclass
class _Part:
    """One file while the submission is put together."""

    given: GivenFile
    kind: str  # document, picture or voice
    state: str  # read, waiting or unread
    media_type: str = ""
    generic: bool = False
    text: str = ""
    reason: str = ""
    read: Any = None  # what is known of a document that was read (`FileRead`)

    @property
    def kept(self) -> bool:
        """Whether the file itself is kept: all but a document whose words were read are."""
        return self.state != "read"


def _say(cfg: Config, key: str) -> str:
    from engine.sides import word

    return word(cfg, f"handin.part.{key}")


# ---- handing in ------------------------------------------------------------------------------------------------------


def hand_in(
    ws: Workspace,
    store: Store,
    cfg: Config,
    router: Router,
    *,
    note: str = "",
    pasted: str = "",
    files: Sequence[GivenFile] = (),
    mine: bool = False,
    brought: bool = False,
    project: str | None = None,
    data_level: str | None = None,
    from_person: str | None = None,
    key: str | None = None,
    now: datetime | None = None,
) -> Submitted:
    """Hand in everything one press sent. Anything that can't be taken refuses all of it, naming the file, before
    anything is saved. `mine`: the person said they wrote the documents. `brought`: the note holds words they pasted and
    handed in as theirs, so a step that reaches further than the work asks first. `key` marks the press: the same things
    sent again under the same key give back what the first became, so a second press never makes a second request."""
    note, pasted = note.strip(), as_text(pasted).strip()
    if not note and not pasted and not files:
        raise IntakeError("Nothing to hand in: add a note, paste something or add a file.")
    view = store.read()
    if project is not None and view.get("project", project) is None:
        raise IntakeError(f"There is no project {project}.")
    press = _press(key, note, pasted, files, [mine, brought, project, data_level, from_person])
    if (before := _already(view, press)) is not None:
        return before
    note, pasted = one_line_ending(note), one_line_ending(pasted)
    now = now or datetime.now(UTC)
    for given in files:
        _check_size(cfg, given)
    parts = [_taken(ws, store, cfg, router, given, data_level or "internal") for given in files]
    if len(parts) == 1 and parts[0].kind == "voice" and not note and not pasted:
        parts[0].state = "waiting"  # nothing else to read: it stops for the person, who may add an account for it
    for part in parts:
        if part.kept:
            _check_kept(store, cfg, view, part, project, from_person)

    alone = _mail_alone(pasted, parts)
    text, marks = (alone.text, {}) if alone is not None else _source_words(cfg, pasted, parts)
    theirs, asks = _whose(view, cfg, store, parts, note=note, pasted=pasted, came_from=from_person, mine=mine)
    own = own_source(store, cfg, text) if text and theirs else {}
    limit = None
    if text and not own:
        limit = audience.limit_of(text, language_words(cfg.language, "limit_markings"), People(store, cfg))
    has_work = bool(note or text or any(p.state == "waiting" for p in parts))
    pointed = _pointed(ws, store, cfg, note, project, [part.given.name for part in parts])
    for part in parts:
        if part.kept:
            store_blob(store, part.given.data)

    with store.transaction() as tx:
        if (before := _already(tx, press)) is not None:
            return before
        kept: list[dict[str, Any]] = [{"kind": "pasted", "state": "read"}] if pasted else []
        for index, part in enumerate(parts):
            kept.append(
                {
                    "kind": part.kind,
                    "name": part.given.name,
                    "state": part.state,
                    "file": _keep(store, cfg, tx, part, project, from_person, data_level, now, has_work)
                    if part.kept
                    else None,
                    "reason": part.reason or None,
                    "mark": marks.get(index),
                }
            )
        if not has_work:
            return Submitted(None, None, kept)
        source = None
        if text:
            source = save_pasted(
                ws,
                tx,
                text,
                now=now,
                data_level=data_level,
                limit=limit,
                title=_title(cfg, pasted, parts),
                own=own,
                sent=alone.read.sent if alone is not None else None,
                projects=[project] if project else None,
            )
        request = tx.create(
            "request",
            {
                "task": "notes",
                "note": note or None,
                "source": source,
                "origin": "pm",
                "state": "queued",
                "waiting": transcribe.STARTING,
                "created_at": now.isoformat(),
                **({"sensitivity": data_level} if data_level else {}),
                **({"project": project} if project else {}),
                **({"pointed": pointed} if pointed else {}),
                **({"parts": kept} if parts else {}),
                **({"press": press} if press else {}),
                **({"note_brought": True} if brought and note else {}),
            },
            _PM,
        ).id
    if asks and source:
        document_author.ask(ws, store, cfg, [replace(a, source=source) for a in asks])
    return Submitted(request, source, kept, pointed)


def _press(key: str | None, note: str, pasted: str, files: Sequence[GivenFile], more: list[Any]) -> str | None:
    """What marks one press: the sheet's own key and all that was sent, so a changed sheet is never taken for the one
    sent before."""
    if not key:
        return None
    said = [key, note, pasted, [[f.name, hashlib.sha256(f.data).hexdigest()] for f in files], more]
    return hashlib.sha256(json.dumps(said).encode("utf-8")).hexdigest()


def _already(view: Any, press: str | None) -> Submitted | None:
    found = view.find("request", {"press": press}) if press else []
    if not found:
        return None
    data = found[0].data
    return Submitted(found[0].id, data.get("source"), list(data.get("parts") or []), data.get("pointed"))


def _check_size(cfg: Config, given: GivenFile) -> None:
    sound = transcribe.audio_type(given.name, given.media_type) is not None
    cap = cfg.steward.capture.max_audio_mb if sound else cfg.storage.files.max_file_mb
    if len(given.data) > cap * 1024 * 1024:
        raise IntakeError(f"{given.name} is larger than {cap:g} MB, so nothing was handed in.")
    if not given.data:
        raise IntakeError(f"{given.name} is empty, so nothing was handed in.")


def _taken(ws: Workspace, store: Store, cfg: Config, router: Router, given: GivenFile, level: str) -> _Part:
    """A file as the part it is: a document's words are read here, with no AI, and a picture or a voice note waits for
    its reading, or is unread when no account can make one."""
    if (sound := transcribe.audio_type(given.name, given.media_type)) is not None:
        return _to_read(cfg, router, given, "voice", sound, level)
    if (picture := read_image.image_type(given.name, given.media_type)) is not None:
        return _to_read(cfg, router, given, "picture", picture, level)
    try:
        text, read = handed_file.read_whole(ws, store, cfg, given.data, given.name, given.media_type)
    except ExtractError as err:
        media_type, generic = handed_file.kept_type(cfg, given.name, given.media_type)
        return _Part(given, "document", "unread", media_type, generic, reason=err.reason)
    return _Part(given, "document", "read", text=one_line_ending(text), read=read)


def _to_read(cfg: Config, router: Router, given: GivenFile, kind: str, media_type: str, level: str) -> _Part:
    why = _no_reader(cfg, router, kind, level)
    return _Part(given, kind, "unread" if why else "waiting", media_type, reason=why or "")


def _no_reader(cfg: Config, router: Router, kind: str, level: str) -> str | None:
    """Why no account can make this kind of reading, or None when one can. An account that is missing altogether, or
    may not see the material, is no reason: the whole submission waits for that, as any work does."""
    try:
        if kind == "voice":
            router.transcribers(transcribe.TASK, level)
        else:
            router.image_readers(read_image.TASK, level)
    except CannotTranscribe:
        return _say(cfg, "no_voice_account")
    except CannotReadImages:
        return _say(cfg, "no_picture_account")
    except NoProvider:
        return None
    return None


def _check_kept(
    store: Store, cfg: Config, view: Any, part: _Part, project: str | None, from_person: str | None
) -> None:
    try:
        check_file(
            store,
            cfg,
            view,
            name=part.given.name,
            media_type=part.media_type,
            size=len(part.given.data),
            project=project,
            from_person=from_person,
            allow_generic=part.generic,
        )
    except StoreError as err:
        raise IntakeError(f"{part.given.name}: {err}. Nothing was handed in.") from None


def _keep(
    store: Store,
    cfg: Config,
    tx: Any,
    part: _Part,
    project: str | None,
    from_person: str | None,
    data_level: str | None,
    now: datetime,
    has_work: bool,
) -> str:
    """The record of a file that is kept. When nothing is left to read, no request marks the press, so the same file
    kept already is the one that is given back."""
    if not has_work:
        same = {"sha256": hashlib.sha256(part.given.data).hexdigest(), "name": part.given.name, "project": project}
        found = [f for f in tx.list("file") if all(f.data.get(k) == v for k, v in same.items())]
        if found:
            return found[-1].id
    return record_file(
        store,
        cfg,
        tx,
        part.given.data,
        name=part.given.name,
        media_type=part.media_type,
        project=project,
        from_person=from_person,
        data_level=data_level,
        preserve_generic=part.generic,
        now=now,
    ).id


def _source_words(cfg: Config, pasted: str, parts: Sequence[_Part]) -> tuple[str, dict[int, str]]:
    """The source's text, a block for each part, and the mark on the line of each picture that is still to be read.
    What was pasted comes first and as it is, so a mail's own first lines stay where they are looked for. Empty when
    there is nothing to read in it: a file that can't be read makes no source by itself."""
    blocks = [part for part in parts if part.kind != "voice"]
    if not pasted and all(part.state == "unread" for part in blocks):
        return "", {}
    text, marks = pasted, {}
    taken = "\n".join([pasted, *(part.text for part in blocks), *(part.given.name for part in blocks)])
    for index, part in enumerate(parts):
        if part.kind == "voice":
            continue
        text += _BETWEEN if text else ""
        reason = _say(cfg, "waiting") if part.state == "waiting" else part.reason
        text += block(part.kind, part.given.name, part.text, reason)
        if part.state == "waiting":
            marks[index] = _new_mark(taken, marks.values())
            text += f" {marks[index]}"
    return text, marks


def _new_mark(taken: str, others: Iterable[str]) -> str:
    """A mark nothing in the text holds, so the line it ends can be found again whatever stands around it."""
    while True:
        mark = f"[{secrets.token_hex(4)}]"
        if mark not in taken and mark not in others:
            return mark


def _put(whole: str, part: Mapping[str, Any], waiting_line: str, words: str) -> str:
    """The source's text with a picture's words where its line stands. The line is found by its mark. One kept before
    there were marks is the line nearest to where it was measured, since what was measured may not be what was saved;
    with no such line left, the words are added at the end, so nothing that was handed in is ever written over."""
    if part.get("mark"):
        line = f"{waiting_line} {part['mark']}"
        if line in whole:
            return whole.replace(line, words, 1)
        at = whole.find(part["mark"])
        if at >= 0:  # the words of the line are the settings', and may have changed since
            start = whole.rfind("\n", 0, at) + 1
            return whole[:start] + words + whole[at + len(part["mark"]) :]
    elif part.get("at"):
        starts = [m.start() for m in re.finditer(rf"(?m)^{re.escape(waiting_line)}(?=\r?$|\r)", whole)]
        if starts:
            start = min(starts, key=lambda s: abs(s - part["at"][0]))
            return whole[:start] + words + whole[start + len(waiting_line) :]
    return whole + (_BETWEEN if whole else "") + words


def _mail_alone(pasted: str, parts: Sequence[_Part]) -> _Part | None:
    """The saved mail that is all there is to read beside the note. Its text is the source's as it stands, so its own
    header lines come first and its days count from when it was sent; with anything else beside it, it is one block."""
    blocks = [part for part in parts if part.kind != "voice"]
    alone = blocks[0] if len(blocks) == 1 and not pasted else None
    return alone if alone is not None and alone.read is not None and alone.read.kind == "message" else None


def block(kind: str, name: str, text: str, reason: str = "") -> str:
    """One part as a source holds it: its words between two lines that name it, or the line that says why it has
    none."""
    what = "picture" if kind == "picture" else "file"
    if not text:
        return f"Attached {what}: {name} (not read: {reason})"
    return f"Attached {what}: {name}\n{text}\nEnd of attached {what}: {name}"


def _whose(
    view: Any,
    cfg: Config,
    store: Store,
    parts: Sequence[_Part],
    *,
    note: str,
    pasted: str,
    came_from: str | None,
    mine: bool,
) -> tuple[bool, list[document_author.Asked]]:
    """Whether the whole source is the person's own words, which it is only when every block is, and the documents to
    ask about when it isn't. What was pasted and what a picture shows never are. The question is asked only when its
    one answer would settle the whole source."""
    documents = [part for part in parts if part.kind != "voice"]
    if pasted or not documents or any(part.kind == "picture" for part in documents):
        return False, []
    if any(part.read is None for part in documents):
        return mine, []
    people = People(store, cfg)
    found = [
        (part, document_author.handed(view, people, cfg, part.read, note=note, came_from=came_from, mine=mine))
        for part in documents
    ]
    if all(whose.own for _, whose in found):
        return True, []
    if not document_author.one_question(whose for _, whose in found):
        return False, []
    asked = [part for part, whose in found if not whose.own]
    return False, [document_author.Asked(p.given.name, p.read.digest, "", p.read.authors) for p in asked]


def _title(cfg: Config, pasted: str, parts: Sequence[_Part]) -> str | None:
    """What names the source: the first line of what was pasted, or else the file, with how many more came with it."""
    names = [part.given.name for part in parts if part.kind != "voice"]
    if pasted or not names:
        return None
    if len(names) == 1:
        return names[0]
    return _say(cfg, "more").format(name=names[0], count=len(names) - 1)


def _pointed(
    ws: Workspace, store: Store, cfg: Config, note: str, project: str | None, names: Sequence[str]
) -> dict | None:
    """The saved links and files the person's own words point at, as the request keeps them. A name of a file handed in
    with the words means that one."""
    from engine import pointed_parts

    if not note:
        return None
    asked = {"task": "notes", "origin": "pm", "note": note, "project": project}
    found = pointed_parts.resolve(ws, store, cfg, asked, note, beside=names)
    return found.as_record() if found.any else None


# ---- what a request says of its parts --------------------------------------------------------------------------------


def waiting(request: Mapping[str, Any]) -> bool:
    """Whether a request still has a picture or a voice note to turn into text."""
    return any(part["state"] == "waiting" for part in request.get("parts") or [])


def unread_parts(cfg: Config, request: Mapping[str, Any]) -> list[dict[str, str]]:
    """What the person is told of each part that couldn't be read: its name, and which one, why, and that it is
    kept."""
    return [
        {
            "name": part["name"],
            "line": _say(cfg, "unread").format(name=part["name"], reason=part.get("reason") or _say(cfg, "failed")),
        }
        for part in request.get("parts") or []
        if part["state"] == "unread"
    ]


def unread_block(cfg: Config, request: Mapping[str, Any], source: str, root: Any) -> str:
    """What the packet says of the parts that couldn't be read and that the source has no line for: each by its name
    and why. Empty when there is none."""
    from engine.prompts import render
    from engine.untrusted import outside_block

    lines = [
        f"- {outside_block(part['name'], 'words', inline=True)}: {part.get('reason') or _say(cfg, 'failed')}"
        for part in request.get("parts") or []
        if part["state"] == "unread" and f": {part['name']} (not read: " not in source
    ]
    return render("pointed-parts-unread", {"lines": "\n".join(lines)}, root) if lines else ""


# ---- reading the pictures and the voice notes ------------------------------------------------------------------------


@dataclass(frozen=True)
class _Step:
    """One reading still to be made: the part's place on the request, its call, and what it may cost; or, when it can't
    be made, why."""

    index: int
    task: AiTask | None
    estimate: float | None = None
    needs_go: bool = False
    why: str = ""


@dataclass(frozen=True)
class Steps:
    """The readings a request waits for, for its one estimate and its one go."""

    steps: tuple[_Step, ...]

    def with_room(self, task: AiTask) -> AiTask:
        """The reading of the whole as it will be once the readings stand in it, so its cost is estimated with them."""
        tokens = sum((s.task.expected_output or 0) for s in self.steps if s.task is not None)
        return replace(task, request=task.request + " " * (tokens * _CHARS_PER_TOKEN))

    def with_cost(self, whole: float | None) -> float | None:
        """What the whole request costs: the reading of the whole and each step whose price is known."""
        known = [c for c in (whole, *(s.estimate for s in self.steps)) if c is not None]
        return sum(known) if known else None

    @property
    def largest(self) -> float:
        return max((s.estimate or 0.0 for s in self.steps), default=0.0)

    @property
    def needs_go(self) -> bool:
        """Whether a step has no known price and so needs the person's go."""
        return any(s.needs_go for s in self.steps)


def steps(
    ws: Workspace,
    store: Store,
    cfg: Config,
    router: Router,
    request: Mapping[str, Any],
    level: str,
    content: frozenset[str],
) -> Steps | None:
    """The readings a request still waits for, each with its estimate; None when it waits for none."""
    if not waiting(request):
        return None
    found = []
    for index, part in enumerate(request["parts"]):
        if part["state"] != "waiting":
            continue
        why = _no_reader(cfg, router, part["kind"], level)
        stored = store.read().get("file", part["file"]) if part.get("file") else None
        if why is None and (stored is None or not stored.data["sha256"]):
            why = _say(cfg, "gone")
        if why is not None:
            found.append(_Step(index, None, why=why))
            continue
        _, data = read_bytes(store, part["file"])
        shape = transcribe.task_for if part["kind"] == "voice" else read_image.task_for
        task = shape(ws, store, cfg, stored, data)
        where = {"data_level": level, "content": content}
        estimate = router.estimate(task, **where)
        needs_go = estimate is None and pricing.go_needed(cfg, router.price_state(task, **where))
        found.append(_Step(index, task, estimate, needs_go))
    return Steps(tuple(found))


def read_parts(
    ws: Workspace,
    store: Store,
    cfg: Config,
    router: Router,
    request_id: str,
    waits: Steps,
    *,
    level: str,
    content: frozenset[str],
    budget: Any,
    offline_known: bool,
    timing: Any = None,
) -> Any:
    """Make each reading a request waits for and keep it on the request at once. Returns None when all of them are
    settled and the whole can be read, or the outcome that stops the request (a wait, or the person)."""
    from engine.dispatcher import _call, _closed, _Outcome

    for step in waits.steps:
        if _closed(store, request_id):
            return _Outcome(abandoned=True)
        text, why = "", step.why
        if step.task is not None:
            out = _Outcome()
            result = _call(
                store,
                router,
                step.task,
                out,
                request_id,
                None,
                level,
                None,
                content,
                None,
                offline_known,
                budget,
                budget.granted and step.estimate is None,
                timing,
            )
            if out.abandoned:
                return out
            if result is None:
                tried = store.read().get("request", request_id).data.get("retries", 0) >= cfg.dispatch.retries
                final = out.cause is None and (tried if out.retry else True)
                if not final:
                    return out
                why = _say(cfg, "failed")
            elif result.refused:
                why = _say(cfg, "refused")
            else:
                text = result.text.strip()
                why = "" if text else _say(cfg, "empty")
        if why and _nothing_else(store.read().get("request", request_id).data, step.index):
            return _Outcome(stop=_say(cfg, "alone").format(name=_part_name(store, request_id, step.index), reason=why))
        settle(ws, store, cfg, request_id, step.index, text, why)
    return None


def _part_name(store: Store, request_id: str, index: int) -> str:
    return store.read().get("request", request_id).data["parts"][index]["name"]


def _nothing_else(request: Mapping[str, Any], index: int) -> bool:
    """Whether a request would have nothing to read without this part: no words, and no other part read or to be."""
    others = [p for i, p in enumerate(request["parts"]) if i != index]
    return not (request.get("note") or "").strip() and all(p["state"] == "unread" for p in others)


def settle(ws: Workspace, store: Store, cfg: Config, request_id: str, index: int, text: str, why: str) -> None:
    """Keep one reading, or that there is none, in one step: a picture's words take the place of its line in the
    source, a voice note's words join the person's own note. The source's earlier text goes when nothing holds it."""
    request = store.read().get("request", request_id)
    note = request.data.get("note")
    pointed = request.data.get("pointed")
    part = request.data["parts"][index]
    if part["state"] != "waiting":
        return
    if text and part["kind"] == "voice":
        note = _BETWEEN.join(x for x in ((note or "").strip(), text) if x)
        names = [part["name"] for part in request.data.get("parts") or []]
        pointed = _pointed(ws, store, cfg, note, request.data.get("project"), names)
    parts = [dict(p) for p in request.data["parts"]]
    parts[index].update(state="unread" if why else "read", reason=why or None, at=None, mark=None)
    old = None
    with store.transaction() as tx:
        if part.get("mark") or part.get("at"):
            source = tx.get("source", request.data["source"])
            old = source.data["content_hash"]
            put = block(part["kind"], part["name"], one_line_ending(text), why)
            whole = _saved(ws, old)
            whole = _put(whole, part, block(part["kind"], part["name"], "", _say(cfg, "waiting")), put)
            for other in parts:
                if other.get("at") and part.get("at") and other["at"][0] > part["at"][0]:
                    other["at"] = [at + len(put) - (part["at"][1] - part["at"][0]) for at in other["at"]]
            changes: dict[str, Any] = {"content_hash": keep_text(ws, whole)}
            limit = audience.limit_of(whole, language_words(cfg.language, "limit_markings"), People(store, cfg))
            if limit:
                changes["audience"] = limit
            tx.update("source", source.id, changes, _READ, read_version=source.version)
        tx.update(
            "request",
            request_id,
            {"parts": parts, "note": note, "pointed": pointed},
            _READ,
            read_version=request.version,
        )
    if old is not None:
        _let_go(ws, store, old)


def _saved(ws: Workspace, digest: str) -> str:
    """A source's text exactly as it was saved, every character of it."""
    path = ws.sources_dir / f"{digest}.txt"
    if not path.exists():
        return ""
    with path.open(encoding="utf-8", newline="") as held:
        return held.read()


def keep_text(ws: Workspace, text: str) -> str:
    """Save a source's text by its hash, which is returned."""
    from engine.state_file import write_whole

    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    path = ws.sources_dir / f"{digest}.txt"
    if not path.exists():
        write_whole(path, text)
    return digest


def _let_go(ws: Workspace, store: Store, digest: str) -> None:
    """Delete a source's earlier text, unless another input holds the same one."""
    with store.transaction() as tx:
        held = any(
            r.data.get("content_hash") == digest
            for kind in ("source", "snapshot")
            for r in tx.list(kind, include_deleted=True)
        )
        if not held:
            (ws.sources_dir / f"{digest}.txt").unlink(missing_ok=True)
